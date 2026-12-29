"""core/api/routes/sync_realtime.py — রিয়েল-টাইম ক্রস-ডিভাইস সিঙ্ক হাব (issue #1194).

বাংলা (P0 ফিক্স, ইস্যু #1194):
আগে `/api/v1/sync/stream` ও `/api/v1/sync/state` Python API-তে ছিলই না —
ফ্রন্টএন্ড (supremeai-public/src/sync/realtimeSync.ts) প্রতি ১.৫–৩ সেকেন্ডে
রিকানেক্ট করত আর Render লগে 404-স্প্যাম জমত। এই মডিউল সেই কনট্র্যাক্ট পূরণ করে:

* ``GET  /api/v1/sync/stream`` → SSE স্ট্রিম (``retry: 15000`` + ``event: connected``
  + ডিভাইস-ইভেন্ট পুশ + ১৫ সেকেন্ড হার্টবিট + বাউন্ডেড lifetime — জম্বি স্ট্রিম নেই)
* ``GET  /api/v1/sync/state``  → কলারের সব sync-domain envelope ফেরত (সৎ অবস্থা)
* ``POST /api/v1/sync/state``  → ডিভাইস-স্টেট এনভেলপ জমা; per-(user, domain) LWW
  (last-write-wins) + খোলা SSE সাবস্ক্রাইবারদের কাছে তাৎক্ষণিক ``sync`` ইভেন্ট ব্রডকাস্ট

কনট্র্যাক্ট সোর্স: এজ-প্রক্সি `functions/api/v1/sync/state.ts` ও `stream.ts`
(supremeai-public) — এনভেলপ স্কিমা হুবহু এক (`protocolVersion: "1.0.0"`)।

নিরাপত্তা:
* প্রতিটি রুটে user-token dependency (devices.py-র sibling প্যাটার্ন) —
  কোনো anonymous রিড/রাইট নেই; device_id কেবল identity, নিজের টোকেনের ডেটাই দেখে।
* পেলোড সীমা (65536 বাইট), প্রতি-ইউজার ডোমেইন ক্যাপ (64), সাবস্ক্রাইবার কিউ ক্যাপ —
  ফ্রি টিয়ারে মেমরি-অ্যাম্প্লিফিকেশন আটকায়।

স্টোরেজ সত্য-অবস্থা (সৎ): হাব প্রসেস-মেমরি (single-instance Render পরিকল্পনা)।
Edge ফলব্যাক স্তর (`/api/v1/user/preferences` `__sync_domains`) ইতিমধ্যেই
দীর্ঘস্থায়ী ফলব্যাক দেয় — এখানে নতুন কোনো ডুপ্লিকেট persistence তৈরি করা হয়নি।
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from core.security.authentication.rbac import get_current_user_token as verify_token_dependency
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/sync", tags=["Realtime Sync Hub (cross-device)"])

logger = logging.getLogger(__name__)

# বাংলা মন্তব্য: হাব-সীমা — ফ্রি টিয়ার বাজেট অনুযায়ী; কোনোটিই লুকানো সাইলেন্ট ট্রাংকেশন নয়।
_MAX_PAYLOAD_BYTES = 65_536          # প্রতি এনভেলপ-পেলোড সর্বোচ্চ ৬৪ KB
_MAX_DOMAINS_PER_USER = 64           # প্রতি ইউজারের সর্বোচ্চ sync-domain
_MAX_SUBSCRIBERS_PER_USER = 8        # প্রতি ইউজারের সর্বোচ্চ খোলা SSE স্ট্রিম
_QUEUE_MAX = 32                      # প্রতি সাবস্ক্রাইবার ইভেন্ট-কিউ ক্যাপ (overflow = oldest drop)
_STREAM_MAX_LIFETIME_S = 900         # SSE সর্বোচ্চ আয়ু (ক্লায়েন্ট retry:15000 দিয়ে রিকানেক্ট করবে)
_STREAM_HEARTBEAT_S = 15             # হার্টবিট ব্যবধান — প্রক্সি idle-timeout এড়াতে

# বাংলা মন্তব্য: ইন-মেমরি হাব। user_id → (domain → envelope) এবং user_id → [asyncio.Queue]।
_envelopes: dict[str, dict[str, dict[str, Any]]] = {}
_subscribers: dict[str, list[asyncio.Queue]] = {}


class SyncEnvelope(BaseModel):
    """এজ-প্রক্সি কনট্র্যাক্টের সাথে হুবহু মিলিত sync এনভেলপ (functions/api/v1/sync/state.ts)।"""

    protocolVersion: str = "1.0.0"
    domain: str = Field(min_length=1, max_length=64)
    deviceId: str = Field(min_length=1, max_length=128)
    platform: str = Field(default="web", min_length=1, max_length=32)
    updatedAt: int | None = Field(default=None, ge=0)
    revision: int = Field(default=1, ge=1)
    payload: Any = None


def _user_or_401(user: dict) -> str:
    user_id = user.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    return str(user_id)


def _publish(user_id: str, envelope: dict[str, Any]) -> None:
    """বাংলা মন্তব্য: খোলা SSE সাবস্ক্রাইবারদের কাছে envelope ব্রডকাস্ট; কিউ-ভরলে সবচেয়ে পুরোনো ফেলে।"""
    for queue in list(_subscribers.get(user_id, [])):
        try:
            queue.put_nowait(envelope)
        except asyncio.QueueFull:
            # বাংলা: ধীর ক্লায়েন্টকে ব্লক করা নিষিদ্ধ — পুরোনো ইভেন্ট ফেলে নতুনটা ঢোকাও।
            try:
                queue.get_nowait()
                queue.put_nowait(envelope)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                logger.debug("sync queue race for user %s; envelope dropped", user_id)


def _sse_event(event: str, data: dict[str, Any]) -> str:
    """বাংলা মন্তব্য: এক লাইনে JSON সিরিয়ালাইজ — SSE-তে নিউলাইন ফ্রেম ভাঙে, তাই সতর্ক পাঠ।"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream_events(
    user_id: str,
    device_id: str,
    platform: str,
    lifespan_s: int,
) -> StreamingResponse:
    """SSE জেনারেটর — connected → sync/হার্টবিট → বাউন্ডেড সমাপ্তি (ক্লায়েন্ট নিজে রিকানেক্ট করবে)।"""

    queue: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAX)
    subs = _subscribers.setdefault(user_id, [])
    if len(subs) >= _MAX_SUBSCRIBERS_PER_USER:
        # বাংলা: সীমার বেশি স্ট্রিম হলে সবচেয়ে পুরোনো সাবস্ক্রাইবার বাদ — নীরব বৃদ্ধি নয়।
        subs.pop(0)
    subs.append(queue)

    async def _gen():
        try:
            # বাংলা: retry ফিল্ড — স্ন্যাপশট/স্ট্রিম বন্ধ হলে ক্লায়েন্ট ১.৫s টাইট-লুপে না পড়ে (ইস্যুর গ) প্রতিকার।
            # মডিউল চুক্তি: প্রথম chunk-ই retry + connected একসাথে বহন করে।
            retry_field = f"retry: {_STREAM_HEARTBEAT_S * 1000}\n"
            yield retry_field + _sse_event(
                "connected",
                {
                    "status": "hub",
                    "deviceId": device_id,
                    "platform": platform,
                    "retryMs": _STREAM_HEARTBEAT_S * 1000,
                    "serverTimestamp": int(time.time() * 1000),
                },
            )
            deadline = time.monotonic() + lifespan_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    # বাংলা: সৎ সমাপ্তি — এটি একটি বাউন্ডেড স্ট্রিম; রিকানেক্ট ক্লায়েন্টের কাজ।
                    yield _sse_event("bye", {"reason": "lifespan", "serverTimestamp": int(time.time() * 1000)})
                    return
                wait_s = min(_STREAM_HEARTBEAT_S, remaining)
                try:
                    envelope = await asyncio.wait_for(queue.get(), timeout=wait_s)
                except asyncio.TimeoutError:
                    # বাংলা: হার্টবিট — খালি কমেন্ট-ফ্রেমও কানেকশন জাগিয়ে রাখে; JSON নয়।
                    yield ": heartbeat\n\n"
                    continue
                yield _sse_event("sync", envelope)
        finally:
            # বাংলা: পরিষ্কার ডিরেজিস্ট্রেশন — জম্বি সাবস্ক্রাইবার থাকবে না।
            try:
                subs.remove(queue)
            except ValueError:
                logger.debug("sync subscriber already removed for user %s", user_id)
            if not subs:
                _subscribers.pop(user_id, None)

    headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(
        _gen(),
        media_type="text/event-stream; charset=utf-8",
        headers=headers,
    )


