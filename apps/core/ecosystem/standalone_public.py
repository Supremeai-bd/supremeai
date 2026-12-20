"""Public ecosystem endpoints (P1–P11) — standalone (#2078 D1 split)..

বাংলা: পাবলিক রুট (optional-auth scoping সহ); ট্যাগ ডেকোরেটরেই থাকে।
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from adaptive_engine._store import get_conn
from ecosystem import (
    CapabilityLifecycleState,
    ProviderKind,
    ResourceState,
    get_capability_registry,
    get_deployment_tracker,
    get_health_aggregator,
    get_mcp_skeleton,
    get_resource_registry,
)
from ecosystem.standalone_deps import (
    _REQUIRE_AUTH,
    _START_TIME,
    _VERSION,
    _dep_row_to_dict,
    _dump,
    _get_task_row,
    _list_tasks_filtered,
    _optional_user,
)
from ecosystem.standalone_models import (
    CapabilitySearchRequest,
)
from ecosystem.users import User, UserRole

router = APIRouter()

# ===========================================================================
#  PUBLIC ECOSYSTEM ENDPOINTS  (P1–P11)  — 11 endpoints
# ===========================================================================


@router.get("/health", tags=["public"])
def health() -> dict[str, Any]:
    """P1 — app-level health."""
    return {
        "status": "ok",
        "service": "supremeai-ecosystem",
        "version": _VERSION,
        "uptime": round(time.time() - _START_TIME, 2),
    }


@router.get("/api/v1/ecosystem/capabilities", tags=["public"])
def list_capabilities(
    state: str | None = None,
    category: str | None = None,
    limit: int = Query(200, le=500),
) -> list[dict[str, Any]]:
    """P2 — list capabilities."""
    caps = get_capability_registry().list(
        state=CapabilityLifecycleState(state) if state else None,
        category=category,
        limit=limit,
    )
    return [_dump(c) for c in caps]  # type: ignore[list-item]


@router.post("/api/v1/ecosystem/capabilities/search", tags=["public"])
def search_capabilities(req: CapabilitySearchRequest) -> dict[str, Any]:
    """P3 — REUSE > ADAPT > EXTEND > CREATE search (B4 fix: no category_hint)."""
    caps = get_capability_registry().search(
        req.requirement,
        signature_hint=req.signature_hint,
        limit=req.limit,
    )
    return {
        "requirement": req.requirement,
        "candidates": [_dump(c) for c in caps],
        "rule": "REUSE > ADAPT > EXTEND > CREATE",
        "gap_detected": len(caps) == 0,
    }


@router.get("/api/v1/ecosystem/capabilities/{capability_id}", tags=["public"])
def get_capability(capability_id: str) -> dict[str, Any]:
    """P4 — get one capability. 404 if missing."""
    c = get_capability_registry().get(capability_id)
    if c is None:
        raise HTTPException(404, f"capability not found: {capability_id}")
    return _dump(c)  # type: ignore[return-value]


@router.get("/api/v1/ecosystem/tasks", tags=["public"])
def list_tasks(
    state: str | None = None,
    owner: str | None = None,
    user_id: str | None = None,
    limit: int = Query(200, le=500),
    request: Request = None,
) -> list[dict[str, Any]]:
    """P5 — list tasks (PUBLIC* — authed non-admins see only their own)."""
    caller = _optional_user(request)  # type: ignore[arg-type]
    if caller is None:
        # Anonymous.
        if _REQUIRE_AUTH:
            raise HTTPException(401, "authentication required")
        # Legacy mode: return all.
        return _list_tasks_filtered(state=state, owner=owner, user_id=user_id, limit=limit)
    # Authed caller.
    if caller.role == UserRole.ADMIN:
        return _list_tasks_filtered(state=state, owner=owner, user_id=user_id, limit=limit)
    # Non-admin — restrict to own tasks.
    return _list_tasks_filtered(state=state, owner=owner, user_id=caller.user_id, limit=limit)


@router.get("/api/v1/ecosystem/tasks/{task_id}", tags=["public"])
def get_task(task_id: str, request: Request = None) -> dict[str, Any]:
    """P6 — get one task (non-admins can only fetch their own — 404 otherwise)."""
    row = _get_task_row(task_id)
    if row is None:
        raise HTTPException(404, f"task not found: {task_id}")
    caller = _optional_user(request)  # type: ignore[arg-type]
    if caller is None:
        if _REQUIRE_AUTH:
            raise HTTPException(404, f"task not found: {task_id}")
        return row
    if caller.role != UserRole.ADMIN and row.get("user_id") != caller.user_id:
        # Don't leak existence.
        raise HTTPException(404, f"task not found: {task_id}")
    return row


@router.get("/api/v1/ecosystem/resources", tags=["public"])
def list_resources(
    provider: str | None = None,
    environment: str | None = None,
    state: str | None = None,
    limit: int = Query(200, le=500),
) -> list[dict[str, Any]]:
    """P7 — list resources. (``environment`` is filtered in-memory — ResourceRegistry.list ignores it.)"""
    items = get_resource_registry().list(
        provider=ProviderKind(provider) if provider else None,
        state=ResourceState(state) if state else None,
        limit=limit,
    )
    if environment:
        items = [r for r in items if (r.metadata or {}).get("environment") == environment]
    return [_dump(r) for r in items]  # type: ignore[list-item]


@router.get("/api/v1/ecosystem/health", tags=["public"])
def ecosystem_health() -> dict[str, Any]:
    """P8 — ecosystem composite health."""
    agg = get_health_aggregator()
    return {
        "composite": str(agg.composite_status()),
        "resources": [_dump(h) for h in agg.all_latest()],
        "top_memory": [_dump(h) for h in agg.top_memory_consumers(limit=5)],
    }


@router.get("/api/v1/ecosystem/deployments", tags=["public"])
def list_deployments(
    resource_id: str | None = None,
    commit_sha: str | None = None,
    limit: int = Query(50, le=200),
) -> list[dict[str, Any]]:
    """P9 — list deployments."""
    dt = get_deployment_tracker()
    if commit_sha:
        return [_dump(d) for d in dt.list_by_commit(commit_sha, limit=limit)]  # type: ignore[list-item]
    if resource_id:
        return [_dump(d) for d in dt.list_by_resource(resource_id, limit=limit)]  # type: ignore[list-item]
    # No filter → return most recent deployments across all resources.
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ecosystem_deployments ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_dep_row_to_dict(r) for r in rows]


@router.get("/api/v1/ecosystem/deployments/trace/{commit_sha}", tags=["public"])
def trace_commit(commit_sha: str) -> dict[str, Any]:
    """P10 — deployment trace for a commit (B-fix: list_by_commit, not buggy .trace())."""
    deps = get_deployment_tracker().list_by_commit(commit_sha)
    return {
        "commit_sha": commit_sha,
        "deployments": [_dump(d) for d in deps],
        "count": len(deps),
    }


@router.get("/api/v1/ecosystem/mcp/manifest", tags=["public"])
def mcp_manifest() -> dict[str, Any]:
    """P11 — MCP operations manifest."""
    mcp = get_mcp_skeleton()
    ops = mcp.list_operations()
    cats = sorted({op["category"] for op in ops})
    return {
        "operations": ops,
        "categories": cats,
        "count": len(ops),
    }
