"""
API Endpoints for Knowledge Base Interaction.
"""

import json
import threading
import uuid
from pathlib import Path
from typing import Any, NamedTuple

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from adaptive_engine.learning_loop import EvolutionSignal, get_learning_loop
from api.dependencies import get_current_user_token
from core.knowledge.facade import ask_legacy
from core.monitoring.logging_config import logger
from services.knowledge_qa import KnowledgeQAService

router = APIRouter()

# Tenant-keyed compatibility documents; the lock makes per-process mutations atomic.
_USER_KNOWLEDGE_LOCK = threading.RLock()
_USER_KNOWLEDGE_DOCS: dict[str, list[dict[str, Any]]] = {}


class ScribeQuestion(BaseModel):
    """Request model for asking a question to the Scribe."""

    question: str


class KnowledgeQuestion(BaseModel):
    """Request contract for the governed company knowledge-base skill."""

    question: str = Field(min_length=1, max_length=4_000)


def _manifest_dir():
    """Skill manifest directory — module-level helper যাতে tests monkeypatch করতে পারে।"""
    return Path(__file__).resolve().parent.parent.parent / "skills" / "manifests"


# ---------------------------------------------------------------------------
# বাংলা মন্তব্য (Wave-3 perf): Task-12-এর পর এই endpoint হট — আগে প্রতিটি search
# request-এ সব manifest JSON re-glob + re-parse + re-serialize হতো, যা প্রতি
# কলে বিশুদ্ধ নষ্ট কাজ। তাই parsed index একটি single-slot module-level cache-এ
# রাখা হলো, key = (directory path, directory mtime)। mtime বদলালেই সাথে সাথে
# rebuild হয় — তাই seed/test flow-তে fresh write সঙ্গে সঙ্গে দেখা যায় (blind TTL
# cache-এ যেমন stale থেকে যেত, তেমন নয়)। মন্তব্য: mtime check একটি stat() কল —
# এটা re-parse-এর চেয়ে অনেক সস্তা।
# ---------------------------------------------------------------------------


class _ManifestEntry(NamedTuple):
    """Pre-derived search fields for one manifest file (parsed once per mtime)."""

    name: str
    match_text: str  # json.dumps(data).lower() — matching semantics আগের মতোই (ensure_ascii=True)
    id: str
    title: str
    content: str  # json.dumps(data, ensure_ascii=False)[:400]


_manifest_cache_key: tuple[str, float] | None = None
_manifest_cache_entries: list[_ManifestEntry] = []


def _build_manifest_index(manifest_dir: Path) -> list[_ManifestEntry]:
    """Glob + parse every manifest once; malformed files are skipped LOUDLY."""
    entries: list[_ManifestEntry] = []
    for json_file in manifest_dir.glob("*.json"):
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception as e:
            # বাংলা মন্তব্য: আগে এখানে exception সম্পূর্ণ silent-এ swallow হতো —
            # কোনো manifest file corrupt/malformed হলে debug করা কঠিন হতো।
            logger.warning(
                f"[knowledge-search] Skipping malformed manifest '{json_file.name}': {e}"
            )
            continue
        stem = json_file.stem
        entries.append(
            _ManifestEntry(
                name=json_file.name,
                match_text=json.dumps(data).lower(),
                id=data.get("skill_id") or data.get("id") or stem,
                title=data.get("title") or data.get("name") or data.get("skill_id") or stem,
                content=json.dumps(data, ensure_ascii=False)[:400],
            )
        )
    return entries


def get_knowledge_qa_service() -> KnowledgeQAService:
    return KnowledgeQAService()


def _authenticated_owner(user: dict) -> str:
    """Resolve a tenant solely from the verified authentication dependency."""
    owner = str(user.get("sub") or user.get("user_id") or "").strip()
    if not owner:
        raise HTTPException(status_code=401, detail="Authenticated subject is required")
    return owner


