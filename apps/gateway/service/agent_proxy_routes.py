"""Agent tools, memory-graph and agent chat/stream proxy routes — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import json
import logging
from typing import AsyncIterator, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from .route_seam import authed_json_object
from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


async def _authed_json_object(request: Request, x_supremeai_key: Optional[str]) -> dict:
    """বাংলা মন্তব্য: agent/memory POST proxy-গুলোর অভিন্ন খোলস (auth 401 → JSON 400 → object 400)।"""
    return await authed_json_object(
        request, x_supremeai_key,
        invalid_json="request body must be valid JSON", not_object="request body must be a JSON object",
    )



@router.post("/api/v1/research/source-search")
@router.post("/v1/research/source-search")
async def proxy_source_discovery(request: Request, x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")):
    """বাংলা: caller-এর auth ও explicit request-ই core-এ যায়; gateway কোনো উৎস বানায় না।"""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    if not isinstance(body, dict): raise HTTPException(status_code=400, detail="Invalid request body")
    return await _seam("_forward_agent_request")("POST", "/api/research/source-search", request, body, timeout=12.0)


@router.get("/api/v1/agent/tools")
@router.get("/v1/agent/tools")
async def get_agent_tools(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy the governed tool manifest from core (``enabled: false`` when off)."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return await _seam("_forward_agent_request")("GET", "/api/agent/tools", request)


# ── UserMemoryGraph & Morning Briefing Gateway Proxy (Wave 3 §3.1) ──────────
# বাংলা মন্তব্য: কোর প্রাইভেট মডিউল সরাসরি ইমপোর্ট না করে HTTP প্রক্সির মাধ্যমে ইউজার মেমরি ও মর্নিং ব্রিফিং রিলে
@router.get("/api/memory/briefing")
@router.get("/v1/memory/briefing")
@router.get("/api/v1/memory/briefing")
async def proxy_memory_briefing(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy proactive morning briefing for the authenticated user."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return await _seam("_forward_agent_request")("GET", "/api/memory/briefing", request)


@router.get("/api/memory/graph")
@router.get("/v1/memory/graph")
@router.get("/api/v1/memory/graph")
async def proxy_get_memory_graph(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy caller's personal memory graph transparency view."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return await _seam("_forward_agent_request")("GET", "/api/memory/graph", request)


@router.delete("/api/memory/graph")
@router.delete("/v1/memory/graph")
@router.delete("/api/v1/memory/graph")
async def proxy_wipe_memory_graph(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy right-to-be-forgotten full memory wipe."""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return await _seam("_forward_agent_request")("DELETE", "/api/memory/graph", request)


@router.post("/api/memory/graph/forget")
@router.post("/v1/memory/graph/forget")
@router.post("/api/v1/memory/graph/forget")
async def proxy_forget_memory_fact(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy selective single-fact removal from caller's memory graph."""
    body = await _authed_json_object(request, x_supremeai_key)
    return await _seam("_forward_agent_request")("POST", "/api/memory/graph/forget", request, body)


@router.post("/api/memory/graph/absorb")
@router.post("/v1/memory/graph/absorb")
@router.post("/api/v1/memory/graph/absorb")
async def proxy_absorb_memory_passage(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy explicit memory absorption for the authenticated user."""
    body = await _authed_json_object(request, x_supremeai_key)
    return await _seam("_forward_agent_request")("POST", "/api/memory/graph/absorb", request, body)


@router.post("/api/v1/agent/tool-calls")
@router.post("/v1/agent/tool-calls")
async def post_agent_tool_call(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy one governed tool invocation to core (MCP-gated there)."""
    body = await _authed_json_object(request, x_supremeai_key)
    return await _seam("_forward_agent_request")("POST", "/api/agent/tool-calls", request, body)


async def _forward_agent_stream(
    method: str,
    path: str,
    request: Request,
    body: Optional[dict] = None,
) -> StreamingResponse:
    """SSE passthrough to core — byte-relay, never buffered, never invented.

    The ReAct loop runs in core (``core.agent_chat_loop``); the gateway only
    relays the ``data: {json}`` frames (and the terminal ``[DONE]``) verbatim.
    Read timeout is generous because a full agent turn may take minutes.
    """
    base = _seam("_core_api_base")()
    if base is None:
        raise HTTPException(
            status_code=503,
            detail="agent stream unavailable: CORE_API_URL is not configured",
        )
    import httpx

    headers = {"Accept": "text/event-stream"}
    bearer = request.headers.get("authorization")
    if bearer:
        headers["Authorization"] = bearer
    core_key = request.headers.get("x-supremeai-key")
    if core_key:
        headers["X-SupremeAI-Key"] = core_key

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
    )
    try:
        req = client.build_request(method, f"{base}{path}", headers=headers, json=body)
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        logger.error(f"agent stream proxy: core unreachable at {base}{path}: {type(exc).__name__}")
        raise HTTPException(
            status_code=503,
            detail=f"core API unreachable for agent stream ({type(exc).__name__})",
        )

    if resp.status_code >= 400:
        try:
            payload = json.loads(resp.content or b"{}")
        except ValueError:
            payload = None
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        status = resp.status_code
        await resp.aclose()
        await client.aclose()
        if status >= 500:
            raise HTTPException(status_code=502, detail="core API failed while streaming the agent turn")
        raise HTTPException(status_code=status, detail=detail)

    async def relay() -> AsyncIterator[bytes]:
        try:
            async for chunk in resp.aiter_bytes():
                if chunk:
                    yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/v1/agent/chat")
@router.post("/v1/agent/chat")
async def post_agent_chat(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """Proxy one full autonomous agent chat turn to core (loop lives there)."""
    body = await _authed_json_object(request, x_supremeai_key)
    # বাংলা: একটি ReAct টার্নে একাধিক টুল-নির্বাহ ও সংশ্লেষণ হতে পারে — ৩০সে নয়।
    return await _seam("_forward_agent_request")(
        "POST", "/api/agent/chat", request, body, timeout=180.0
    )


@router.post("/api/v1/agent/stream")
@router.post("/v1/agent/stream")
async def post_agent_stream(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """SSE passthrough for the core agent stream (transport-only, no buffering)."""
    body = await _authed_json_object(request, x_supremeai_key)
    return await _forward_agent_stream("POST", "/api/agent/stream", request, body)
