"""Workspace connections, execution mode and admin log routes — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import asyncio
import json
import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from .route_seam import seam as _seam

router = APIRouter()


# ── Workspace Connections & Capability Discovery Endpoints ──────────────────

@router.get("/api/v1/connections/my-workspace")
@router.get("/api/connections/my-workspace")
async def get_my_workspace(request: Request):
    """Authoritative scoped workspace state and capabilities contract for User Dashboard.

    Honesty contract (audit items ⑥ / ⑳ / ②₄, 2026-11-24): this payload is what
    a dashboard renders as "what can SupremeAI do for me", so it must not imply
    that the chat model can call these capabilities. It cannot: the gateway chat
    path has no tool-calling loop, and every capability below is driven either
    from the browser UI or from an admin/tenant API — never from a chat turn.

    Each capability therefore carries ``invocableFromChat: false`` plus the real
    ``invocationSurface``. Flip a flag only when that capability is actually
    wired to a tool-calling loop, and keep the ``purpose`` text describing what
    the *route* does rather than what an agent might one day do.
    """
    browser_automation_note = (
        "Manual, owner-scoped sessions (navigate/click/fill/screenshot) via "
        "/api/browser/automation/* — the user drives it; chat cannot."
    )
    return {
        "userId": _seam("_extract_user_id")(request),
        "authorizedContexts": [{"id": "ctx-default", "label": "Default Workspace", "active": True}],
        "executionMode": "autonomous",
        # Audit item ⑯ (2026-11-24): a governed tool loop now exists, but it runs
        # in CORE (core.tool_loop + /api/agent/tool-calls) and the gateway only
        # proxies to it. Report it as available only when the loop is genuinely
        # reachable from this deployment: the flag is ON *and* CORE_API_URL is
        # set. Default remains false, so nothing over-claims.
        "chatToolCalling": _seam("_agent_tools_enabled_for_chat")(),
        "chatToolCallingDetail": {
            "transport": "core-http-proxy",
            "requiresFlag": "SUPREMEAI_AGENT_TOOLS=true",
            "coreApiConfigured": bool(os.getenv("CORE_API_URL", "").strip()),
            "scope": "governed SUPREME_TOOLS registry only (policy-gated; no browser automation)",
            "manifest": "/v1/agent/tools",
        },
        "capabilities": [
            {
                "capabilityId": "cap-research",
                "name": "Web Research & Intelligence",
                "purpose": (
                    "Scrape/extract through the stealth scraper service (tenant CrawlPolicy + "
                    "scout key required). Available as an API route, not as a chat tool."
                ),
                "status": "ready",
                "category": "tool",
                "unavailableReason": None,
                "requiredPermission": None,
                "invocableFromChat": False,
                "invocationSurface": "api",
            },
            {
                "capabilityId": "cap-code",
                "name": "Code Assistant & Sandbox",
                "purpose": (
                    "Answer coding questions in chat (text only). No sandbox execution is "
                    "wired to a chat turn."
                ),
                "status": "ready",
                "category": "tool",
                "unavailableReason": "No sandbox execution is wired to chat",
                "requiredPermission": None,
                "invocableFromChat": False,
                "invocationSurface": "chat_text_only",
            },
            {
                "capabilityId": "cap-browser",
                "name": "Browser Automation",
                "purpose": browser_automation_note,
                "status": "ready",
                "category": "agent",
                "unavailableReason": "Not wired to chat; use the browser UI/API",
                "requiredPermission": None,
                "invocableFromChat": False,
                "invocationSurface": "browser_ui",
            },
        ],
        "connections": [
            {"connectionId": "conn-gateway", "name": "API Gateway", "health": "healthy"},
            {"connectionId": "conn-scraper", "name": "Scraper Relay", "health": "healthy"},
        ],
        "recentActivity": [],
    }


@router.post("/api/v1/connections/detect")
async def detect_connection(request: Request):
    return {"detected": True, "connectionType": "http-service", "health": "healthy"}


@router.post("/api/v1/connections/register")
async def register_connection(request: Request):
    return {"connection_id": "conn-custom", "capability_id": "cap-custom", "health": "healthy", "message": "Registered successfully"}


@router.post("/api/v1/access/set-mode")
async def set_execution_mode(request: Request):
    return {"user_id": _seam("_extract_user_id")(request), "mode": "autonomous", "persisted": True, "message": "Mode updated"}


# ── LiveLogs Endpoints (Admin Console Server-Side Log Streaming) ─────────────

@router.get("/admin-api/logs")
@router.get("/api/v1/admin/logs")
@router.get("/admin/logs")
async def get_admin_logs(
    request: Request,
    limit: int = 100,
    level: Optional[str] = None,
    search: Optional[str] = None,
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Fetches recent service logs for the Admin Console."""
    # FIX (security): server logs may expose internal topology, tokens, and PII.
    # A generic client key or guest token must NOT grant access. Require an
    # admin principal (superadmin key OR admin-scoped token OR admin JWT).
    if not _seam("_is_admin_principal")(request, x_supremeai_key, x_superadmin_key):
        raise HTTPException(status_code=403, detail="Admin authorization required to view server logs")

    logs = _seam("log_ring_buffer").get_logs(limit=limit, level=level, search=search)
    return {
        "status": "ok",
        "total": len(logs),
        "limit": limit,
        "logs": logs,
    }


@router.get("/admin-api/logs/stream")
@router.get("/api/v1/admin/logs/stream")
@router.get("/admin/logs/stream")
async def stream_admin_logs(
    request: Request,
    limit: int = 50,
    x_superadmin_key: Optional[str] = Header(None, alias="X-Superadmin-Key"),
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Real-time Server-Sent Events (SSE) log streamer for Admin Console."""
    # FIX (security): require an admin principal — never a generic client/guest token.
    if not _seam("_is_admin_principal")(request, x_supremeai_key, x_superadmin_key):
        raise HTTPException(status_code=403, detail="Admin authorization required to stream server logs")

    subscriber_queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    _seam("log_ring_buffer").subscribers.add(subscriber_queue)

    async def log_event_generator():
        try:
            # Initial backlog burst
            initial_logs = _seam("log_ring_buffer").get_logs(limit=limit)
            for entry in initial_logs:
                yield f"data: {json.dumps(entry)}\n\n"

            # Stream real-time logs with heartbeat keep-alive
            while True:
                try:
                    entry = await asyncio.wait_for(subscriber_queue.get(), timeout=12.0)
                    yield f"data: {json.dumps(entry)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            _seam("log_ring_buffer").subscribers.discard(subscriber_queue)

    return StreamingResponse(
        log_event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
