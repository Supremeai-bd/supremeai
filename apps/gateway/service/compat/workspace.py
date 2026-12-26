"""user workspace: knowledge, webhooks, keys, billing, research, share, browser.

The per-user workspace surface and everything adjacent to it: knowledge documents, webhooks,
API keys, billing wallet/summary/history/add-funds, deep research, conversation sharing,
browser automation, terminal, agent-swarm stream, avatar analysis, the speech registration
block and the LLM-gateway latency route. User-scoped routes resolve the caller through
_require_uid and never touch storage outside _user_store_call.

বাংলা: ব্যবহারকারীর workspace-এর সব কিছু এক মডিউলে; uid resolve ও store-কল seam দিয়ে হয়।

34 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in workspace.py via the facade at call time:

    _fc._now
    _fc._require_uid
    _fc._user_store_call
    _fc.storage

Owned here, re-exported by the facade: _not_on_this_service.
"""


from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
import uuid
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import user_store_security as _user_store_security
from ..auth_identity import resolve_user_id
from ..keygen import generate_key, verify_key
from .api_key_contract import BYOK_UNSUPPORTED_DETAIL as _BYOK_UNSUPPORTED_DETAIL
from .api_key_contract import is_gateway_managed_key as _is_gateway_managed_key
from .api_key_contract import (
    reject_unsupported_byok_input as _reject_unsupported_byok_input,
)
from .seam import fc as _fc

router = APIRouter()


def _require_knowledge_uid(request: Request) -> str:
    """Resolve the owner for knowledge routes, including least-privilege read keys."""
    token = request.headers.get("authorization", "").strip()
    token = token[7:].strip() if token.lower().startswith("bearer ") else ""
    token = token or request.headers.get("x-supremeai-key", "").strip()
    claims = verify_key(token, check_server_state=False) if token else None
    if claims and claims.get("client") == "api-key":
        try:
            from ..auth_verification import _verify_client_auth
        except ImportError:  # pragma: no cover - flat deploy layout
            from service.auth_verification import _verify_client_auth  # type: ignore[no-redef]
        if not _verify_client_auth(request):
            raise HTTPException(status_code=401, detail="Unauthorized")
        key_record = getattr(request.state, "api_key_auth", None)
        if not isinstance(key_record, dict):
            raise HTTPException(status_code=401, detail="API key owner is unavailable.")
        user_id = key_record.get("user_id")
        if not isinstance(user_id, str) or not user_id:
            raise HTTPException(status_code=401, detail="API key owner is unavailable.")
        return user_id
    return _fc._require_uid(request)


def _not_on_this_service(feature: str) -> HTTPException:
    """এক শেয়ার্ড সৎ-501: আগে এই রুটগুলো কাজ না করেই {"status":"ok"}/খালি ডেটা দিত (জাল সাফল্য)।"""
    return HTTPException(status_code=501, detail=f"{feature} is not implemented on this service.")


@router.get("/api/user/knowledge")
async def fe_knowledge_list(request: Request):
    uid = _require_knowledge_uid(request)
    return {"documents": _fc._user_store_call(_fc.storage.list_user_store, "user_knowledge", uid)}


@router.post("/api/user/knowledge")
async def fe_knowledge_add(request: Request):
    uid = _require_knowledge_uid(request)
    body = await request.json()
    did = f"d_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": did, "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_knowledge", uid, did, rec)
    return {"document": rec}


@router.delete("/api/user/knowledge/{did}")
async def fe_knowledge_delete(did: str, request: Request):
    uid = _require_knowledge_uid(request)
    _fc._user_store_call(_fc.storage.delete_user_store_record, "user_knowledge", uid, did)
    return {"status": "ok"}


