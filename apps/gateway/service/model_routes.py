"""OpenAI-compatible /v1/models + /v1/chat/completions — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from . import brain_adapter as _brain_adapter
from .route_seam import seam as _seam

router = APIRouter()


def _attach_answer_metadata(response: Any, body: Any) -> Any:
    """Production-path answer metadata: F4 verification label + F2 hook.

    F4 (Refs #2539 → #2514 F4/G4 → #4): task-like non-stream answers carry
    the evidence-gated ``verification`` label (honest ``unverified`` —
    never an implied fulfillment). F2 (Refs #2527): the experience hook
    fires here too — this router is the Docker entrypoint path
    (``gateway.service.app:app``), so the endpoint-level wiring must live
    here, not only in the secondary ``gateway/main.py`` app.

    Fail-open by contract: any failure returns the original response
    untouched; smalltalk/error/stream responses are never rebuilt.
    """
    try:
        if not isinstance(body, dict) or body.get("stream"):
            return response
        messages = body.get("messages")
        if isinstance(response, dict):
            payload: Any = response
            is_json_response = False
        else:
            try:
                payload = json.loads(bytes(response.body))
            except Exception:
                return response
            if not isinstance(payload, dict):
                return response
            is_json_response = True
        attached = _brain_adapter.attach_verification_label(messages, False, payload)
        # F2: flag-gated no-op unless BRAIN_EXPERIENCE_ENABLED is configured.
        _brain_adapter.schedule_experience_record(messages, False, payload)
        if not attached or not is_json_response:
            return response
        headers = {
            key: value
            for key, value in response.headers.items()
            if key.lower() not in {"content-length", "content-type"}
        }
        return JSONResponse(
            status_code=response.status_code, content=payload, headers=headers
        )
    except Exception:
        return response



# ── OpenAI Surface ───────────────────────────────────────────────────────────

@router.get("/v1/models")
async def list_models(request: Request):
    """Returns available virtual models list (SupremeAI Sole Identity Tiers).

    #2596 E2: a key_type-typed credential sees only its type's models —
    "কোন API key-এ কোন কোন model চলে" এদেরই সৎ সংকুচিত দৃশ্য। Untyped
    key/session/guest আগের মতোই পুরো তালিকা (fail-open pass-through)।
    """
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
        # বাংলা মন্তব্য (plan 0.4): supreme-tiny-brain আগে শুধু api_key_types.json-এ
        # ছিল (৪টি key-type-এ allowed) কিন্তু এই ক্যাটালগে অনুপস্থিত — typed key
        # তালিকায় কখনো দেখত না, অথচ chat ডাকলে generic cascade দিয়ে চলত।
        # এখন ক্যাটালগ = key-type union (parity test test_model_catalog_parity পিন করে)।
        {
            "id": "supreme-tiny-brain",
            "object": "model",
            "owned_by": "supremeai",
            "provider": "compact-efficient",
            "default_target": "tiny-brain-efficient-router",
            "healthy_keys": healthy_total + 1,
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
    try:
        from .key_type_policy import filter_models_list
    except ImportError:  # pragma: no cover — flat deploy layout
        from key_type_policy import filter_models_list  # type: ignore[no-redef]
    state = getattr(request, "state", None)
    record = getattr(state, "api_key_auth", None) or getattr(state, "key_record", None)
    models_data = filter_models_list(record, models_data)
    return {"object": "list", "data": models_data}





@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")
):
    """Main OpenAI-compatible completion endpoint."""
    body = await _seam("_read_json_body")(request)
    response = await _seam("_execute_chat_completion")(request, body, x_supremeai_key)
    return _attach_answer_metadata(response, body)