def _store_seed_documents(owner: str, documents: list[dict[str, Any]]) -> int:
    """Store only the caller's allowlisted document fields in its tenant bucket."""
    prepared = []
    for doc in documents:
        if not isinstance(doc, dict):
            raise HTTPException(status_code=422, detail="Invalid knowledge document")
        raw_content = doc.get("content")
        if not isinstance(raw_content, str) or not raw_content.strip():
            # বাংলা: seed batch-এর খালি/কনটেন্টহীন row বাদ — অন্য বৈধ document গুলো সংরক্ষিত থাকে।
            continue
        doc_id = doc.get("id") or f"doc_{uuid.uuid4().hex}"
        if not isinstance(doc_id, str) or not doc_id.strip() or len(doc_id) > 128:
            raise HTTPException(status_code=422, detail="Invalid knowledge document id")
        content = raw_content.strip()
        if len(content) > 100_000:
            raise HTTPException(status_code=422, detail="Knowledge document content is too large")
        title = doc.get("title") or doc.get("name") or "Untitled document"
        prepared.append(
            {
                "id": doc_id,
                "title": str(title)[:200],
                "type": str(doc.get("type") or doc.get("category") or "text")[:64],
                "status": "indexed",
                "lastIndexed": "Just now",
                "isGroundingActive": True,
                "contentPreview": content[:2_000],
            }
        )
    with _USER_KNOWLEDGE_LOCK:
        current = _USER_KNOWLEDGE_DOCS.setdefault(owner, [])
        by_id = {doc["id"]: doc for doc in current}
        for doc in prepared:
            by_id[doc["id"]] = doc
        _USER_KNOWLEDGE_DOCS[owner] = list(by_id.values())
    return len(prepared)


@router.post("/knowledge/ask", tags=["Knowledge Base"])
async def ask_company_knowledge(
    request: KnowledgeQuestion,
    limit: int = Query(default=3, ge=1, le=5),
    user: dict = Depends(get_current_user_token),
):
    """Return a tenant-filtered, source-cited answer from approved knowledge only."""
    return await ask_legacy(request.question, user, limit)


@router.post("/knowledge/ask-scribe", tags=["Knowledge Base"])
async def ask_the_scribe(
    request: ScribeQuestion,
    user: dict = Depends(get_current_user_token),  # Basic security
):
    """
    Asks a question to the AI Scribe about the codebase.
    The Scribe uses a RAG approach on the indexed documentation.

    Note: this endpoint previously did `from ask_scribe import answer_question`,
    but the `ask_scribe` module never existed inside the backend package (only a
    scripts/ CLI variant did), so every call raised ModuleNotFoundError -> 500.
    It now delegates to the governed tenant-scoped KnowledgeQAService, the same
    pipeline that powers POST /knowledge/ask, and preserves the {"answer": ...}
    response contract.
    """
    result = await get_knowledge_qa_service().answer(request.question, user)
    answer = result.get("answer") if isinstance(result, dict) else result
    citations = result.get("citations", []) if isinstance(result, dict) else []
    return {"answer": answer, "citations": citations}


