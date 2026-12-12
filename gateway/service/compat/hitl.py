"""HITL approval bridge.

Human-in-the-loop records: register, pending, approve, reject, the SSE stream, and the
GitHub deployment-approval / PR-review bridge that actually resolves them.

বাংলা: HITL রেকর্ড ও তার GitHub-অ্যাকশন সেতু — এখানেই `_pending_hitl`-এর একমাত্র লেখক।

6 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in hitl.py via the facade at call time:

    _fc._GH_REPO
    _fc._gh
    _fc._hitl_sse_tickets
    _fc._hitl_subscribers
    _fc._now
    _fc._pending_hitl
    _fc.require_github_admin

Owned here, re-exported by the facade: _broadcast_hitl, _decide_github_deployment, _fetch_pending_environment_ids, _resolve_hitl, _submit_github_pr_review, fe_hitl_approve, fe_hitl_reject.
"""


from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .seam import fc as _fc

router = APIRouter()


def _broadcast_hitl(event_name: str, data: dict[str, Any]) -> None:
    msg = f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
    dead = []
    for q in list(_fc._hitl_subscribers):
        try:
            q.put_nowait(msg)
        except Exception:
            dead.append(q)
    for q in dead:
        _fc._hitl_subscribers.discard(q)


# ---- hitl (frontend expects these on gateway) ----
class HitlRegisterPayload(BaseModel):
    id: str
    action_name: str
    command: Optional[str] = None
    module: Optional[str] = None
    severity: str = "high"
    context: Optional[dict[str, Any]] = None
    created_at: Optional[str] = None
    status: str = "pending"


@router.post("/api/v1/hitl/register", dependencies=[Depends(_fc.require_github_admin)])
async def fe_hitl_register(payload: HitlRegisterPayload):
    record = {
        "id": payload.id,
        "action_name": payload.action_name,
        "command": payload.command,
        "module": payload.module,
        "severity": payload.severity,
        "context": payload.context or {},
        "created_at": payload.created_at or _fc._now(),
        "status": "pending",
    }
    if payload.id in _fc._pending_hitl:
        raise HTTPException(status_code=409, detail="HITL record already exists")
    _fc._pending_hitl[payload.id] = record
    _broadcast_hitl("hitl", record)
    return {"status": "ok", "record": record}


@router.get("/api/v1/hitl/pending", dependencies=[Depends(_fc.require_github_admin)])
async def fe_hitl_pending():
    # Frontend hitlService.ts expects a list of pending records
    return [r for r in _fc._pending_hitl.values() if r.get("status") == "pending"]


def _fetch_pending_environment_ids(run_id: str | int) -> list[int]:
    status, payload = _fc._gh("GET", f"/repos/{_fc._GH_REPO}/actions/runs/{run_id}/pending_deployments")
    if status != 200 or not isinstance(payload, list):
        raise HTTPException(status_code=502, detail="Could not verify pending deployment environments")
    ids: list[int] = []
    for item in payload:
        target = item.get("environment") if isinstance(item, dict) else None
        env_id = target.get("id") if isinstance(target, dict) else None
        if isinstance(env_id, bool) or not isinstance(env_id, int) or env_id <= 0:
            raise HTTPException(status_code=502, detail="Invalid pending deployment environments response")
        ids.append(env_id)
    return ids


def _decide_github_deployment(run_id: str | int, state: str, comment: str) -> dict[str, Any] | None:
    env_ids = _fetch_pending_environment_ids(run_id)
    if not env_ids:
        return None
    status, res = _fc._gh(
        "POST",
        f"/repos/{_fc._GH_REPO}/actions/runs/{run_id}/pending_deployments",
        {
            "environment_ids": env_ids,
            "state": state,
            "comment": comment,
        },
    )
    return {"status": status, "response": res}


def _submit_github_pr_review(pr_number: int | str, event: str, body: str) -> dict[str, Any]:
    status, res = _fc._gh("POST", f"/repos/{_fc._GH_REPO}/pulls/{pr_number}/reviews", {"event": event, "body": body})
    return {"status": status, "response": res}


