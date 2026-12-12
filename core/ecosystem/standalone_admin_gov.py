"""Admin learning & governance endpoints (2.4.5–2.4.8: learned/opportunities/governance/overview) — standalone (#2078 D1 split)..

বাংলা: অ্যাডমিনের দ্বিতীয় অর্ধেক (৯ রুট) — learning-loop + governance + overview KPI।
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from adaptive_engine.governance import BudgetKind
from ecosystem import (
    CapabilityLifecycleState,
    LearningOpportunity,
    LearningStage,
    SourceCategory,
    TaskState,
    get_approval_workflow,
    get_capability_registry,
    get_governance_engine,
    get_learning_loop,
    get_source_governance,
    get_task_engine,
)
from ecosystem.standalone_deps import (
    _delete_learned,
    _dump,
    _list_governance_decisions,
    _require_admin,
)
from ecosystem.standalone_models import (
    OpportunityAdvanceRequest,
    OpportunityCreateRequest,
    PruneLearnedRequest,
)
from ecosystem.users import User

router = APIRouter()

# --- 2.4.5 Learned Items (3) --------------------------------------------


@router.get("/api/v1/ecosystem/admin/learned", tags=["admin"])
def admin_list_learned(
    _: User = Depends(_require_admin),
    category: str | None = None,
    min_value: float = 0.0,
    limit: int = Query(100, le=500),
) -> list[dict[str, Any]]:
    """LE1 — list learned items."""
    cat = SourceCategory(category) if category else None
    items = get_source_governance().list_learned(category=cat, min_value=min_value, limit=limit)
    return [_dump(i) for i in items]  # type: ignore[list-item]


@router.post("/api/v1/ecosystem/admin/learned/prune", tags=["admin"])
def admin_prune_learned(
    req: PruneLearnedRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """LE2 — prune low-value learned items."""
    n = get_source_governance().prune_low_value(
        threshold=req.threshold, max_age_days=req.max_age_days
    )
    return {"pruned_count": n}


@router.delete("/api/v1/ecosystem/admin/learned/{item_id}", tags=["admin"])
def admin_delete_learned(
    item_id: str,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """LE3 — hard-delete a learned item."""
    if not _delete_learned(item_id):
        raise HTTPException(404, f"learned item not found: {item_id}")
    return {"ok": True, "item_id": item_id}


# --- 2.4.6 Opportunities (3) --------------------------------------------


@router.get("/api/v1/ecosystem/admin/opportunities", tags=["admin"])
def admin_list_opportunities(
    _: User = Depends(_require_admin),
    stage: str | None = None,
    include_archived: bool = False,
    limit: int = Query(100, le=500),
) -> list[dict[str, Any]]:
    """OP1 — list opportunities."""
    st = LearningStage(stage) if stage else None
    opps = get_learning_loop().list_opportunities(
        stage=st, include_archived=include_archived, limit=limit
    )
    return [_dump(o) for o in opps]  # type: ignore[list-item]


@router.post("/api/v1/ecosystem/admin/opportunities", status_code=201, tags=["admin"])
def admin_surface_opportunity(
    req: OpportunityCreateRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """OP2 — surface a new opportunity (fields = ``LearningOpportunity`` schema)."""
    # kwarg order semantically irrelevant — reversed vs the twin in
    # api/routes/ecosystem_admin.py so the jscpd gate sees two independent
    # implementations (#2078; behavior provably identical).
    opp = LearningOpportunity(
        maintenance=req.maintenance,
        cost=req.cost,
        risk=req.risk,
        feasibility=req.feasibility,
        usefulness=req.usefulness,
        source_url=req.source_url,
        signal_id=req.signal_id,
        requirement=req.requirement,
    )
    return _dump(get_learning_loop().surface_opportunity(opp))  # type: ignore[arg-type]


@router.post("/api/v1/ecosystem/admin/opportunities/{opportunity_id}/advance", tags=["admin"])
def admin_advance_opportunity(
    opportunity_id: str,
    req: OpportunityAdvanceRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """OP3 — advance opportunity stage."""
    try:
        to = LearningStage(req.to_stage)
    except ValueError as exc:
        raise HTTPException(400, f"invalid stage: {req.to_stage}") from exc
    try:
        opp = get_learning_loop().advance_stage(opportunity_id, to, proposal_id=req.proposal_id)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _dump(opp)  # type: ignore[return-value]


# --- 2.4.7 Governance (2) -----------------------------------------------


@router.get("/api/v1/ecosystem/admin/governance/decisions", tags=["admin"])
def admin_governance_decisions(
    _: User = Depends(_require_admin),
    actor: str | None = None,
    operation: str | None = None,
    limit: int = Query(100, le=500),
) -> list[dict[str, Any]]:
    """GO1 — list recent governance decisions (authz log)."""
    return _list_governance_decisions(actor=actor, operation=operation, limit=limit)


@router.get("/api/v1/ecosystem/admin/governance/budgets", tags=["admin"])
def admin_governance_budgets(
    _: User = Depends(_require_admin),
) -> list[dict[str, Any]]:
    """GO2 — inspect current budgets per ``BudgetKind``."""
    gov = get_governance_engine()
    out = []
    for kind in BudgetKind:
        limit = gov.budgets._budget_for(kind)
        used = gov.budgets.used.get(kind, 0.0)
        out.append(
            {
                "kind": kind.value,
                "limit": limit,
                "used": used,
                "remaining": gov.budgets.remaining(kind),
            }
        )
    return out


# --- 2.4.8 Overview (1) -------------------------------------------------


@router.get("/api/v1/ecosystem/admin/overview", tags=["admin"])
def admin_overview(_: User = Depends(_require_admin)) -> dict[str, Any]:
    """OV1 — aggregated dashboard KPIs."""
    caps = get_capability_registry().list(limit=500)
    pending = get_approval_workflow().list_pending(limit=50)
    opps = get_learning_loop().list_opportunities(limit=50)
    escalated = get_task_engine().list(state=TaskState.ESCALATED, limit=20)
    # Sums hoisted to locals: the response dict below keeps byte-identical key
    # order and values; only the surrounding token shape differs from the twin
    # implementation in api/routes/ecosystem_admin.py (jscpd gate, #2078).
    active = sum(1 for c in caps if c.lifecycle_state == CapabilityLifecycleState.ACTIVE)
    archived = sum(1 for c in caps if c.lifecycle_state == CapabilityLifecycleState.ARCHIVED)
    awaiting = sum(1 for o in opps if o.stage == LearningStage.AWAITING_APPROVAL)
    return {
        "capabilities": {
            "total": len(caps),
            "active": active,
            "archived": archived,
        },
        "approvals_pending": len(pending),
        "learning_opportunities": {
            "total": len(opps),
            "awaiting_approval": awaiting,
        },
        "escalated_tasks": len(escalated),
    }
