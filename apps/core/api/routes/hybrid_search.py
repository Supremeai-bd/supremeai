# SupremeAI 2.0 — Hybrid RAG Search API Router
# বাংলা মন্তব্য: প্রতি-টেন্যান্ট retriever রাখি, যাতে index বা ফল অন্য user-এ না ছড়ায়।

from collections import OrderedDict
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core.api.dependencies import get_current_user_token
from core.rag.hybrid_retriever import HybridRetriever

router = APIRouter(prefix="/api/v1/rag", tags=["RAG Hybrid Search"])

_MAX_TENANT_RETRIEVERS = 128
_retrievers: OrderedDict[str, HybridRetriever] = OrderedDict()
_retrievers_lock = threading.RLock()


def _authenticated_owner(user: dict[str, Any]) -> str:
    owner = str(user.get("sub") or user.get("user_id") or "").strip()
    if not owner:
        raise HTTPException(status_code=401, detail="Authenticated subject is required")
    return owner


def _retriever_for(owner: str) -> HybridRetriever:
    """Return the caller's isolated index, bounding process memory by tenant count."""
    with _retrievers_lock:
        retriever = _retrievers.get(owner)
        if retriever is None:
            retriever = HybridRetriever(rrf_k=60)
            _retrievers[owner] = retriever
        _retrievers.move_to_end(owner)
        while len(_retrievers) > _MAX_TENANT_RETRIEVERS:
            _retrievers.popitem(last=False)
        return retriever


class IndexRequest(BaseModel):
    documents: list[dict[str, Any]] = Field(min_length=1, max_length=1_000)


class HybridSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4_000)
    top_k: int = Field(default=10, ge=1, le=50)
    dense_results: list[dict[str, Any]] | None = Field(default=None, max_length=100)


@router.post("/index")
async def index_documents(
    req: IndexRequest,
    user: dict = Depends(get_current_user_token),
):
    """Replace only the authenticated caller's in-memory retrieval index."""
    owner = _authenticated_owner(user)
    if any(not isinstance(doc.get("text"), str) or len(doc["text"]) > 100_000 for doc in req.documents):
        raise HTTPException(status_code=422, detail="Each document needs text of at most 100000 characters")
    _retriever_for(owner).index_documents(req.documents)
    return {"status": "success", "indexed_count": len(req.documents)}


@router.post("/hybrid-search")
async def hybrid_search(
    req: HybridSearchRequest,
    user: dict = Depends(get_current_user_token),
):
    """Search only the authenticated caller's RAG index."""
    owner = _authenticated_owner(user)
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty")

    results = _retriever_for(owner).hybrid_search(
        query=req.query,
        dense_vector_results=req.dense_results,
        top_k=req.top_k,
    )
    return {
        "status": "success",
        "query": req.query,
        "results_count": len(results),
        "results": results,
    }