# বাংলা মন্তব্ত: AUDIT-018 ফিক্স — Studio Client-এর KnowledgePage.tsx এবং
# useAdminApi.ts-এর /api/knowledge/search ও /api/knowledge/seed কলগুলো
# এখন ব্যাকএন্ডে আছে (আগে 404 পেত)।
@router.post("/knowledge/search", tags=["Knowledge Base"])
async def search_knowledge(
    request: KnowledgeQuestion,
    limit: int = Query(default=10, ge=1, le=50),
    user: dict = Depends(get_current_user_token),
):
    """Search the knowledge base for relevant documents matching the query."""
    global _manifest_cache_key, _manifest_cache_entries

    manifest_dir = _manifest_dir()
    results = []
    if manifest_dir.exists():
        try:
            cache_key = (str(manifest_dir), manifest_dir.stat().st_mtime)
        except OSError as e:
            # বাংলা মন্তব্য: exists() ও stat()-এর মাঝে dir মুছে গেলে honest empty ফেরত —
            # আগেও missing dir-এ glob নীরবে খালি দিত; পার্থক্য শুধু এখন লাউড warning।
            logger.warning(f"[knowledge-search] manifest dir stat failed ({manifest_dir}): {e}")
            return {"results": [], "total": 0, "query": request.question}

        if cache_key != _manifest_cache_key:
            # বাংলা মন্তব্য: mtime বদলেছে (নতুন/বদলানো manifest) — সঙ্গে সঙ্গে rebuild,
            # ফলে seed বা নতুন manifest write করা মাত্রই পরের request-এ দেখা যায়।
            _manifest_cache_entries = _build_manifest_index(manifest_dir)
            _manifest_cache_key = cache_key

        # বাংলা মন্তব্য: Task-12 orphan-wiring — আগে raw manifest dict ফেরত যেত,
        # কিন্তু frontend KnowledgePage id/title/content/source ফিল্ড রেন্ডার করে;
        # প্রতিটি ফিল্ড manifest থেকে dynamically derive করা হয় — কোনো
        # skill-নির্দিষ্ট শব্দ hardcoded নয়, অজানা shape-এও honest fallback
        # (file stem + JSON excerpt) কাজ করে।
        question_lower = request.question.lower()
        for entry in _manifest_cache_entries:
            if question_lower in entry.match_text:
                results.append(
                    {
                        "id": entry.id,
                        "title": entry.title,
                        "content": entry.content,
                        "source": entry.name,
                        "score": None,
                    }
                )
                if len(results) >= limit:
                    break
    return {"results": results, "total": len(results), "query": request.question}


@router.post("/knowledge/seed", tags=["Knowledge Base"])
async def seed_knowledge(
    documents: list[dict] | None = Body(default=None),
    user: dict = Depends(get_current_user_token),
):
    """Persist seed documents only inside the authenticated user's tenant."""
    if documents is None:
        documents = [
            {
                "title": "Getting Started",
                "content": "Welcome to SupremeAI 2.0 knowledge base.",
                "category": "general",
            },
        ]
    seeded = _store_seed_documents(_authenticated_owner(user), documents)
    return {
        "status": "success",
        "seeded": seeded,
        "message": f"Seeded {seeded} knowledge documents",
    }


# ---------------------------------------------------------------------------
# ERR-H05 — learning-loop endpoints (previously dead 404s for the shared
# SupremeAIService client). Every signal is PERSISTED in the canonical
# adaptive_engine learning-loop store (ecosystem_evolution_signals) —
# real storage, real aggregation, nothing fabricated.
# ---------------------------------------------------------------------------

# বাংলা: client-এর LearningUpload.type union-এর সাথে সিঙ্ক করা সেট।
_LEARNING_TYPES = {
    "CODE_EDIT",
    "ERROR_REPORT",
    "SUGGESTION_FEEDBACK",
    "CODE_ANALYSIS",
    "CHAT_MESSAGE",
}
_LEARN_ROUTE_TYPES = {"CODE_EDIT", "CODE_ANALYSIS", "CHAT_MESSAGE"}
_FAILURE_ROUTE_TYPES = {"ERROR_REPORT"}
_FEEDBACK_ROUTE_TYPES = {"SUGGESTION_FEEDBACK"}


class LearningUpload(BaseModel):
    """Contract of ``packages/shared-services`` SupremeAIService.learningUpload."""

    type: str = Field(min_length=1, max_length=64)
    data: dict = Field(min_length=1)
    sessionId: str = Field(min_length=1, max_length=128)
    userId: str | None = Field(default=None, max_length=128)


def _validate_learning_type(upload_type: str, allowed: set[str]) -> None:
    if upload_type not in _LEARNING_TYPES:
        raise HTTPException(400, f"unknown learning type: {upload_type}")
    if upload_type not in allowed:
        raise HTTPException(
            400,
            f"{upload_type} signals belong on a different knowledge endpoint "
            f"(accepted here: {sorted(allowed)})",
        )


