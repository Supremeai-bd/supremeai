"""POST /v1/brain/embed — brain semantic embeddings endpoint (plan 2.2).

বাংলা: gateway-এর embeddings provider chain থেকে ডাকা হয়
(SUPREMEAI_EMBEDDINGS_PROVIDER=brain)। Encoder semantic_encoder.py — fastembed
ONNX INT8 lazy backend; model `SUPREMEAI_BRAIN_MINILM_MODEL` দিয়ে বদলানো যায়
(বাংলা recall-এর জন্য প্রস্তাবিত: intfloat/multilingual-e5-small, 384-dim —
pgvector vector(384) অপরিবর্তিত থাকে)।

Honesty contract: encoder disabled/unavailable হলে বানানো vector নয় — সৎ 503
(reason সহ)। Gateway তখন EmbeddingProviderError হিসেবে 502 দেয়; hashed-local
fallback-এর সাথে vector space মেশানো হয় না।

Auth: কোনো internal token configure থাকলে (INTERNAL_API_KEY /
WORKER_AUTH_TOKEN / SUPREMEAI_API_KEY) X-Internal-Api-Key বা Bearer আবশ্যক
(mesh_tasks.py-এর একই token model); কোনোটিই না থাকলে single-service dev
মোডে খোলা।
"""

from __future__ import annotations

import hmac
import os
from typing import Literal

from core.monitoring.logging_config import logger
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/v1/brain", tags=["brain-embed"])

MAX_TEXTS = 32
MAX_CHARS = 8192


class EmbedRequest(BaseModel):
    texts: list[str]
    kind: Literal["query", "passage"] = "passage"


def _expected_tokens() -> list[str]:
    return [
        t
        for t in (
            os.getenv("INTERNAL_API_KEY"),
            os.getenv("WORKER_AUTH_TOKEN"),
            os.getenv("SUPREMEAI_API_KEY"),
        )
        if t
    ]


def _check_internal_auth(x_internal_api_key: str | None, authorization: str | None) -> None:
    expected = _expected_tokens()
    if not expected:
        return  # single-service dev: no internal credential configured
    presented = (x_internal_api_key or "").strip()
    if not presented and authorization and authorization.lower().startswith("bearer "):
        presented = authorization[7:].strip()
    if not presented or not any(
        hmac.compare_digest(presented.encode(), token.encode()) for token in expected
    ):
        raise HTTPException(status_code=401, detail="Internal API key required")


@router.post("/embed")
async def brain_embed(
    req: EmbedRequest,
    x_internal_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
):
    _check_internal_auth(x_internal_api_key, authorization)

    from core.services.brain import semantic_encoder

    texts = req.texts
    if not texts or len(texts) > MAX_TEXTS:
        raise HTTPException(
            status_code=400, detail=f"texts must contain 1..{MAX_TEXTS} items"
        )
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=400, detail="text items must be non-empty strings")
        if len(text) > MAX_CHARS:
            raise HTTPException(
                status_code=400, detail=f"text items must be <= {MAX_CHARS} characters"
            )

    vectors = semantic_encoder.encode_batch(texts, kind=req.kind)
    if vectors is None:
        logger.info(
            "brain embed unavailable (enabled=%s model=%s)",
            semantic_encoder.is_enabled(),
            semantic_encoder.configured_model_id(),
        )
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Semantic encoder unavailable on the brain service",
                "reason": "semantic_encoder_unavailable",
                "model": semantic_encoder.configured_model_id(),
                "enabled": semantic_encoder.is_enabled(),
            },
        )
    return {
        "embeddings": vectors,
        "model": semantic_encoder.configured_model_id(),
        "dim": len(vectors[0]) if vectors else semantic_encoder.EMBEDDING_DIM,
        "count": len(vectors),
        "kind": req.kind,
    }
