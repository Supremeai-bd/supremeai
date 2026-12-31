"""OpenAI parity routes (embeddings, moderations, images, stream alias) — moved out of gateway/service/app.py, behaviour unchanged (seam contract: route_seam)."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .route_seam import seam as _seam

logger = logging.getLogger("supremeai.gateway")
router = APIRouter()


async def _read_json_body(request: Request) -> dict:
    """সব নতুন OpenAI-parity রুটের জন্য একক বডি-যাচাই (400 = malformed)।"""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    if not isinstance(body, dict): raise HTTPException(status_code=400, detail="Invalid request body")
    # বাংলা মন্তব্য (#3223 / upstream UB-122): `_tool_iteration` সার্ভার-অভ্যন্তরীণ ফ্ল্যাগ —
    # chat_tool_loop নিজেই বসায় (iter_body-তে)। ক্লায়েন্ট বডিতে এলে তা যেকোনো টাইপড-কী-র
    # মডেল-অনুমতি + persistence বাইপাস করত — ingress-এই স্ট্রিপ করে বিশ্বাসের সীমা টানা হলো।
    if "_tool_iteration" in body:
        logger.warning(
            "openai_parity: client body carried internal _tool_iteration flag — "
            "stripped at ingress (model-permission/persistence bypass attempt)"
        )
        body.pop("_tool_iteration", None)
    return body


@router.post("/v1/embeddings")
@router.post("/api/v1/embeddings")
async def create_embeddings(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """OpenAI-compatible embeddings (top-provider parity; local-first engine).

    বাংলা: `gateway/service/embeddings.py` — semantic provider (opt-in Gemini)
    অথবা local deterministic 384-dim fallback; response-এর `model` সর্বদা
    যে ইঞ্জিন সত্যিই সামলালো তারই নাম (wire honesty)।
    """
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token",
        )
    body = await _read_json_body(request)
    from .embeddings import (
        MAX_CHARS_PER_INPUT,
        MAX_INPUTS_PER_REQUEST,
        EmbeddingProviderError,
        build_response,
        embed_texts,
    )

    encoding_format = body.get("encoding_format") or "float"
    # বাংলা মন্তব্য: এই literal-গুলোই একমাত্র response-body-তে যেতে পারে (issue #1840);
    # মডেল-নাম echo সহ গতিশীল বার্তা fallback-এ পড়বে।
    embedding_input_contract = (
        f"too many inputs (max {MAX_INPUTS_PER_REQUEST})",
        f"input exceeds {MAX_CHARS_PER_INPUT} characters",
        "input items must be non-empty strings",
        "encoding_format must be 'float' or 'base64'",
    )
    try:
        outcome = await embed_texts(
            body.get("input"), body.get("model"), encoding_format=encoding_format
        )
    except ValueError as exc:
        # বাংলা মন্তব্য: raise-সাইটে explicit client_message থাকলে সেটিই চুক্তি (model-echo
        # শুধু caller-এর নিজের ইনপুট); না থাকলে whitelist/fallback (issue #1840)।
        detail = getattr(exc, "client_message", None) or _seam("_contract_detail")(
            exc, embedding_input_contract, "Invalid embeddings request"
        )
        raise HTTPException(status_code=400, detail=detail) from exc
    except EmbeddingProviderError as exc:
        # semantic provider ব্যর্থ = সৎ 502; silent fallback নেই (স্পেস-মিক্সিং রোধ)।
        # বাংলা মন্তব্য: upstream কারণ লগে, body-তে ফিক্সড client_message (issue #1840)।
        logger.warning("semantic embedding provider failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(status_code=502, detail=exc.client_message) from exc
    return JSONResponse(status_code=200, content=build_response(outcome, encoding_format))


@router.post("/v1/moderations")
@router.post("/api/v1/moderations")
async def create_moderation(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """OpenAI-compatible moderation — deterministic lexical baseline +
    বিদ্যমান prompt-injection ডিটেক্টর (jailbreak ক্যাটাগরি)।"""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token",
        )
    body = await _read_json_body(request)
    from .moderation import build_response as build_moderation_response
    from .moderation import moderate_inputs

    try:
        results = moderate_inputs(body.get("input"))
    except ValueError as exc:
        # বাংলা মন্তব্য: input-shape contract literal; whitelist-বাইরের বার্তা শুধু লগে (issue #1840)।
        raise HTTPException(
            status_code=400,
            detail=_seam("_contract_detail")(
                exc,
                ("input must be a non-empty string or array of strings",),
                "Invalid moderation request",
            ),
        ) from exc
    return JSONResponse(status_code=200, content=build_moderation_response(results))


@router.post("/v1/images/generations")
@router.post("/api/v1/images/generations")
async def create_image_generation(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key"),
):
    """OpenAI-compatible image generation — HF-backed; কী ছাড়া সৎ 503
    (বানানো/mock ছবি কখনো নয়)।"""
    if not _seam("_verify_client_auth")(request, x_supremeai_key):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Invalid or missing X-SupremeAI-Key / Bearer token",
        )
    body = await _read_json_body(request)
    from .image_generation import (
        MAX_IMAGES_PER_REQUEST,
        MAX_PROMPT_CHARS,
        PUBLIC_UNAVAILABLE_MESSAGES,
        ImageGenerationUnavailable,
        generate_images,
    )
    from .image_generation import (
        build_response as build_image_response,
    )

    try:
        images = await generate_images(
            body.get("prompt"), body.get("model"), body.get("n")
        )
    except ValueError as exc:
        # বাংলা মন্তব্য: prompt/n/model validation literal whitelist (issue #1840)।
        raise HTTPException(
            status_code=400,
            detail=_seam("_contract_detail")(
                exc,
                (
                    "prompt must be a non-empty string",
                    f"prompt exceeds {MAX_PROMPT_CHARS} characters",
                    f"n must be an integer between 1 and {MAX_IMAGES_PER_REQUEST}",
                    "model must be a HuggingFace model id like 'org/name'",
                ),
                "Invalid image generation request",
            ),
        ) from exc
    except ImageGenerationUnavailable as exc:
        # বাংলা মন্তব্য: availability diagnostics কেবল ফিক্সড literal; HTTP-status সহ গতিশীল বার্তা fallback (issue #1840)।
        raise HTTPException(
            status_code=503,
            detail=_seam("_contract_detail")(
                exc,
                PUBLIC_UNAVAILABLE_MESSAGES,
                "Image generation is temporarily unavailable",
            ),
        ) from exc
    return JSONResponse(
        status_code=200,
        content=build_image_response(images, created=int(_seam("time").time())),
    )


@router.post("/api/v1/stream/chat")
@router.post("/v1/stream/chat")
async def stream_chat_alias(
    request: Request,
    x_supremeai_key: Optional[str] = Header(None, alias="X-SupremeAI-Key")
):
    """Compatibility alias for legacy chatService (satellite supremeai-studio).
    Translates { message, messages } into OpenAI { messages, stream: true } format.
    """
    try:
        raw_body = await request.json()
    except Exception:
        raw_body = {}
    if not isinstance(raw_body, dict): raise HTTPException(status_code=400, detail="Invalid request body")

    messages = raw_body.get("messages")
    if not messages and "message" in raw_body:
        messages = [{"role": "user", "content": str(raw_body["message"])}]
    elif not messages:
        messages = []

    body = dict(raw_body)
    body["messages"] = messages
    body["stream"] = True
    body.setdefault("model", "auto")

    return await _seam("_execute_chat_completion")(request, body, x_supremeai_key)