def _signal_description(upload_type: str, data: dict) -> str:
    """Derive an honest description from the REAL payload — verbatim fields."""
    if upload_type == "CODE_EDIT":
        return f"Code edit in {data.get('filePath', 'unknown path')} ({data.get('language', 'unknown lang')})"
    if upload_type == "ERROR_REPORT":
        return f"{data.get('errorType', 'error')}: {data.get('errorMessage', 'no message')}"
    if upload_type == "SUGGESTION_FEEDBACK":
        verdict = "accepted" if data.get("accepted") else "rejected"
        return f"Suggestion {verdict} (suggestionId={data.get('suggestionId', 'unknown')})"
    if upload_type == "CODE_ANALYSIS":
        return f"{data.get('language', 'unknown lang')} analysis of {data.get('filePath', 'unknown path')}"
    return f"{upload_type} learning signal"


def _record_learning_signal(upload_type: str, payload: LearningUpload, owner: str) -> str:
    """Persist a signal using only the authenticated owner, never client identity."""
    if payload.userId is not None and payload.userId != owner:
        raise HTTPException(status_code=403, detail="Cannot submit a signal for another user")
    signal = EvolutionSignal(
        kind=upload_type,
        description=_signal_description(upload_type, payload.data),
        user_id=owner,
        evidence=[
            {
                "sessionId": payload.sessionId,
                "userId": owner,
                "data": payload.data,
            }
        ],
    )
    recorded = get_learning_loop().record_signal(signal)
    return recorded.signal_id


@router.post("/knowledge/learn", tags=["Knowledge Base"])
async def learn_knowledge(
    request: LearningUpload,
    user: dict = Depends(get_current_user_token),
):
    """Record a learning signal (code edits / analyses) in the learning loop."""
    _validate_learning_type(request.type, _LEARN_ROUTE_TYPES)
    signal_id = _record_learning_signal(request.type, request, _authenticated_owner(user))
    return {
        "success": True,
        "message": f"learning signal recorded ({signal_id})",
    }


@router.post("/knowledge/failure", tags=["Knowledge Base"])
async def report_failure(
    request: LearningUpload,
    user: dict = Depends(get_current_user_token),
):
    """Record a failure/error report in the learning loop (real persistence)."""
    _validate_learning_type(request.type, _FAILURE_ROUTE_TYPES)
    signal_id = _record_learning_signal(request.type, request, _authenticated_owner(user))
    return {
        "success": True,
        "message": f"failure signal recorded ({signal_id})",
    }


@router.post("/knowledge/feedback", tags=["Knowledge Base"])
async def record_feedback(
    request: LearningUpload,
    user: dict = Depends(get_current_user_token),
):
    """Record feedback in the caller-scoped learning store.

    The legacy EvolutionEngine feedback table has no tenant column. Do not
    duplicate this request into that global table until its schema and RLS are
    tenant-aware; the authenticated learning signal is the scoped source here.
    """
    _validate_learning_type(request.type, _FEEDBACK_ROUTE_TYPES)
    owner = _authenticated_owner(user)
    signal_id = _record_learning_signal(request.type, request, owner)

    return {
        "success": True,
        "message": f"feedback signal recorded ({signal_id})",
    }


@router.get("/knowledge/stats", tags=["Knowledge Base"])
async def learning_stats(
    limit: int = Query(default=20, ge=1, le=100),
    user: dict = Depends(get_current_user_token),
):
    """Aggregate REAL learning-loop activity (no fabricated fallback data)."""
    owner = _authenticated_owner(user)
    signals = get_learning_loop().list_signals(limit=limit, user_id=owner)
    return {
        "recentActivity": [
            {
                "type": s.kind,
                "message": s.description,
                "timestamp": s.detected_at,
            }
            for s in signals
        ],
        "total": len(signals),
    }


# =========================================================================
# User Knowledge Documents Management API (Workspace grounding sync)
# =========================================================================


class KnowledgeDocCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    type: str = Field(default="markdown", max_length=64)
    sizeBytes: int = Field(default=1024, ge=0)
    tokenCount: int = Field(default=250, ge=0)
    chunkCount: int = Field(default=1, ge=0)
    status: str = Field(default="indexed", max_length=32)
    isGroundingActive: bool = Field(default=True)
    contentPreview: str = Field(default="", max_length=2_000)


