"""Real-time cross-platform sync hub for the gateway (`/api/v1/sync/*`).

বাংলা মন্তব্য: এটি রুট-ফিক্স। আগে রিয়েল-টাইম সিঙ্ক হাব শুধু supremeai-public-এর
Express সার্ভারে (`src/server/routes/sync.ts`) বাস করত — যা প্রোডাকশনে ডিপ্লয়েডই নেই।
Cloudflare Pages-এর static ফ্রন্টএন্ড তাই `/api/*` প্রক্সি করে Python gateway-তে পাঠাত,
আর gateway-তে রুট ছিল না → HTTP 404। ফলে প্রোডাকশনের সিঙ্ক সবসময় edge-fallback-এর
degraded মোডে চলত। এখন চুক্তি হুবহু মিলিয়ে (LWW epoch-ms, SSE fan-out, platform_settings
স্থায়িত্ব — Express ইমপ্লের সাথে একই Supabase টেবিল/রো-ফরম্যাট) gateway-তেই হাব বাস করবে।

Contract SSOT: `packages/contracts/sync-protocol.json` (public repo) — platforms:
web/desktop/android/ios/vsix; domains: chats/theme/roles/models/preferences/projects/
knowledge/plugins/voice_avatar. `workspace` শুধু Express-এর zod স্কিমায় ছিল — পুরনো
ক্লায়েন্ট-ব্যাকওয়ার্ডস কম্প্যাটিবিলিটির জন্য এখানেও গ্রহণযোগ্য।
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
import urllib.parse
import urllib.request
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

try:
    from .auth_identity import extract_token, resolve_user_id_from_token
except ImportError:  # pragma: no cover - import-shim parity with sibling routers
    try:
        from gateway.service.auth_identity import extract_token, resolve_user_id_from_token
    except ImportError:
        from auth_identity import extract_token, resolve_user_id_from_token

logger = logging.getLogger("gateway.sync_hub")

router = APIRouter()

# ── Contract constants (mirror of packages/contracts/sync-protocol.json) ─────
SYNC_DOMAINS = frozenset(
    {
        "chats",
        "theme",
        "roles",
        "models",
        "preferences",
        "projects",
        "knowledge",
        "plugins",
        "voice_avatar",
        "workspace",  # legacy zod-schema-only domain (Express compat)
    }
)
SYNC_PLATFORMS = frozenset({"web", "desktop", "android", "ios", "vsix"})
PROTOCOL_VERSION = "1.0.0"
HEARTBEAT_SECONDS = 25
MAX_PAYLOAD_JSON_CHARS = 1_000_000

# ── State: in-memory records + SSE subscribers (same shape as Express hub) ───
_state_lock = asyncio.Lock()
_state_by_user: dict[str, dict[str, Any]] = {}
_subscribers_by_user: dict[str, set["_Subscriber"]] = {}


class _Subscriber:
    __slots__ = ("device_id", "platform", "queue")

    def __init__(self, device_id: str, platform: str) -> None:
        self.device_id = device_id
        self.platform = platform
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=256)


class SyncEnvelopeIn(BaseModel):
    """বাংলা মন্তব্য: Express-এর syncEnvelopeBodySchema-এর হুবহু পাইড্যান্টিক প্রতিচ্ছবি।"""

    v: int | None = None
    protocolVersion: str | None = Field(default=None, max_length=32)
    domain: str
    deviceId: str | None = Field(default=None, max_length=128)
    platform: str | None = Field(default=None, max_length=32)
    updatedAt: float | None = None
    revision: int | None = Field(default=None, ge=0)
    payload: Any = None


def _now_ms() -> int:
    return int(time.time() * 1000)


def _normalize_platform(raw: Any) -> str:
    clean = str(raw or "").strip().lower()
    return clean if clean in SYNC_PLATFORMS else "web"


# ── Supabase persistence (best-effort, same table/rows as the Express hub) ───
def _supabase_env() -> tuple[str | None, str | None]:
    url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        or os.getenv("SUPABASE_SERVICE_KEY")
        or ""
    ).strip()
    if url.startswith("https://") and key:
        return url, key
    return None, None


def _sb_request(
    path_and_query: str,
    method: str,
    body: Any = None,
    prefer: str | None = None,
) -> Any:
    """বাংলা মন্তব্য: PostgREST কল — context_compiler.fetch_ai_verified_memories-এর একই প্যাটার্ন।"""
    url, key = _supabase_env()
    if not url or not key:
        return None
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(
        f"{url}/rest/v1/{path_and_query}",
        data=data,
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(req, timeout=3) as resp:
        payload = resp.read().decode("utf-8", errors="replace")
        return json.loads(payload) if payload else None


async def _remote_load(user_key: str) -> dict[str, Any] | None:
    url, _ = _supabase_env()
    if not url:
        return None
    try:
        encoded = urllib.parse.quote(f"user_sync:{user_key}", safe="")
        rows = await asyncio.to_thread(
            _sb_request, f"platform_settings?id=eq.{encoded}&select=value", "GET"
        )
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            value = rows[0].get("value")
            return value if isinstance(value, dict) else None
    except Exception as exc:  # বাংলা মন্তব্য: Supabase অফলাইন হলে মেমোরি-স্টেট অক্ষত থাকবে
        logger.debug("sync-hub remote load skipped: %s", type(exc).__name__)
    return None


async def _remote_save(record: dict[str, Any]) -> None:
    url, _ = _supabase_env()
    if not url:
        return
    try:
        updated_at = float(record.get("updatedAt") or 0)
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(updated_at / 1000.0))
        body = [
            {
                "id": f"user_sync:{record.get('userId')}",
                "value": record,
                "updated_at": iso,
            }
        ]
        await asyncio.to_thread(
            _sb_request,
            "platform_settings",
            "POST",
            body,
            "resolution=merge-duplicates,return=minimal",
        )
    except Exception as exc:  # বাংলা মন্তব্য: স্থায়িত্ব ব্যর্থ হলেও মেমোরি-সিঙ্ক চলবে
        logger.debug("sync-hub remote save skipped: %s", type(exc).__name__)


async def _load_user_record(user_key: str) -> dict[str, Any]:
    async with _state_lock:
        existing = _state_by_user.get(user_key)
    remote = await _remote_load(user_key)
    if remote is not None:
        remote_updated = float(remote.get("updatedAt") or 0)
        if not existing or remote_updated >= float(existing.get("updatedAt") or 0):
            normalized: dict[str, Any] = {
                "userId": user_key,
                "domains": remote.get("domains") if isinstance(remote.get("domains"), dict) else {},
                "preferences": remote.get("preferences") if isinstance(remote.get("preferences"), dict) else {},
                "updatedAt": remote_updated or float(_now_ms()),
            }
            async with _state_lock:
                _state_by_user[user_key] = normalized
            return normalized
    if existing:
        return existing
    fresh: dict[str, Any] = {
        "userId": user_key,
        "domains": {},
        "preferences": {},
        "updatedAt": float(_now_ms()),
    }
    async with _state_lock:
        _state_by_user[user_key] = fresh
    return fresh


async def _persist_user_record(record: dict[str, Any]) -> None:
    async with _state_lock:
        _state_by_user[record["userId"]] = record
    await _remote_save(record)


async def _broadcast(user_key: str, envelope: dict[str, Any], exclude_device_id: str | None = None) -> None:
    async with _state_lock:
        subs = list(_subscribers_by_user.get(user_key) or ())
    if not subs:
        return
    data_line = f"event: sync\ndata: {json.dumps(envelope, separators=(',', ':'))}\n\n"
    for sub in subs:
        if exclude_device_id and sub.device_id and sub.device_id == exclude_device_id:
            continue
        try:
            sub.queue.put_nowait(data_line)
        except asyncio.QueueFull:
            # বাংলা মন্তব্য: স্থবির সাবস্ক্রাইবার বাদ দিয়ে বাকিদের ফ্যানআউট অব্যাহত
            continue


# ── Identity: registered accounts sync server-side; guests stay local-only ───
async def _identity_or_none(request: Request) -> str | None:
    token = extract_token(request)
    if not token:
        # বাংলা মন্তব্য: EventSource হেডার সেট করতে পারে না — তাই `?token=` কুয়েরি-সমর্থন
        token = (request.query_params.get("token") or "").strip()
    if not token or token.startswith("tok_guest_") or token.startswith("sk-supreme-guest"):
        return None
    try:
        return resolve_user_id_from_token(token, require_registered=True)
    except HTTPException:
        return None
    except Exception:
        return None


def _sse_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


# ── GET /api/v1/sync/state — সব ডোমেইনের সর্বশেষ স্ন্যাপশট ─────────────────────
@router.get("/api/v1/sync/state")
@router.get("/api/sync/state")
async def get_sync_state(request: Request) -> dict[str, Any]:
    user_key = await _identity_or_none(request)
    if not user_key:
        return {
            "status": "guest",
            "envelopes": [],
            "preferences": {},
            "serverTimestamp": _now_ms(),
        }

    record = await _load_user_record(user_key)
    envelopes = [e for e in (record.get("domains") or {}).values() if isinstance(e, dict)]
    envelopes.sort(key=lambda e: float(e.get("updatedAt") or 0))

    # বাংলা মন্তব্য: Web, Desktop, Android (Tauri + Kotlin) এবং VS Code — সমন্বিত স্ন্যাপশট
    snapshot_fields: dict[str, Any] = {}
    for env_item in envelopes:
        domain = str(env_item.get("domain") or "")
        if domain in ("theme", "preferences", "models"):
            snapshot_fields[domain] = {
                "updatedAt": env_item.get("updatedAt"),
                "data": env_item.get("payload"),
            }
        else:
            snapshot_fields[domain] = {
                "updatedAt": env_item.get("updatedAt"),
                "items": env_item.get("payload"),
                "data": env_item.get("payload"),
            }

    return {
        "status": "ok",
        "userId": user_key,
        **snapshot_fields,
        "envelopes": envelopes,
        "preferences": record.get("preferences") or {},
        "serverTimestamp": _now_ms(),
    }


# ── POST/PUT /api/v1/sync/state — LWW আপসার্ট + তাৎক্ষণিক SSE ব্রডকাস্ট ───────
async def _upsert_sync_state(request: Request, body: SyncEnvelopeIn) -> dict[str, Any]:
    user_key = await _identity_or_none(request)
    if not user_key:
        return {"status": "guest-local-only", "synced": False}

    domain = str(body.domain or "").strip()
    if domain not in SYNC_DOMAINS:
        raise HTTPException(400, f"Unsupported sync domain: {domain}")

    device_id = str(
        body.deviceId
        or request.headers.get("x-supremeai-device")
        or request.headers.get("x-device-id")
        or f"dev-{_now_ms()}"
    ).strip()[:128]
    platform = _normalize_platform(
        body.platform or request.headers.get("x-supremeai-platform") or request.headers.get("x-sync-platform")
    )
    incoming_ts = body.updatedAt
    updated_at = (
        int(incoming_ts)
        if incoming_ts is not None and incoming_ts > 0 and math.isfinite(incoming_ts)
        else _now_ms()
    )
    revision = int(body.revision) if body.revision is not None else 1
    payload = body.payload if body.payload is not None else {}
    if len(json.dumps(payload, default=str)) > MAX_PAYLOAD_JSON_CHARS:
        raise HTTPException(413, "Sync payload too large")

    envelope = {
        "v": 1,
        "protocolVersion": PROTOCOL_VERSION,
        "domain": domain,
        "deviceId": device_id,
        "platform": platform,
        "updatedAt": updated_at,
        "revision": revision,
        "payload": payload,
    }

    record = await _load_user_record(user_key)
    current_domain_envelope = (record.get("domains") or {}).get(domain)
    is_newer_or_equal = (not isinstance(current_domain_envelope, dict)) or updated_at >= float(
        current_domain_envelope.get("updatedAt") or 0
    )

    if is_newer_or_equal:
        record.setdefault("domains", {})[domain] = envelope
        record["updatedAt"] = max(float(record.get("updatedAt") or 0), float(updated_at))
        if domain == "preferences" and isinstance(payload, dict):
            merged = dict(record.get("preferences") or {})
            merged.update(payload)
            record["preferences"] = merged
        await _persist_user_record(record)
        await _broadcast(user_key, envelope, exclude_device_id=device_id)

    return {
        "status": "ok",
        "synced": True,
        "accepted": is_newer_or_equal,
        "envelope": (record.get("domains") or {}).get(domain),
        "serverTimestamp": _now_ms(),
    }


@router.post("/api/v1/sync/state")
@router.post("/api/sync/state")
async def post_sync_state(request: Request, body: SyncEnvelopeIn) -> dict[str, Any]:
    return await _upsert_sync_state(request, body)


@router.put("/api/v1/sync/state")
@router.put("/api/sync/state")
async def put_sync_state(request: Request, body: SyncEnvelopeIn) -> dict[str, Any]:
    return await _upsert_sync_state(request, body)


# ── GET /api/v1/sync/stream — রিয়েল-টাইম Server-Sent Events চ্যানেল ───────────
async def _stream_events(
    user_key: str,
    sub: _Subscriber,
    record: dict[str, Any],
    max_idle_cycles: int | None = None,
):
    """বাংলা মন্তব্য: connected → তাৎক্ষণিক স্ন্যাপশট → লাইভ ব্রডকাস্ট/হার্টবিট লুপ।
    max_idle_cycles শুধু টেস্ট-হুক (প্রোডাকশনে None = অসীম স্ট্রিম)।"""
    try:
        async with _state_lock:
            _subscribers_by_user.setdefault(user_key, set()).add(sub)
            active = len(_subscribers_by_user[user_key])
        yield (
            "event: connected\n"
            "data: "
            + json.dumps(
                {
                    "status": "connected",
                    "platform": sub.platform,
                    "activeDevices": active,
                    "serverTimestamp": _now_ms(),
                },
                separators=(",", ":"),
            )
            + "\n\n"
        )

        # সংযোগের সাথে সাথে বর্তমান স্টেট — নতুন ওপেন হওয়া অ্যাপ সঙ্গে সঙ্গে সিঙ্ক হয়
        for env_item in (record.get("domains") or {}).values():
            if isinstance(env_item, dict):
                yield f"event: sync\ndata: {json.dumps(env_item, separators=(',', ':'))}\n\n"

        idle_cycles = 0
        while True:
            try:
                item = await asyncio.wait_for(sub.queue.get(), timeout=HEARTBEAT_SECONDS)
                idle_cycles = 0
                yield item
            except asyncio.TimeoutError:
                yield f": heartbeat {_now_ms()}\n\n"
                if max_idle_cycles is not None:
                    idle_cycles += 1
                    if idle_cycles >= max_idle_cycles:
                        return
    finally:
        async with _state_lock:
            active_set = _subscribers_by_user.get(user_key)
            if active_set:
                active_set.discard(sub)
                if not active_set:
                    _subscribers_by_user.pop(user_key, None)


@router.get("/api/v1/sync/stream")
@router.get("/api/sync/stream")
async def sync_stream(request: Request):
    user_key = await _identity_or_none(request)
    if not user_key:
        guest_payload = (
            "event: connected\ndata: "
            + json.dumps({"status": "guest", "serverTimestamp": _now_ms()})
            + "\n\n"
        )
        return Response(
            content=guest_payload,
            media_type="text/event-stream; charset=utf-8",
            headers=_sse_headers(),
        )

    device_id = str(request.query_params.get("device_id") or request.headers.get("x-device-id") or "").strip()[:128]
    platform = _normalize_platform(
        request.query_params.get("platform") or request.headers.get("x-sync-platform")
    )
    sub = _Subscriber(device_id, platform)
    record = await _load_user_record(user_key)
    return StreamingResponse(
        _stream_events(user_key, sub, record),
        media_type="text/event-stream; charset=utf-8",
        headers=_sse_headers(),
    )
