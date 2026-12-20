# backend/api/routes/agent.py
"""Autonomous Agent Execution Route (canonical execution surface — ``/api/v1/agents``).

ERR-H07 CONTRACT (2026-09-16): the backend intentionally exposes TWO agent
surfaces — do not merge them casually:

- ``/api/agents``        (``api.routes.agents``, USER token)  → read-only
  catalog + status + research tools for human users / the Studio client.
- ``/api/v1/agents``     (THIS module, INTEGRATION JWT via
  ``verify_autonomous_agent_token``) → the single canonical EXECUTION
  surface for autonomous agent tasks (frontend ``agentService`` and
  external integrations).

Both prefixes are versioned deliberately; a drift-guard contract test
(``backend/tests/api/test_agent_execute_contract.py``) pins the mount
sites so a third surface or a silent prefix change fails CI.

Provides:
- POST /api/v1/agents/execute: autonomous agent task execution.
  - ``auto_execute=true``  → full execution, offloaded to a worker thread
    (ERR-H08 fix: ``AutonomousAgent.execute`` is synchronous and used to
    block the event loop for the whole run). #2161: while the runner's steps
    have no wired executors the status is ``unsupported`` (plan returned,
    nothing executed) — never ``success``.
  - ``auto_execute=false`` → honest PLAN-ONLY response (the field used to
    be declared but never read — the route pretended to support a mode it
    did not implement). No steps are run in this mode.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.dependencies import verify_autonomous_agent_token
from core.errors.error_bus import with_error_bus
from core.messaging.event_bus import ErrorContext, ErrorEvent, error_event_bus
from core.monitoring.logging_config import logger

router = APIRouter(prefix="/api/v1/agents", tags=["Autonomous Agents"])


# Strict Pydantic Schema for Input Validation
class AgentTaskRequest(BaseModel):
    task_id: str = Field(..., description="Unique ID for the task")
    prompt: str = Field(..., min_length=10, max_length=5000)
    auto_execute: bool = Field(
        default=False,
        description=(
            "true → run the task now (offloaded to a worker thread); "
            "false → return the plan only, nothing is executed."
        ),
    )


class AgentTaskResponse(BaseModel):
    status: str
    result: str
    # বাংলা মন্তব্য (#2165): পুরনো status/result অক্ষুণ্ণ; রসিদ যোগ করা হচ্ছে।
    receipts: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Per-step capability receipts (agent-capability-receipts contract).",
    )
    capability_status: str | None = Field(
        default=None,
        description="Aggregate of the receipts; null when the runner reported none.",
    )


def _render_plan(plan: dict) -> str:
    """Human-readable plan text (verbatim from the planner, no embellishment)."""
    lines = [plan.get("summary") or "Plan generated."]
    steps = plan.get("steps") or []
    if steps:
        lines.extend(f"{i}. {step}" for i, step in enumerate(steps, start=1))
    return "\n".join(lines)


def _execution_response(task_id: str, exec_res: dict) -> AgentTaskResponse:
    """বাংলা মন্তব্য (#2161): execution ফলাফল → সৎ response।

    - ``success`` কেবল তখনই, যখন runner নিজে success=True বলেছে।
    - ``unsupported`` — কোনো step-এর executor wired নেই; কিছুই চালানো হয়নি, তাই
      plan ফেরত দিই (plan_only-এর সমতুল্য), কখনো "completed" বলি না।
    - ``failed`` — বার্তায় কখনো "completed successfully" থাকবে না।
    """
    succeeded = exec_res.get("success") is True
    status = exec_res.get("status") or ("success" if succeeded else "failed")
    # বাংলা মন্তব্য (#2165): রানার রসিদ দিলে তা যাচাই করে পাস করা হয়; না দিলে খালি তালিকা।
    from core.agents.framework.capability_receipts import aggregate_status

    receipts = list(exec_res.get("receipts") or [])
    capability_status = (
        aggregate_status(receipts) if receipts else exec_res.get("capability_status")
    )
    if status == "success" and succeeded:
        output = exec_res.get("output")
        return AgentTaskResponse(
            status="success",
            result=str(output) if output else f"Task {task_id} completed.",
            receipts=receipts,
            capability_status=capability_status,
        )
    if status == "unsupported":
        steps = ", ".join(exec_res.get("unsupported_steps") or []) or "unknown"
        return AgentTaskResponse(
            status="unsupported",
            result=(
                f"Task {task_id} was NOT executed: no executor is wired for step(s): {steps}.\n"
                + _render_plan(exec_res.get("plan") or {})
            ),
            receipts=receipts,
            capability_status=capability_status,
        )
    errors = [str(e) for e in exec_res.get("errors") or [] if e]
    detail = "; ".join(errors)[:500] if errors else "no step reported a result"
    return AgentTaskResponse(
        status="failed",
        result=f"Task {task_id} failed: {detail}",
        receipts=receipts,
        capability_status=capability_status,
    )


@router.post("/execute", response_model=AgentTaskResponse)
@with_error_bus("execute_agent_task")
async def execute_agent_task(
    request: Request,
    payload: AgentTaskRequest,
    user: dict = Depends(verify_autonomous_agent_token),
) -> AgentTaskResponse:
    """
    Triggers an autonomous agent task safely.

    বাংলা মন্তব্য: API রাউটারটি হবে একদম পরিষ্কার (Clean Architecture)।
    এটি সরাসরি লজিক এক্সিকিউট না করে সার্ভিসের কাছে কাজ ডেলিগেট করবে।
    """
    correlation_id = getattr(request.state, "correlation_id", "unknown")

    # Issue #685 (Domain 15): explicit correlation-aware log for this
    # high-traffic execution surface (the id is also auto-injected into every
    # loguru record by SupremeContextMiddleware's contextualize scope).
    logger.info(
        "[agent.execute] task_id=%s auto_execute=%s correlation_id=%s",
        payload.task_id,
        payload.auto_execute,
        correlation_id,
    )

    try:
        from fastapi.concurrency import run_in_threadpool

        from brain.autonomous_agent import AutonomousAgent
        from core.agents.framework.capability_receipts import aggregate_status, make_receipt

        agent = AutonomousAgent(name=f"agent-route-{payload.task_id}")

        if not payload.auto_execute:
            # ERR-H08: the field used to be declared-but-never-read; plan-only
            # mode is now real — nothing is executed when auto_execute=false.
            plan = await run_in_threadpool(agent.plan, payload.prompt)
            # বাংলা মন্তব্য (#2165): plan-only-তে প্রতিটি ধাপ শুধু অনুরোধ — কিছুই চলেনি,
            # তাই রসিদ `queued` (stage `requested`); কখনো `completed` নয়।
            planned_receipts = [
                make_receipt(
                    str(step),
                    "queued",
                    executor="core",
                    stage="requested",
                    detail="plan-only mode (auto_execute=false): step was not executed",
                )
                for step in (plan.get("steps") or [])
            ]
            return AgentTaskResponse(
                status="planned",
                result=_render_plan(plan),
                receipts=planned_receipts,
                capability_status=aggregate_status(planned_receipts),
            )

        # ERR-H08: AutonomousAgent.execute is fully synchronous (plan + step
        # runner). Calling it inline blocked the event loop for the entire
        # run — now offloaded to the threadpool.
        exec_res = await run_in_threadpool(agent.execute, payload.prompt)
        return _execution_response(payload.task_id, exec_res)

    except Exception as exc:
        # Route expected/unexpected errors to the ErrorBus and return safe HTTP response
        error_event_bus.emit(
            ErrorEvent(
                module="AgentExecutionRoute",
                error_type="TASK_EXECUTION_FAILED",
                message=str(exc)[:500],
                severity="ERROR",
                context={
                    "task_id": payload.task_id,
                    "correlation_id": correlation_id,
                    "user": user.get("sub", "unknown"),
                },
                structured_context=ErrorContext(
                    module="api.routes.agent",
                    request_id=correlation_id,
                    task_id=payload.task_id,
                    env="production",
                ),
            )
        )
        raise HTTPException(
            status_code=500,
            detail="Autonomous task failed. The system has logged the error for self-healing.",
        ) from exc
