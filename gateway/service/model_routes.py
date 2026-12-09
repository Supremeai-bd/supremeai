"""OpenAI-compatible /v1/models + /v1/chat/completions — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Header, Request

from .route_seam import seam as _seam

router = APIRouter()



# ── OpenAI Surface ───────────────────────────────────────────────────────────

@router.get("/v1/models")
async def list_models():
    """Returns available virtual models list (SupremeAI Sole Identity Tiers)."""
    healthy_total = _seam("squad").stats()["total_healthy_keys"] if _seam("squad") else 0
    models_data = [
        {
            "id": "supreme-core",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "adaptive-hybrid",
            "default_target": "flagship-intelligence-router",
            "healthy_keys": healthy_total + 1,
        },
        {
            "id": "supreme-spark",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "ultra-low-latency",
            "default_target": "sub-second-api-blaze",
            "healthy_keys": healthy_total + 1,
        },
        {
            "id": "supreme-reason",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "deep-reasoning",
            "default_target": "pro-compute-analytical",
            "healthy_keys": healthy_total + 1,
        },
        {
            "id": "supreme-deep",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "agentic-orchestration",
            "default_target": "large-context-deep-engine",
            "healthy_keys": healthy_total + 1,
        },
        {
            "id": "supremeai-web",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "stealth-relay",
            "default_target": "stealth-webhook-session",
            "healthy_keys": 1,
        },
        {
            "id": "supremeai-api",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "dynamic-squad",
            "default_target": "multi-key-pool",
            "healthy_keys": healthy_total,
        },
        {
            "id": "supremeai-webhook",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "stealth-relay",
            "default_target": "stealth-webhook-session",
            "healthy_keys": 1,
        },
        {
            "id": "supremeai-turbo",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "supremeai-fast",
            "default_target": "blaze-turbo-failover",
            "healthy_keys": 1,
        },
        {
            "id": "auto",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "supremeai-adaptive",
            "default_target": "auto-adaptive-router",
            "healthy_keys": healthy_total + 1,
        },
    ]
    return {"object": "list", "data": models_data}





@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")
):
    """Main OpenAI-compatible completion endpoint."""
    body = await _seam("_read_json_body")(request)
    return await _seam("_execute_chat_completion")(request, body, x_supremeai_key)
