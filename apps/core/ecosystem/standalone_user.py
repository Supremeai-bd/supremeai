"""User-authenticated endpoints (U1–U4) — standalone (#2078 D1 split)..

বাংলা: submit/cancel/SSE-events/MCP-call — চারটি ইউজার রুট।
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from ecosystem import (
    MCPOperationCategory,
    TaskOwner,
    TaskRecord,
    TaskState,
    get_mcp_skeleton,
    get_task_engine,
)
from ecosystem.standalone_deps import (
    _attach_user_to_task,
    _dump,
    _get_task_row,
    _require_user,
)
from ecosystem.standalone_models import (
    McpCallRequest,
    TaskCancelRequest,
    TaskSubmitRequest,
)
from ecosystem.users import User, UserRole

router = APIRouter()

# ===========================================================================
#  USER-AUTHENTICATED ENDPOINTS  (U1–U4)  — 4 endpoints
# ===========================================================================


@router.post("/api/v1/ecosystem/tasks", status_code=201, tags=["user"])
def submit_task(
    req: TaskSubmitRequest,
    user: User = Depends(_require_user),
) -> dict[str, Any]:
    """U1 — submit a task. ``created_by`` is forced to the caller's email; ``user_id`` injected."""
    record = TaskRecord(
        goal=req.goal,
        owner=TaskOwner.USER,
        scope=req.scope,
        success_criteria=req.success_criteria,
        capability_requirements=req.capability_requirements,
        risk_level=(req.risk_level or "LOW").upper(),
        tenant_id=req.tenant_id,
        created_by=user.email,
    )
    submitted = get_task_engine().submit(record)  # B1 fix — submit(TaskRecord).
    _attach_user_to_task(submitted.task_id, user)  # §3.3 user_id isolation.
    row = _get_task_row(submitted.task_id)
    return row or _dump(submitted)  # type: ignore[return-value]


@router.post("/api/v1/ecosystem/tasks/{task_id}/cancel", tags=["user"])
def cancel_task(
    task_id: str,
    req: TaskCancelRequest,
    user: User = Depends(_require_user),
) -> dict[str, Any]:
    """U2 — cancel a task. Caller must own it (or be admin)."""
    row = _get_task_row(task_id)
    if row is None:
        raise HTTPException(404, f"task not found: {task_id}")
    if user.role != UserRole.ADMIN and row.get("user_id") != user.user_id:
        raise HTTPException(404, f"task not found: {task_id}")
    try:
        # B2 fix — TaskEngine.cancel(tid, *, reason=..., actor=...).
        get_task_engine().cancel(task_id, reason=req.reason, actor=user.email)
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc
    return _get_task_row(task_id) or {}


@router.get("/api/v1/ecosystem/tasks/{task_id}/events", tags=["user"])
async def task_events(
    task_id: str,
    request: Request,
    user: User = Depends(_require_user),
) -> EventSourceResponse:
    """U3 — SSE stream of task state transitions (heartbeat every 15s)."""
    row = _get_task_row(task_id)
    if row is None:
        raise HTTPException(404, f"task not found: {task_id}")
    if user.role != UserRole.ADMIN and row.get("user_id") != user.user_id:
        raise HTTPException(404, f"task not found: {task_id}")

    terminal = {
        TaskState.COMPLETED.value,
        TaskState.FAILED.value,
        TaskState.CANCELLED.value,
        TaskState.ESCALATED.value,
    }

    async def event_gen() -> AsyncIterator[dict[str, str]]:
        last_state: str | None = None
        start = time.time()
        max_seconds = 600  # 10 min hard cap to avoid leaks.
        # Emit initial snapshot.
        current = _get_task_row(task_id)
        if current:
            last_state = current["state"]
            yield {"event": "task", "data": json.dumps(current, default=str)}
            if current["state"] in terminal:
                yield {"event": "close", "data": current["state"]}
                return
        while True:
            if await request.is_disconnected():
                return
            if time.time() - start > max_seconds:
                yield {"event": "close", "data": "timeout"}
                return
            await asyncio.sleep(2.0)
            current = _get_task_row(task_id)
            if not current:
                yield {"event": "close", "data": "deleted"}
                return
            if current["state"] != last_state:
                last_state = current["state"]
                yield {"event": "task", "data": json.dumps(current, default=str)}
                if current["state"] in terminal:
                    yield {"event": "close", "data": current["state"]}
                    return
            # Heartbeat every ~15s as a comment line (sse-starlette sends a `ping`).
            if int(time.time() - start) % 15 == 0:
                yield {"event": "ping", "data": str(int(time.time()))}

    return EventSourceResponse(event_gen())


@router.post("/api/v1/ecosystem/mcp/call", tags=["user"])
def mcp_call(
    req: McpCallRequest,
    user: User = Depends(_require_user),
) -> dict[str, Any]:
    """U4 — call an MCP operation. ACT-category ops require admin."""
    mcp = get_mcp_skeleton()
    ops = {op["operation"]: op["category"] for op in mcp.list_operations()}
    cat = ops.get(req.operation)
    if cat is None:
        raise HTTPException(404, f"unknown operation: {req.operation}")
    if cat == str(MCPOperationCategory.ACT) and user.role != UserRole.ADMIN:
        raise HTTPException(403, f"ACT operation '{req.operation}' requires admin role")
    # B5 fix — sync call(operation, *, params=..., correlation=..., actor=...).
    try:
        return mcp.call(
            req.operation,
            params=req.params or {},
            correlation={"actor_user_id": user.user_id},
            actor=user.email,
        )
    except Exception as exc:
        # Governance denials → 403; unknown ops → 404; everything else → 500.
        msg = str(exc)
        if "denied" in msg.lower():
            raise HTTPException(403, msg) from exc
        raise HTTPException(500, msg) from exc
