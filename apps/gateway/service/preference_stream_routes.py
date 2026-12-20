"""Preference SSE stream (/api/preferences/{user_id}/stream) + /api/v1/live — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import asyncio
import json
import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from .route_seam import seam as _seam

router = APIRouter()


# ── SSE connection accounting (per-user cap + idle timeout) ──────────────────
# Prevents unauthenticated connection exhaustion: every SSE stream is bound to
# a verified identity and counted; idle streams are closed by the heartbeat.
_SSE_MAX_PER_USER = int(os.getenv("SSE_MAX_PER_USER", "3"))
_SSE_IDLE_TIMEOUT_SECONDS = float(os.getenv("SSE_IDLE_TIMEOUT_SECONDS", "45.0"))
_sse_connections: dict[str, set[asyncio.Queue]] = {}


def _register_sse(user_id: str, queue: asyncio.Queue) -> bool:
    """Register an SSE stream for a verified user. Returns False when at cap."""
    active = _sse_connections.setdefault(user_id, set())
    if len(active) >= _SSE_MAX_PER_USER:
        return False
    active.add(queue)
    return True


def _unregister_sse(user_id: str, queue: asyncio.Queue) -> None:
    active = _sse_connections.get(user_id)
    if active:
        active.discard(queue)
        if not active:
            _sse_connections.pop(user_id, None)


@router.get("/api/preferences/{user_id}/stream")
async def stream_preferences(
    user_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
) -> StreamingResponse:
    """SSE endpoint for real-time theme/preference updates (service tier).

    Auth-gated: the bearer/key identity MUST match the path user_id, so a
    caller can only stream their own preferences. Per-user connection cap and
    idle timeout prevent connection exhaustion.
    """
    # 1. Authenticate.
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: valid X-SupremeAI-Key / Bearer token required",
        )

    # 2. Identity must match the path user_id (no cross-user access).
    caller_id = _seam("_extract_user_id")(request)
    if caller_id == "anonymous" or caller_id != user_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: cannot stream another user's preferences",
        )

    # 3. Enforce per-user connection cap.
    queue: asyncio.Queue = asyncio.Queue(maxsize=64)
    if not _register_sse(user_id, queue):
        raise HTTPException(
            status_code=429,
            detail=f"Too many SSE connections for user (max {_SSE_MAX_PER_USER})",
            headers={"Retry-After": "30"},
        )

    async def event_generator():
        try:
            yield "event: connected\ndata: " + json.dumps(
                {"status": "connected", "user_id": user_id}
            ) + "\n\n"
            _seam("time").time()
            while True:
                try:
                    entry = await asyncio.wait_for(
                        queue.get(), timeout=_SSE_IDLE_TIMEOUT_SECONDS
                    )
                    _seam("time").time()
                    yield f"data: {json.dumps(entry)}\n\n"
                except asyncio.TimeoutError:
                    # Idle timeout: close the stream rather than leaking it.
                    yield "event: timeout\ndata: " + json.dumps(
                        {"reason": "idle_timeout"}
                    ) + "\n\n"
                    return
        except asyncio.CancelledError:  # pragma: no cover - client disconnect
            return
        finally:
            _unregister_sse(user_id, queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/api/v1/live")
async def live_probe():
    """Live heartbeat probe for Studio."""
    return {"status": "alive", "timestamp": int(_seam("time").time())}