def _resolve_hitl(rid: str, decision: str, reason: str = "Rejected by administrator") -> dict[str, Any]:
    """Resolve only a known pending record; never report an unverified side effect as success.

    The store is process-local, so ambiguous upstream outcomes must be reconciled
    manually rather than retried automatically. Multi-target actions are rejected
    before any side effect because they cannot be committed atomically.
    """
    if decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="Invalid HITL decision")
    record = _fc._pending_hitl.get(rid)
    if record is None:
        raise HTTPException(status_code=404, detail="HITL record not found")
    if record.get("status") != "pending":
        raise HTTPException(status_code=409, detail="HITL record is not pending")
    ctx = record.get("context")
    if ctx is None:
        ctx = {}
    if not isinstance(ctx, dict):
        raise HTTPException(status_code=422, detail="Invalid HITL context")
    if ctx.get("run_id") and ctx.get("pr_number"):
        raise HTTPException(status_code=422, detail="Multiple GitHub targets require separate HITL records")
    for target in ("run_id", "pr_number"):
        value = ctx.get(target)
        if value is not None and (isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit() or int(value) <= 0):
            raise HTTPException(status_code=422, detail="Invalid GitHub target identifier")

    gh_results: dict[str, Any] = {}
    result = None
    key = ""
    try:
        if ctx.get("run_id"):
            key = "deployment_approval" if decision == "approved" else "deployment_rejection"
            # GET failures/no pending environments have no mutation to reconcile.
            result = _decide_github_deployment(ctx["run_id"], decision, f"{decision.capitalize()} by administrator")
            if result is None:
                raise HTTPException(status_code=409, detail="No pending deployment environments found")
        elif ctx.get("pr_number"):
            key = "pr_review"
            event = "APPROVE" if decision == "approved" else "REQUEST_CHANGES"
            comment = "Approved by administrator" if decision == "approved" else f"Rejected by administrator: {reason}"
            result = _submit_github_pr_review(ctx["pr_number"], event, comment)
    except HTTPException:
        raise
    except Exception:
        record["status"] = "indeterminate"
        raise HTTPException(status_code=502, detail="GitHub action outcome unverified; reconcile manually") from None

    if result is not None:
        status_code = result.get("status") if isinstance(result, dict) else None
        if not isinstance(status_code, int) or not 200 <= status_code < 300:
            # A network failure or error response cannot establish whether the
            # mutation happened. Block retries until an operator reconciles it.
            record["status"] = "indeterminate"
            raise HTTPException(status_code=502, detail="GitHub action outcome unverified; reconcile manually")
        gh_results[key] = result

    record["status"] = decision
    record["resolved_at"] = _fc._now()
    if decision == "rejected":
        record["reject_reason"] = reason
    _broadcast_hitl("hitl_resolved", {"id": rid, "status": decision})
    message = f"HITL record {decision}"
    if not gh_results:
        message += "; no external action was performed"
    return {"id": rid, "status": decision, "message": message, "github": gh_results}


@router.post("/api/v1/hitl/approve/{rid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_hitl_approve(rid: str, request: Request = None):
    return _resolve_hitl(rid, "approved")


@router.post("/api/v1/hitl/reject/{rid}", dependencies=[Depends(_fc.require_github_admin)])
async def fe_hitl_reject(rid: str, request: Request = None):
    reason = "Rejected by administrator"
    if request is not None:  # Request is a Mapping — truthiness means len(scope), not presence
        raw = await request.body()
        if raw:
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                raise HTTPException(status_code=400, detail="Invalid JSON body")
            if not isinstance(body, dict):
                raise HTTPException(status_code=400, detail="JSON body must be an object")
            if body.get("reason"):
                reason = str(body["reason"])
    return _resolve_hitl(rid, "rejected", reason)


@router.post("/api/v1/hitl/sse-ticket", dependencies=[Depends(_fc.require_github_admin)])
async def fe_hitl_sse_ticket():
    """Issue a short-lived, one-time ticket for the HITL SSE stream.

    EventSource cannot send custom headers, so the admin proves identity on
    this normal (header-authenticated) request and receives a ticket that is
    then passed as a query parameter to ``/api/v1/stream/hitl``.
    """
    now = time.time()
    # Prune expired tickets.
    for t in [k for k, v in _fc._hitl_sse_tickets.items() if v < now]:
        _fc._hitl_sse_tickets.pop(t, None)
    ticket = secrets.token_urlsafe(32)
    _fc._hitl_sse_tickets[ticket] = now + 60.0
    return {"ticket": ticket}


@router.get("/api/v1/stream/hitl")
async def fe_stream_hitl(ticket: Optional[str] = Query(None)):
    now = time.time()
    expiry = _fc._hitl_sse_tickets.pop(ticket or "", 0.0)
    if not expiry or expiry < now:
        raise HTTPException(status_code=403, detail="Invalid or expired SSE ticket")
    async def gen():
        q: asyncio.Queue = asyncio.Queue()
        _fc._hitl_subscribers.add(q)
        try:
            yield "event: connected\ndata: {\"status\":\"connected\"}\n\n"
            for r in list(_fc._pending_hitl.values()):
                if r.get("status") == "pending":
                    yield f"event: hitl\ndata: {json.dumps(r)}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            _fc._hitl_subscribers.discard(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