@router.get("/stream")
async def sync_stream(
    device_id: str = Query(default="", max_length=128),
    platform: str = Query(default="web", max_length=32),
    lifespan_s: int = Query(default=_STREAM_MAX_LIFETIME_S, ge=10, le=_STREAM_MAX_LIFETIME_S),
    user: dict = Depends(verify_token_dependency),
):
    """SSE স্ট্রিম — এজ-প্রক্সি `Authorization: Bearer` হেডার ফরওয়ার্ড করে; device_id কেবল লেবেল।"""
    user_id = _user_or_401(user)
    return await stream_events(
        user_id,
        device_id or str(user.get("device_id") or "unknown"),
        platform or "web",
        lifespan_s,
    )


@router.get("/state")
async def get_state(user: dict = Depends(verify_token_dependency)) -> dict[str, Any]:
    """কলারের সব sync-domain envelope — সৎ, খালি হলে খালি তালিকা (fabricated ডেটা নেই)।"""
    user_id = _user_or_401(user)
    domains = _envelopes.get(user_id, {})
    envelopes = sorted(domains.values(), key=lambda env: int(env.get("updatedAt") or 0))
    return {
        "status": "ok",
        "envelopes": envelopes,
        "serverTimestamp": int(time.time() * 1000),
        "source": "python-sync-hub",
    }


