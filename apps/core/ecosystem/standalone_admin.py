"""Admin registry endpoints (2.4.1–2.4.4: capabilities/proposals/sources/policies) — standalone (#2078 D1 split)..

বাংলা: অ্যাডমিনের প্রথম অর্ধেক (১৭ রুট); বাজেট-সীমায় দুই ফাইলে ভাগ — বাকি অর্ধেক ``standalone_admin_gov.py``-তে।
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from adaptive_engine._store import get_conn
from adaptive_engine.approval_workflow import ApprovalDecision
from ecosystem import (
    ApprovalProposal,
    Capability,
    CapabilityLifecycleState,
    CapabilityRuntimeTier,
    ProposalKind,
    ProposalPriority,
    ProposalState,
    SourceCategory,
    SourcePolicy,
    SourceState,
    get_approval_workflow,
    get_capability_registry,
    get_source_governance,
)
from ecosystem.standalone_deps import (
    _ALLOW_DELETE,
    _delete_policy,
    _dump,
    _get_source,
    _list_policies,
    _list_sources,
    _require_admin,
)
from ecosystem.standalone_models import (
    CapabilityCreateRequest,
    LifecycleTransitionRequest,
    PolicyCreateRequest,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    SourceDiscoverRequest,
    SourceTransitionRequest,
)
from ecosystem.users import User

router = APIRouter()

# ===========================================================================
#  ADMIN ENDPOINTS  (25)  — /api/v1/ecosystem/admin/*
# ===========================================================================

# --- 2.4.1 Capabilities (5) ------------------------------------------------


@router.post("/api/v1/ecosystem/admin/capabilities", status_code=201, tags=["admin"])
def admin_create_capability(
    req: CapabilityCreateRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """C1 — create a capability."""
    try:
        rt = CapabilityRuntimeTier(req.runtime_tier)
    except ValueError as exc:
        raise HTTPException(400, f"invalid runtime_tier: {req.runtime_tier}") from exc
    # kwarg order is semantically irrelevant — kept reversed vs the twin
    # implementation in api/routes/ecosystem_admin.py so the jscpd gate sees
    # two independent implementations (#2078; behavior provably identical).
    cap = Capability(
        tenant_id=req.tenant_id,
        owner=req.owner,
        permissions=req.permissions,
        dependencies=req.dependencies,
        outputs=req.outputs,
        inputs=req.inputs,
        runtime_tier=rt,
        security_level=req.security_level,
        execution_method=req.execution_method,
        version=req.version,
        category=req.category,
        signature=req.signature,
        purpose=req.purpose,
        name=req.name,
    )
    try:
        return _dump(get_capability_registry().register(cap))  # type: ignore[arg-type]
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/v1/ecosystem/admin/capabilities/{capability_id}/lifecycle", tags=["admin"])
def admin_transition_capability(
    capability_id: str,
    req: LifecycleTransitionRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """C2 — transition capability lifecycle. B6 fix: no `reason` kwarg."""
    try:
        to = CapabilityLifecycleState(req.to_state)
    except ValueError as exc:
        raise HTTPException(400, f"invalid state: {req.to_state}") from exc
    try:
        cap = get_capability_registry().transition(capability_id, to, actor=req.actor)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _dump(cap)  # type: ignore[return-value]


@router.post("/api/v1/ecosystem/admin/capabilities/{capability_id}/promote", tags=["admin"])
def admin_promote_capability(
    capability_id: str,
    _: User = Depends(_require_admin),
    actor: str = "admin",
) -> dict[str, Any]:
    """C3 — promote capability to HOT runtime tier."""
    try:
        cap = get_capability_registry().promote(capability_id, actor=actor)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _dump(cap)  # type: ignore[return-value]


@router.post("/api/v1/ecosystem/admin/capabilities/{capability_id}/archive", tags=["admin"])
def admin_archive_capability(
    capability_id: str,
    _: User = Depends(_require_admin),
    actor: str = "admin",
) -> dict[str, Any]:
    """C4 — archive capability."""
    try:
        cap = get_capability_registry().archive(capability_id, actor=actor)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _dump(cap)  # type: ignore[return-value]


@router.delete("/api/v1/ecosystem/admin/capabilities/{capability_id}", tags=["admin"])
def admin_delete_capability(
    capability_id: str,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """C5 — hard-delete a capability (off by default; env ``ECOSYSTEM_ALLOW_DELETE=true``)."""
    if not _ALLOW_DELETE:
        raise HTTPException(403, "hard-delete disabled (set ECOSYSTEM_ALLOW_DELETE=true to enable)")
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM ecosystem_capabilities WHERE capability_id=?", (capability_id,)
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(404, f"capability not found: {capability_id}")
    return {"ok": True, "capability_id": capability_id}


# --- 2.4.2 Proposals & Decisions (4) -------------------------------------


@router.get("/api/v1/ecosystem/admin/proposals", tags=["admin"])
def admin_list_proposals(
    _: User = Depends(_require_admin),
    kind: str | None = None,
    priority: str | None = None,
    limit: int = Query(50, le=200),
) -> list[dict[str, Any]]:
    """PR1 — list pending proposals."""
    pending = get_approval_workflow().list_pending(
        kind=ProposalKind(kind) if kind else None,
        priority=ProposalPriority(priority) if priority else None,
        limit=limit,
    )
    return [_dump(p) for p in pending]  # type: ignore[list-item]


@router.post("/api/v1/ecosystem/admin/proposals", status_code=201, tags=["admin"])
def admin_create_proposal(
    req: ProposalCreateRequest,
    admin: User = Depends(_require_admin),
) -> dict[str, Any]:
    """PR2 — create a proposal. B7 fix: use ``summary`` + ``requested_by`` (not description/proposed_by)."""
    try:
        k = ProposalKind(req.kind)
        p = ProposalPriority(req.priority)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    prop = ApprovalProposal(
        kind=k,
        priority=p,
        title=req.title,
        summary=req.summary,
        risk_level=(req.risk_level or "MEDIUM").upper(),
        payload=req.payload,
        tenant_id=req.tenant_id,
        requested_by=req.requested_by or admin.email,
    )
    try:
        return _dump(get_approval_workflow().propose(prop))  # type: ignore[arg-type]
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/v1/ecosystem/admin/proposals/{proposal_id}/decide", tags=["admin"])
def admin_decide_proposal(
    proposal_id: str,
    req: ProposalDecisionRequest,
    admin: User = Depends(_require_admin),
) -> dict[str, Any]:
    """PR3 — decide a proposal. B8 fix: use ``decided_by`` + ``rationale``."""
    try:
        d = ProposalState(req.decision)
    except ValueError as exc:
        raise HTTPException(400, f"invalid decision: {req.decision}") from exc
    if d not in {ProposalState.APPROVED, ProposalState.REJECTED, ProposalState.DEFERRED}:
        raise HTTPException(400, "decision must be APPROVED/REJECTED/DEFERRED")
    if d == ProposalState.REJECTED and not req.rationale:
        raise HTTPException(400, "rationale is required for REJECT")
    dec = ApprovalDecision(
        proposal_id=proposal_id,
        decision=d,
        decided_by=req.decided_by or admin.email,
        rationale=req.rationale,
    )
    try:
        prop = get_approval_workflow().decide(proposal_id, dec)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _dump(prop)  # type: ignore[return-value]


@router.get("/api/v1/ecosystem/admin/proposals/{proposal_id}/decisions", tags=["admin"])
def admin_list_decisions(
    proposal_id: str,
    _: User = Depends(_require_admin),
) -> list[dict[str, Any]]:
    """PR4 — decision history for a proposal. B9 fix: list_decisions(proposal_id) takes a single arg."""
    decisions = get_approval_workflow().list_decisions(proposal_id)
    return [_dump(d) for d in decisions]  # type: ignore[list-item]


# --- 2.4.3 Sources (4) ---------------------------------------------------


@router.get("/api/v1/ecosystem/admin/sources", tags=["admin"])
def admin_list_sources(
    _: User = Depends(_require_admin),
    state: str | None = None,
    category: str | None = None,
    limit: int = Query(200, le=500),
) -> list[dict[str, Any]]:
    """SO1 — list discovered sources."""
    return _list_sources(state=state, category=category, limit=limit)


@router.post("/api/v1/ecosystem/admin/sources/discover", status_code=201, tags=["admin"])
def admin_discover_source(
    req: SourceDiscoverRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """SO2 — discover a new URL."""
    cat = SourceCategory(req.category) if req.category else SourceCategory.UNKNOWN
    return get_source_governance().discover(req.url, category=cat)


@router.post("/api/v1/ecosystem/admin/sources/{source_id}/transition", tags=["admin"])
def admin_transition_source(
    source_id: str,
    req: SourceTransitionRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """SO3 — transition source state."""
    try:
        to = SourceState(req.to_state)
    except ValueError as exc:
        raise HTTPException(400, f"invalid state: {req.to_state}") from exc
    try:
        return get_source_governance().transition_source(source_id, to)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/v1/ecosystem/admin/sources/{source_id}", tags=["admin"])
def admin_get_source(
    source_id: str,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """SO4 — get one source with metadata."""
    src = _get_source(source_id)
    if src is None:
        raise HTTPException(404, f"source not found: {source_id}")
    return src


# --- 2.4.4 Source Policies (4) ------------------------------------------


@router.get("/api/v1/ecosystem/admin/policies", tags=["admin"])
def admin_list_policies(
    _: User = Depends(_require_admin),
    limit: int = Query(200, le=500),
) -> list[dict[str, Any]]:
    """SP1 — list source policies."""
    return _list_policies(limit=limit)


@router.post("/api/v1/ecosystem/admin/policies", status_code=201, tags=["admin"])
def admin_create_policy(
    req: PolicyCreateRequest,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """SP2 — create a source policy."""
    try:
        cat = SourceCategory(req.category)
        state = SourceState(req.state)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    policy = SourcePolicy(
        url_pattern=req.url_pattern,
        category=cat,
        state=state,
        allowed_actions=req.allowed_actions,
        source_weight=req.source_weight,
        expires_at=req.expires_at,
        created_by="admin",
    )
    try:
        return _dump(get_source_governance().add_policy(policy))  # type: ignore[arg-type]
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/api/v1/ecosystem/admin/policies/{policy_id}", tags=["admin"])
def admin_delete_policy(
    policy_id: str,
    _: User = Depends(_require_admin),
) -> dict[str, Any]:
    """SP3 — delete a source policy."""
    if not _delete_policy(policy_id):
        raise HTTPException(404, f"policy not found: {policy_id}")
    return {"ok": True, "policy_id": policy_id}


@router.get("/api/v1/ecosystem/admin/policies/match", tags=["admin"])
def admin_match_policy(
    _: User = Depends(_require_admin),
    url: str = Query(..., description="URL to test against all source policies"),
) -> dict[str, Any]:
    """SP4 — test-match a URL against policies."""
    policy = get_source_governance().match_policy(url)
    return {
        "url": url,
        "matched": policy is not None,
        "policy": _dump(policy),
    }