@router.post("/api/v1/knowledge/seed")
async def fe_knowledge_seed(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    items = body if isinstance(body, list) else [body]
    records = []
    for it in items:
        if not isinstance(it, dict):
            raise HTTPException(status_code=422, detail="Invalid knowledge record")
        did = it.get("id") or f"d_{uuid.uuid4().hex[:8]}"
        if not isinstance(did, str):
            raise HTTPException(status_code=422, detail="Invalid knowledge record id")
        records.append((did, {**it, "id": did, "created": _fc._now()}))
    _fc._user_store_call(_fc.storage.save_user_store_records, "user_knowledge", uid, records)
    return {"status": "ok", "count": len(items)}


@router.post("/api/v1/knowledge/ask-scribe")
async def fe_ask_scribe(request: Request):
    raise _not_on_this_service("Knowledge scribe")


@router.get("/api/v1/graph/skills")
async def fe_graph_skills():
    raise _not_on_this_service("Skill graph")


@router.get("/api/v1/graph/path")
async def fe_graph_path(start_skill: str = "", end_skill: str = ""):
    return {"path": [], "start": start_skill, "end": end_skill}


# ---- webhooks ----
@router.get("/api/user/webhooks")
async def fe_webhooks_list(request: Request):
    uid = _fc._require_uid(request)
    return {"webhooks": _fc._user_store_call(_fc.storage.list_user_store, "user_webhooks", uid)}


@router.post("/api/user/webhooks")
async def fe_webhook_create(request: Request):
    uid = _fc._require_uid(request)
    body = await request.json()
    wid = f"w_{uuid.uuid4().hex[:8]}"
    rec = {**body, "id": wid, "created": _fc._now()}
    _fc._user_store_call(_fc.storage.save_user_store_record, "user_webhooks", uid, wid, rec)
    return {"webhook": rec}


@router.delete("/api/user/webhooks/{wid}")
async def fe_webhook_delete(wid: str, request: Request):
    uid = _fc._require_uid(request)
    _fc._user_store_call(_fc.storage.delete_user_store_record, "user_webhooks", uid, wid)
    return {"status": "ok"}


@router.post("/api/user/webhooks/{wid}/test")
async def fe_webhook_test(wid: str, request: Request):
    _fc._require_uid(request)
    raise HTTPException(status_code=503, detail="Webhook delivery testing is not configured on this gateway.")


# ---- api keys ----
_API_KEY_SCOPES = frozenset({"chat:write", "models:read", "knowledge:read", "agents:invoke"})
_DEFAULT_TTL_SECONDS = 90 * 24 * 60 * 60


def _mask_api_secret(raw_value: str) -> str:
    """Show a bounded hint only; never serialize a stored provider/API secret."""
    if len(raw_value) < 12:
        return "••••••••"
    return f"{raw_value[:4]}••••••••{raw_value[-4:]}"


def _api_key_public_record(uid: str, record: dict) -> dict:
    """Migrate legacy plaintext once, then return only the allowlisted DTO."""
    record = dict(record)
    record_id = str(record.get("id") or "")
    legacy_secret = record.pop("secret", None)
    if isinstance(legacy_secret, str) and legacy_secret:
        ciphertext = _fc._user_store_call(_user_store_security.encrypt_user_secret, legacy_secret)
        record["secret_ciphertext"] = ciphertext
        record["secretMasked"] = _mask_api_secret(legacy_secret)
        _fc._user_store_call(
            _user_store_security.update_user_store_record,
            "user_api_keys",
            uid,
            record_id,
            record,
        )

    scopes = record.get("scopes") or record.get("permissions") or []
    if not isinstance(scopes, list):
        scopes = []
    created = record.get("createdAt") or record.get("created_at") or record.get("created") or ""
    if isinstance(created, (int, float)):
        created = datetime.fromtimestamp(created, tz=UTC).date().isoformat()
    expires_at = record.get("expires_at")
    managed_key = _is_gateway_managed_key(record)
    if record.get("status") == "revoked":
        status = "revoked"
    elif not managed_key:
        status = "unsupported"
    elif record.get("status") == "expired" or (
        isinstance(expires_at, (int, float)) and expires_at <= time.time()
    ):
        status = "expired"
    elif record.get("status") == "active":
        status = "active"
    else:
        status = "unsupported"
    return {
        "id": record_id,
        "name": str(record.get("name") or "Unnamed key"),
        "provider": str(record.get("provider") or "supremeai"),
        "keyPrefix": str(record.get("keyPrefix") or record.get("key_prefix") or ""),
        "secretMasked": str(record.get("secretMasked") or record.get("key_masked") or "••••••••"),
        "createdAt": str(created),
        "lastUsed": str(record.get("lastUsed") or "Never"),
        "expiresAt": float(expires_at) if isinstance(expires_at, (int, float)) else None,
        "rateLimitRpm": int(record.get("rateLimitRpm") or 120),
        "status": status,
        "healthStatus": str(record.get("healthStatus") or "untested") if managed_key else "untested",
        "lastChecked": str(record.get("lastChecked") or ""),
        "permissions": [scope for scope in scopes if isinstance(scope, str)],
        "hasSecret": bool(record.get("secret_ciphertext") or record.get("token_hash")),
    }


def _validated_api_key_fields(body: dict, *, existing: dict | None = None) -> tuple[str, int, list[str]]:
    name = str(body.get("name", (existing or {}).get("name", ""))).strip()
    if not name or len(name) > 100:
        raise HTTPException(status_code=422, detail="Key name must be between 1 and 100 characters.")
    try:
        rate_limit = int(body.get("rateLimitRpm", (existing or {}).get("rateLimitRpm", 120)))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Invalid key rate limit.") from None
    if isinstance(body.get("rateLimitRpm"), bool) or not 1 <= rate_limit <= 60000:
        raise HTTPException(status_code=422, detail="Key rate limit must be between 1 and 60000 RPM.")
    scopes = body.get("scopes", body.get("permissions", (existing or {}).get("scopes", ["chat:write", "models:read"])))
    if not isinstance(scopes, list) or not all(isinstance(scope, str) and scope in _API_KEY_SCOPES for scope in scopes):
        raise HTTPException(status_code=422, detail="One or more API key scopes are invalid.")
    return name, rate_limit, list(dict.fromkeys(scopes))


@router.get("/api/api-keys")
async def fe_apikeys_list(request: Request):
    uid = _fc._require_uid(request)
    records = _fc._user_store_call(_fc.storage.list_user_store, "user_api_keys", uid)
    return {"keys": [_api_key_public_record(uid, record) for record in records]}


@router.post("/api/api-keys/create")
async def fe_apikey_create(request: Request):
    uid = _fc._require_uid(request)
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid API key request body.") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid API key request body.")

    name, rate_limit, scopes = _validated_api_key_fields(body)
    provider = str(body.get("provider") or "supremeai").strip().lower()
    if not provider or len(provider) > 64:
        raise HTTPException(status_code=422, detail="Invalid provider.")
    if provider != "supremeai":
        raise HTTPException(status_code=501, detail=_BYOK_UNSUPPORTED_DETAIL)
    _reject_unsupported_byok_input(body)

    now = datetime.now(UTC)
    created_at = now.timestamp()
    try:
        issued_value = generate_key(
            client_name="api-key",
            quota="standard",
            ttl_seconds=_DEFAULT_TTL_SECONDS,
        )
        claims = verify_key(issued_value, check_server_state=False)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="API key issuance is temporarily unavailable.") from exc
    if not claims or not claims.get("exp"):
        raise HTTPException(status_code=503, detail="API key issuance is temporarily unavailable.")
    key_id = f"k_{claims['entropy']}"
    record = {
        "id": key_id,
        "name": name,
        "provider": "supremeai",
        "keyPrefix": issued_value[:14],
        "secretMasked": _mask_api_secret(issued_value),
        "token_hash": hashlib.sha256(issued_value.encode("utf-8")).hexdigest(),
        "expires_at": float(claims["exp"]),
        "rateLimitRpm": rate_limit,
        "scopes": scopes,
        "status": "active",
        "createdAt": now.isoformat(),
        "created_at": created_at,
        "lastUsed": "Never",
    }

    saved = _fc._user_store_call(
        _fc.storage.save_user_store_record,
        "user_api_keys",
        uid,
        key_id,
        record,
    )
    return {"key": _api_key_public_record(uid, saved), "secret": issued_value}


