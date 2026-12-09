"""User preferences, latency telemetry, platform config and MCP tower routes — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import asyncio
import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from .preference_store import (
    PreferenceValidationError,
    get_user_preferences,
    save_user_preferences,
)
from .route_seam import seam as _seam

router = APIRouter()


async def _tool_card_action(request: Request, tool_id: str, patch_action: str, label: str) -> dict:
    """বাংলা মন্তব্য: tool-card hide/restore — একই preference patch, শুধু action আলাদা।"""
    user_id = _seam("_extract_user_id")(request)
    patch = {"action": patch_action, "tool_id": tool_id}
    res = await asyncio.to_thread(save_user_preferences, user_id=user_id, patch_data=patch)
    return {"status": "ok", "action": label, "tool_id": tool_id, "persisted": res["persisted"], "user_preferences": res}


# ── User Preferences & Tool-Card Persistence Endpoints ───────────────────────

@router.get("/api/v1/user/preferences")
@router.get("/api/user/preferences")
async def get_preferences(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Retrieve stored user preferences (including hidden tool cards, pinned tools, theme)."""
    user_id = _seam("_extract_user_id")(request)
    prefs = await asyncio.to_thread(get_user_preferences, user_id=user_id)
    return prefs


@router.post("/api/v1/user/preferences")
@router.post("/api/user/preferences")
@router.put("/api/v1/user/preferences")
async def update_preferences(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Update user preferences (e.g. tool card removal / preference saving)."""
    try:
        body = await request.json()
    except Exception:  # বাংলা: preference-400-ও {"persisted": false} বহন করে — handler একটাই
        raise PreferenceValidationError("invalid JSON", client_message="Invalid JSON payload") from None
    if not isinstance(body, dict): raise PreferenceValidationError("non-object body", client_message="Invalid request body")

    user_id = _seam("_extract_user_id")(request)
    res = await asyncio.to_thread(save_user_preferences, user_id=user_id, patch_data=body)
    return {"status": "ok", "persisted": res["persisted"], "user_preferences": res}


@router.delete("/api/v1/user/preferences/tool-card/{tool_id}")
@router.post("/api/v1/user/preferences/tool-card/{tool_id}/hide")
async def hide_tool_card(
    tool_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Persistently hides/removes a tool card from the user's dashboard."""
    return await _tool_card_action(request, tool_id, "hide_tool", "hidden")


@router.delete("/api/v1/user/preferences/tool-card/{tool_id}/restore")
@router.post("/api/v1/user/preferences/tool-card/{tool_id}/restore")
async def restore_tool_card(
    tool_id: str,
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Restores a previously hidden tool card in the user's dashboard."""
    return await _tool_card_action(request, tool_id, "unhide_tool", "restored")


@router.get("/api/v1/telemetry/latency")
async def get_latency_telemetry(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Real-time provider latency, key pool health, and multi-tier cache telemetry.

    Audit P1-7 fix: this endpoint previously exposed the full provider pool
    (77 keys + per-provider health) without authentication. Operator telemetry
    now requires operator-class credentials and public responses only carry
    aggregate counters — never raw key material or supplier topology.
    """
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized: operator telemetry requires a valid key")
    squad_stats = _seam("squad").stats() if _seam("squad") else {"total_providers": 0, "total_keys": 0, "total_healthy_keys": 0}
    # Redact supplier internals: expose aggregate health only (audit P1-7).
    squad_stats = {
        k: v for k, v in squad_stats.items()
        if k not in ("providers", "keys", "key_details", "per_provider")
    }
    return {
        "status": "ok",
        "squad": squad_stats,
        "cache": {"enabled": False, "l1_size": 0, "hits": 0, "misses": 0},
        "routes": {k: {"latency_ms": v.latency_ms, "failures": v.failures, "remaining": v.remaining} for k, v in _seam("_adaptive_routes").items()},
    }


@router.get("/api/platform/config")
async def get_platform_config(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Gateway-level platform configuration for Studio UI (auth-gated: audit P1-8)."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing key")
    return {
        "status": "ok",
        "environment": os.getenv("ENVIRONMENT", "production"),
        "features": {
            "adaptive_routing": True,
            "stealth_webhook": bool(_seam("STEALTH_WEBHOOK_URL")),
            "multi_key_squad": True,
            "hitl": True,
        },
        "models_count": 6,
    }




@router.get("/api/mcp-tower/services")
async def get_mcp_tower_services(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Gateway-level MCP Tower service registry summary (auth-gated: audit P1-8)."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing key")
    return {
        "status": "ok",
        "services": [
            {"name": "supremeai-api", "status": "healthy", "type": "gateway"},
            {"name": "supremeai-mcp-tower", "status": "healthy", "type": "mcp"},
        ],
    }
