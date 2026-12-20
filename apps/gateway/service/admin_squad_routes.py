"""Admin router live-state + squad status/reload routes — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


# ── MCP Control Tower & Superadmin Management Surface ────────────────────────

@router.get("/admin/router/live-state")
async def admin_router_live_state(request: Request, x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")):
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        from gateway.dual_pool_priority_router import get_dual_pool_router
        return get_dual_pool_router().get_live_telemetry()
    except Exception as exc:  # noqa: BLE001
        # বাংলা মন্তব্য: internal router telemetry — আসল exception লগে, body-তে ফিক্সড বার্তা (issue #1840)।
        logger.error("router live-state failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(status_code=500, detail="Router telemetry is temporarily unavailable") from exc
@router.get("/admin/router/live-stream")
async def admin_router_live_stream(request: Request, x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")):
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")

    async def event_generator():
        from gateway.dual_pool_priority_router import get_dual_pool_router
        router = get_dual_pool_router()
        while True:
            if await request.is_disconnected():
                break
            try:
                payload = router.get_live_telemetry()
                yield f"data: {json.dumps(payload)}\n\n"
            except Exception as exc:  # noqa: BLE001
                # বাংলা (CWE-209): telemetry frame-এ exception বার্তা নয় — স্থির বার্তা।
                logger.warning("telemetry frame failed (%s)", type(exc).__name__)
                yield f"data: {json.dumps({'error': 'telemetry frame unavailable'})}\n\n"
            await asyncio.sleep(2.0)

    return StreamingResponse(event_generator(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/admin/squad/status")
async def admin_squad_status(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key")
):
    """Deep inspection of each slot's health and telemetry (MCP Control Tower only)."""
    # Fail-closed: missing key or mismatched key rejected
    if not _seam("SUPERADMIN_KEY") or x_superadmin_key != _seam("SUPERADMIN_KEY"):
        raise HTTPException(status_code=403, detail="Superadmin access required (key missing or invalid)")

    details = {}
    now = _seam("time").time()
    if _seam("squad"):
        for name, pool in _seam("squad").pools.items():
            details[name] = [
                {
                    "slot": s.name,
                    "healthy": s.is_healthy,
                    "cooldown_remaining_s": max(0, int(s.cooldown_until - now)),
                    "total_calls": s.total_calls,
                    "total_errors": s.total_errors,
                }
                for s in pool.slots
            ]
    return {
        "status": "ok",
        "telemetry": _seam("squad").stats() if _seam("squad") else {},
        "slots": details,
    }


@router.post("/admin/squad/reload")
async def admin_squad_reload(
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key")
):
    """Dynamically re-scans environment for new keys without restarting the container."""
    # Fail-closed: missing key or mismatched key rejected
    if not _seam("SUPERADMIN_KEY") or x_superadmin_key != _seam("SUPERADMIN_KEY"):
        raise HTTPException(status_code=403, detail="Superadmin access required (key missing or invalid)")

    if _seam("squad"):
        _seam("squad").reload_squad()
    return {"status": "reloaded", "stats": _seam("squad").stats() if _seam("squad") else {}}