@router.patch("/api/api-keys/{key_id}")
async def fe_apikey_update(key_id: str, request: Request):
    uid = _fc._require_uid(request)
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid API key update body.") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid API key update body.")
    record = _fc._user_store_call(_fc.storage.get_user_store_record, "user_api_keys", uid, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    if record.get("status") == "revoked":
        raise HTTPException(status_code=409, detail="A revoked API key cannot be updated.")

    provider = str(body.get("provider", record.get("provider") or "supremeai")).strip().lower()
    if provider != "supremeai":
        raise HTTPException(status_code=501, detail=_BYOK_UNSUPPORTED_DETAIL)
    _reject_unsupported_byok_input(body)
    if not _is_gateway_managed_key(record):
        raise HTTPException(
            status_code=409,
            detail="This legacy BYOK credential is unsupported. Delete it and create a new Gateway-managed key.",
        )
    existing_provider = str(record.get("provider") or "supremeai").strip().lower()
    if provider != existing_provider:
        raise HTTPException(status_code=422, detail="Changing provider requires a new Gateway-managed key.")

    name, rate_limit, scopes = _validated_api_key_fields(body, existing=record)
    updated = {**record, "name": name, "rateLimitRpm": rate_limit, "scopes": scopes}

    saved = _fc._user_store_call(
        _user_store_security.update_user_store_record,
        "user_api_keys",
        uid,
        key_id,
        updated,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    return {"success": True, "key": _api_key_public_record(uid, saved)}


@router.post("/api/api-keys/{key_id}/revoke")
async def fe_apikey_revoke(key_id: str, request: Request):
    uid = _fc._require_uid(request)
    record = _fc._user_store_call(_fc.storage.get_user_store_record, "user_api_keys", uid, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    if record.get("status") != "revoked" and not _is_gateway_managed_key(record):
        raise HTTPException(
            status_code=409,
            detail="This legacy BYOK credential is unsupported. Delete it instead of revoking it.",
        )
    if record.get("status") != "revoked":
        record["status"] = "revoked"
        record["revoked_at"] = datetime.now(UTC).timestamp()
        saved = _fc._user_store_call(
            _user_store_security.update_user_store_record,
            "user_api_keys",
            uid,
            key_id,
            record,
        )
        if saved is None:
            raise HTTPException(status_code=404, detail="API key not found.")
    else:
        saved = record
    return {"success": True, "key": _api_key_public_record(uid, saved)}


@router.delete("/api/api-keys/{key_id}")
async def fe_apikey_delete(key_id: str, request: Request):
    uid = _fc._require_uid(request)
    deleted = _fc._user_store_call(
        _fc.storage.delete_user_store_record,
        "user_api_keys",
        uid,
        key_id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="API key not found.")
    return {"success": True, "deletedId": key_id}


@router.post("/api/api-keys/{key_id}/probe")
async def fe_apikey_probe(key_id: str, request: Request):
    uid = _fc._require_uid(request)
    record = _fc._user_store_call(_fc.storage.get_user_store_record, "user_api_keys", uid, key_id)
    if record is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    if record.get("status") == "revoked":
        raise HTTPException(status_code=409, detail="A revoked API key cannot be probed.")
    raise HTTPException(
        status_code=501,
        detail="Selected-key provider connectivity probing is unsupported; Gateway health does not validate an API key.",
    )


# ---- billing ----
@router.get("/api/billing/wallet")
async def fe_billing_wallet(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    return await studio_data.wallet(uid)


@router.get("/api/billing/summary")
async def fe_billing_summary(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    w = await studio_data.wallet(uid)
    return {"wallet": w, "status": "ok"}


@router.get("/api/billing/history")
async def fe_billing_history(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    uid = studio_data.account_id(request)
    return await studio_data.invoices(uid)


@router.post("/api/billing/add-funds")
async def fe_billing_add_funds(request: Request):
    try:
        from .. import studio_data
    except ImportError:
        from gateway.service import studio_data  # type: ignore[no-redef]
    studio_data.account_id(request)
    raise HTTPException(
        status_code=503,
        detail="Payment checkout is not configured on this gateway.",
    )


# ---- research/share ----
@router.post("/api/research/deep")
async def fe_research_deep():
    raise HTTPException(status_code=503, detail="Deep research is not configured on this gateway.")


@router.get("/api/research/history")
async def fe_research_history():
    return []


@router.get("/api/research/{rid}")
async def fe_research_get(rid: str):
    raise HTTPException(status_code=404, detail="Research session not found.")


@router.post("/api/share/generate")
async def fe_share_generate():
    raise HTTPException(status_code=503, detail="Conversation sharing is not configured on this gateway.")


@router.get("/api/share/{sid}")
async def fe_share_get(sid: str):
    raise HTTPException(status_code=404, detail="Shared conversation not found.")


# ---- browser automation ----
DEFAULT_BROWSER_SERVICE_URL = ""
_BROWSER_OWNER_HEADER = "X-SupremeAI-Browser-Owner"
_BROWSER_PROOF_HEADER = "X-SupremeAI-Browser-Owner-Proof"
_BROWSER_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _browser_service_origin() -> str:
    raw = (os.getenv("BROWSER_SERVICE_URL") or DEFAULT_BROWSER_SERVICE_URL).strip()
    try:
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("invalid browser service origin")
        scheme = parsed.scheme
        if scheme == "http" and parsed.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}:
            scheme = "https"
        return urlunsplit((scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Browser automation origin is invalid on this gateway.") from exc


def _browser_owner_proof(owner: str) -> dict[str, str]:
    if not _BROWSER_ID_RE.fullmatch(owner):
        raise HTTPException(status_code=401, detail="A verified browser owner is required.")
    secret = (
        os.getenv("BROWSER_SERVICE_TOKEN")
        or os.getenv("STEALTH_WEBHOOK_SECRET")
        or os.getenv("SUPREMEAI_MASTER_KEY")
        or os.getenv("API_KEY_SIGNING_SECRET")
        or ""
    ).strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Browser service authentication is not configured on this gateway.")
    timestamp = str(int(time.time()))
    signature = hmac.new(
        secret.encode(), f"browser-owner-v1.{owner}.{timestamp}".encode(), hashlib.sha256
    ).hexdigest()
    return {_BROWSER_OWNER_HEADER: owner, _BROWSER_PROOF_HEADER: f"{timestamp}.{signature}"}


async def _proxy_browser_automation(path: str, request: Request, method: str = "POST") -> Response:
    # The Browser satellite is separate from Worker B; never fall back to RENDER_SCRAPER_URL.
    owner = resolve_user_id(request, require_registered=True)
    base = _browser_service_origin()
    body = await request.body() if method not in {"GET", "HEAD"} else b""
    headers = {"accept": "application/json", **_browser_owner_proof(owner)}
    for hdr in ("authorization", "content-type", "x-supremeai-key"):
        val = request.headers.get(hdr)
        if val:
            headers[hdr] = val
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            upstream = await client.request(method, f"{base}{path}", content=body, headers=headers)
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "application/json"),
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Browser service unreachable.") from exc


@router.get("/api/browser/automation/sessions", include_in_schema=False)
async def fe_browser_sessions(request: Request):
    return await _proxy_browser_automation("/api/browser/automation/sessions", request, method="GET")


@router.post("/api/browser/automation/sessions")
async def fe_browser_session(request: Request):
    return await _proxy_browser_automation("/api/browser/automation/sessions", request, method="POST")


@router.delete("/api/browser/automation/sessions/{session_id}", include_in_schema=False)
async def fe_browser_close_session(session_id: str, request: Request):
    if not _BROWSER_ID_RE.fullmatch(session_id):
        raise HTTPException(status_code=400, detail="Invalid browser session id.")
    return await _proxy_browser_automation(
        f"/api/browser/automation/sessions/{quote(session_id, safe='')}", request, method="DELETE"
    )


@router.post("/api/browser/automation/actions")
async def fe_browser_action(request: Request):
    return await _proxy_browser_automation("/api/browser/automation/actions", request)


@router.post("/api/browser/automation/pause")
async def fe_browser_pause(request: Request):
    return await _proxy_browser_automation("/api/browser/automation/pause", request)


@router.post("/api/browser/automation/resume")
async def fe_browser_resume(request: Request):
    return await _proxy_browser_automation("/api/browser/automation/resume", request)


@router.get("/api/workspace/browser-proxy")
async def fe_browser_proxy():
    raise HTTPException(status_code=503, detail="Browser proxy is not configured on this gateway.")


@router.post("/api/workspace/terminal")
async def fe_terminal():
    raise HTTPException(status_code=503, detail="Workspace terminal is not configured on this gateway.")


@router.get("/api/agent-swarm/stream")
async def fe_agent_swarm_stream():
    raise _not_on_this_service("Agent swarm stream")


# ---- avatar/tts/transcribe ----
@router.post("/api/avatar/analyze-face")
async def fe_avatar_analyze(request: Request):
    raise _not_on_this_service("Face analysis")


# Speech (TTS + STT) lives in frontend_compat_speech; registered here so the
# route order is exactly what it was before the split.
try:
    from ..frontend_compat_speech import fe_transcribe, fe_tts_edge
except ImportError:
    try:
        from gateway.service.frontend_compat_speech import fe_transcribe, fe_tts_edge  # type: ignore[no-redef]
    except ImportError:
        from service.frontend_compat_speech import fe_transcribe, fe_tts_edge  # type: ignore[no-redef]

router.post("/api/tts/edge")(fe_tts_edge)
router.post("/api/tts")(fe_tts_edge)
router.post("/api/transcribe")(fe_transcribe)


# ---- llm gateway ----
@router.get("/api/llm-gateway/latency")
async def fe_llm_latency():  # আসল লাইভ প্রোব edge-এ (edgeUtilityRoutes); এখানে খালি তালিকা + "ok" দিত
    raise _not_on_this_service("LLM gateway latency")