class KnowledgeDocUpdate(BaseModel):
    isGroundingActive: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = Field(default=None, max_length=32)


@router.get("/user/knowledge", tags=["User Knowledge"])
@router.get("/v1/user/knowledge", tags=["User Knowledge"])
@router.get("/api/user/knowledge", tags=["User Knowledge"])
@router.get("/api/v1/user/knowledge", tags=["User Knowledge"])
async def get_user_knowledge_docs(
    user: dict = Depends(get_current_user_token),
) -> dict[str, Any]:
    """Retrieve only the authenticated user's knowledge documents."""
    owner = _authenticated_owner(user)
    with _USER_KNOWLEDGE_LOCK:
        documents = [dict(doc) for doc in _USER_KNOWLEDGE_DOCS.get(owner, [])]
    return {"documents": documents}


@router.post("/user/knowledge", tags=["User Knowledge"])
@router.post("/v1/user/knowledge", tags=["User Knowledge"])
@router.post("/api/user/knowledge", tags=["User Knowledge"])
@router.post("/api/v1/user/knowledge", tags=["User Knowledge"])
async def create_user_knowledge_doc(
    payload: KnowledgeDocCreate,
    user: dict = Depends(get_current_user_token),
) -> dict[str, Any]:
    """Create a document in the authenticated user's tenant bucket."""
    owner = _authenticated_owner(user)
    new_doc: dict[str, Any] = {
        "id": f"doc_{uuid.uuid4().hex}",
        "title": payload.title,
        "type": payload.type,
        "sizeBytes": payload.sizeBytes,
        "tokenCount": payload.tokenCount,
        "chunkCount": payload.chunkCount,
        "status": payload.status,
        "lastIndexed": "Just now",
        "isGroundingActive": payload.isGroundingActive,
        "contentPreview": payload.contentPreview or payload.title,
    }
    with _USER_KNOWLEDGE_LOCK:
        documents = _USER_KNOWLEDGE_DOCS.setdefault(owner, [])
        documents.insert(0, new_doc)
        response_documents = [dict(doc) for doc in documents]
    return {"success": True, "document": dict(new_doc), "documents": response_documents}


@router.patch("/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.patch("/v1/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.patch("/api/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.patch("/api/v1/user/knowledge/{doc_id}", tags=["User Knowledge"])
async def update_user_knowledge_doc(
    doc_id: str,
    payload: KnowledgeDocUpdate,
    user: dict = Depends(get_current_user_token),
) -> dict[str, Any]:
    """Update a document only if it belongs to the authenticated user."""
    owner = _authenticated_owner(user)
    with _USER_KNOWLEDGE_LOCK:
        for doc in _USER_KNOWLEDGE_DOCS.get(owner, []):
            if doc["id"] == doc_id:
                if payload.isGroundingActive is not None:
                    doc["isGroundingActive"] = payload.isGroundingActive
                if payload.title is not None:
                    doc["title"] = payload.title
                if payload.status is not None:
                    doc["status"] = payload.status
                doc["lastIndexed"] = "Just now"
                return {"success": True, "document": dict(doc)}
    raise HTTPException(status_code=404, detail="Knowledge document not found")


@router.delete("/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.delete("/v1/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.delete("/api/user/knowledge/{doc_id}", tags=["User Knowledge"])
@router.delete("/api/v1/user/knowledge/{doc_id}", tags=["User Knowledge"])
async def delete_user_knowledge_doc(
    doc_id: str,
    user: dict = Depends(get_current_user_token),
) -> dict[str, Any]:
    """Remove a document only from the authenticated user's tenant bucket."""
    owner = _authenticated_owner(user)
    with _USER_KNOWLEDGE_LOCK:
        documents = _USER_KNOWLEDGE_DOCS.get(owner, [])
        kept = [doc for doc in documents if doc["id"] != doc_id]
        if len(kept) == len(documents):
            raise HTTPException(status_code=404, detail="Knowledge document not found")
        _USER_KNOWLEDGE_DOCS[owner] = kept
        response_documents = [dict(doc) for doc in kept]
    return {"success": True, "documents": response_documents}

