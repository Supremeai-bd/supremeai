"""Admin decisions API (#4052) — query agent decision metadata.

বাংলা: `GET /api/admin/decisions` — agent/task_type/outcome/since ফিল্টারসহ
decision metadata তালিকা (acceptance #6)। পড়া-শুধু (read-only) — সিদ্ধান্ত
রেকর্ডিং store API (core.learning.decision_store) দিয়েই হয়, admin API-র
মাধ্যমে নয় (provenance অখণ্ড রাখতে)।
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from api.dependencies import get_current_admin
from core.learning.decision_store import get_decision, query_decisions

router = APIRouter(prefix="/api/admin/decisions", tags=["Admin Learning"])


class DecisionRecord(BaseModel):
    id: str
    agent_type: str
    task_type: str
    decision: str
    why: str
    outcome: str
    status: str


class DecisionsResponse(BaseModel):
    count: int
    filters: dict[str, str | None]
    decisions: list[dict]


@router.get("", response_model=DecisionsResponse)
async def list_decisions(
    agent: str | None = Query(None, description="agent_type filter"),
    task_type: str | None = Query(None, description="task_type filter"),
    outcome: str | None = Query(None, description="success|fail|partial|pending"),
    since: datetime | None = Query(None, description="created_at >= since (ISO-8601)"),
    include_deprecated: bool = Query(False, description="include superseded decisions"),
    limit: int = Query(100, ge=1, le=500),
    _admin: dict = Depends(get_current_admin),
) -> DecisionsResponse:
    """Decision metadata তালিকা — ফিল্টার সাপোর্ট (acceptance #6)।"""
    rows = await query_decisions(
        agent_type=agent,
        task_type=task_type,
        outcome=outcome,
        since=since,
        status=None if include_deprecated else "active",
        limit=limit,
    )
    return DecisionsResponse(
        count=len(rows),
        filters={
            "agent": agent,
            "task_type": task_type,
            "outcome": outcome,
            "since": since.isoformat() if since else None,
            "include_deprecated": str(include_deprecated),
        },
        decisions=rows,
    )


@router.get("/{decision_id}", response_model=dict)
async def get_one_decision(
    decision_id: str,
    _admin: dict = Depends(get_current_admin),
) -> dict:
    """এক সিদ্ধান্ত + provenance chain entry-point (supersedes রেফারেন্সসহ)।"""
    row = await get_decision(decision_id)
    if row is None:
        return {"error": "decision not found", "id": decision_id}
    return row


class KnowledgeRelayRequest(BaseModel):
    """Authenticated relay payload for virtual/external AIs (Rule 13 & Rule 14)."""

    kind: str  # "decision_record" | "knowledge_share"
    repo: str = "Supremeai-bd/supremeai"
    record: dict


@router.post("/relay", response_model=dict)
async def relay_knowledge(
    payload: KnowledgeRelayRequest,
    _admin: dict = Depends(get_current_admin),
) -> dict:
    """Web/Virtual AI-র জন্য অথেনটিকেটেড knowledge relay — যাচাইকৃত JSON `ai_decision_candidates`-এ স্টেজ করে।"""
    import json
    import os
    import re
    import urllib.request
    from fastapi import HTTPException

    if payload.kind not in {"decision_record", "knowledge_share"}:
        raise HTTPException(status_code=400, detail="kind must be 'decision_record' or 'knowledge_share'")

    raw_text = json.dumps(payload.record, ensure_ascii=False)
    # Hygiene guard: block obvious secrets/tokens before staging
    if re.search(r"(ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{20,}|-----BEGIN [A-Z ]+PRIVATE KEY-----)", raw_text):
        raise HTTPException(status_code=400, detail="Blocked by hygiene guard: potential credential/secret detected")

    if payload.kind == "decision_record":
        required = {"schema", "agent", "task_type", "task_ref", "decision", "reason", "status"}
        missing = required - set(payload.record.keys())
        if missing or payload.record.get("schema") != "ai-decision-record/1":
            raise HTTPException(status_code=400, detail=f"Invalid ai-decision-record/1 payload; missing={sorted(missing)}")
    else:
        required = {"agent_name", "domain", "topic", "insight", "reusable_pattern", "source", "confidence"}
        missing = required - set(payload.record.keys())
        if missing:
            raise HTTPException(status_code=400, detail=f"Invalid knowledge-share payload; missing={sorted(missing)}")

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "") or os.getenv("SUPABASE_KEY", "")
    if not supabase_url or not supabase_key:
        raise HTTPException(status_code=503, detail="Supabase environment not configured for staging")

    row = {
        "repo": payload.repo,
        "source_kind": f"relay:{payload.kind}",
        "reason": "validated_relay_submission",
        "record_json": payload.record,
        "status": "pending_verification",
    }
    req = urllib.request.Request(
        f"{supabase_url}/rest/v1/ai_decision_candidates",
        data=json.dumps(row).encode("utf-8"),
        headers={
            "apikey": supabase_key,
            "Authorization": f"Bearer {supabase_key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return {"status": "staged", "table": "ai_decision_candidates", "candidate": body}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to stage candidate: {exc}") from exc