@router.post("/state")
async def post_state(body: SyncEnvelope, user: dict = Depends(verify_token_dependency)) -> dict[str, Any]:
    """এনভেলপ জমা — per-(user, domain) LWW + SSE ব্রডকাস্ট; এজ-প্রক্সির response স্কিমা মিরর।"""
    user_id = _user_or_401(user)

    raw_payload = json.dumps(body.payload, ensure_ascii=False, default=str)
    if len(raw_payload.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
        # বাংলা: স্পষ্ট 413 — নীরব ট্রাংকেশন নয় (ইস্যু-পরিবারের "silent truncation" পাঠ)।
        raise HTTPException(status_code=413, detail="sync payload too large")

    now_ms = int(time.time() * 1000)
    envelope = {
        "v": 1,
        "protocolVersion": body.protocolVersion,
        "domain": body.domain,
        "deviceId": body.deviceId,
        "platform": body.platform,
        "updatedAt": int(body.updatedAt) if body.updatedAt is not None else now_ms,
        "revision": body.revision,
        "payload": body.payload,
    }

    domains = _envelopes.setdefault(user_id, {})
    prev = domains.get(body.domain)
    accepted = prev is None or envelope["updatedAt"] >= int(prev.get("updatedAt") or 0)
    if accepted:
        if len(domains) >= _MAX_DOMAINS_PER_USER and body.domain not in domains:
            # বাংলা: ডোমেইন-ক্যাপ — সবচেয়ে পুরোনো ডোমেইন বাদ; সীমা ছুঁয়ে নীরবে বাড়া নয়।
            oldest = min(domains, key=lambda d: int(domains[d].get("updatedAt") or 0))
            domains.pop(oldest, None)
        domains[body.domain] = envelope
        _publish(user_id, envelope)
        logger.info(f"[sync_hub] accepted domain={body.domain} platform={body.platform} user=…{user_id[-6:]}")
    else:
        logger.info(f"[sync_hub] stale envelope rejected domain={body.domain} user=…{user_id[-6:]}")

    return {
        "status": "ok",
        "synced": True,
        "accepted": accepted,
        "envelope": domains.get(body.domain, prev),
        "serverTimestamp": now_ms,
    }
