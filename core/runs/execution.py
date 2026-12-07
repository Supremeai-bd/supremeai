"""Durable background execution for canonical runs (issue #1796 ধাপ ২).

Long tasks (5–30 min) cannot run inside the synchronous chat HTTP request:
edge proxies kill the connection at 30–60s. This module is the async
boundary's execution half:

- :class:`RunExecutor` runs a graph runner **in a background asyncio task**
  against a canonical ``Run`` row: it walks the legal lifecycle
  (``requested -> policy_checked -> planned -> running``), executes, then
  lands in ``succeeded``/``failed`` — every step persisted as a
  ``RunEvent`` so progress is observable via poll or the resumable SSE
  stream (``GET /api/v1/runs/{id}/stream``).
- The graph runner is checkpointed under the **canonical run UUID**
  (``SUPREMEAI_GRAPH_CHECKPOINT_BACKEND=supabase`` → durable across
  restarts). :meth:`RunExecutor.execute` with ``resume=True`` first tries
  ``runner.resume()`` — a restarted worker picks up where the checkpoint
  left off instead of starting over.
- Failure is honest: a runner-reported failure lands ``FAILED`` +
  ``deterministic`` classification; an unexpected exception lands
  ``FAILED`` + ``transient`` (cause unknown — retryable, error surface
  preserved for operator reclassification). Nothing fabricates success.

The default runner (:class:`OrchestratorGraphRunner`) bridges to the
AutonomousTaskOrchestrator's StateGraph backbone (prepare → generate →
validate ⇄ recover) — the same engine ``execute_task`` uses synchronously,
now driven asynchronously under a canonical run.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager as AsyncContextManager
from typing import Any, Protocol

from core.monitoring.logging_config import logger
from core.runs.service import RunService
from core.runs.state_machine import (
    PLANNED,
    POLICY_CHECKED,
    PRE_EXECUTION_STATES,
    REQUESTED,
    RUNNING,
    TERMINAL_STATES,
    IllegalTransition,
)

#: Session factory: ``factory()`` → async context manager yielding a session.
SessionFactory = Callable[[], AsyncContextManager[Any]]


class GraphRunner(Protocol):
    """Execution engine contract the executor drives."""

    async def invoke(self, run_id: str, initial_state: dict[str, Any]) -> dict[str, Any]:
        """Run fresh; return ``{\"success\": bool, ...}``."""
        ...

    async def resume(self, run_id: str) -> dict[str, Any] | None:
        """Resume from checkpoint; ``None`` when no checkpoint exists."""
        ...


class OrchestratorGraphRunner:
    """StateGraph runner over AutonomousTaskOrchestrator's compiled graph.

    বাংলা: graph-এর ``run_id`` canonical Run UUID-ই ব্যবহার করা হয় —
    ফলে Supabase checkpointer-এর snapshot key = run_id, restart-এর পর
    ``resume()`` ঠিক জায়গা থেকে চালিয়ে যেতে পারে।
    """

    def __init__(self, orchestrator: Any | None = None) -> None:
        if orchestrator is None:
            from core.agents.framework.autonomous_task_orchestrator import (
                AutonomousTaskOrchestrator,
            )

            orchestrator = AutonomousTaskOrchestrator()
        self._orchestrator = orchestrator

    def _compiled(self) -> Any:
        return self._orchestrator._build_execution_graph()

    @staticmethod
    def _map_final(final: dict[str, Any]) -> dict[str, Any]:
        raw = final.get("raw") or {}
        if raw.get("success"):
            return {
                "success": True,
                "result": raw.get("text", ""),
                "cost": raw.get("cost", 0.0),
                "provider": raw.get("provider"),
                "engine": "stategraph",
                "attempts": int(final.get("attempts", 0)) + 1,
                "interrupted": bool(final.get("__interrupted__")),
            }
        return {
            "success": False,
            "result": raw.get("error", "Unknown upstream error"),
            "error": raw.get("error", "Unknown upstream error"),
            "cost": raw.get("cost", 0.0),
            "provider": raw.get("provider"),
            "engine": "stategraph",
            "attempts": int(final.get("attempts", 0)) + 1,
            "interrupted": bool(final.get("__interrupted__")),
        }

    async def invoke(self, run_id: str, initial_state: dict[str, Any]) -> dict[str, Any]:
        compiled = self._compiled()
        final = await compiled.invoke(initial_state, config={"run_id": run_id})
        return self._map_final(final)

    async def resume(self, run_id: str) -> dict[str, Any] | None:
        from core.runs.stategraph import StateGraphError

        compiled = self._compiled()
        try:
            final = await compiled.resume(run_id)
        except StateGraphError:
            return None  # checkpoint নেই — caller fresh invoke করবে
        return self._map_final(final)


def _default_session_factory() -> AsyncContextManager[Any]:
    from core.database.session import get_db_session_context

    return get_db_session_context()


class RunExecutor:
    """Background executor: canonical Run row ⇄ graph runner.

    বাংলা: প্রতিটি execute নিজের DB session খোলে (background task
    request-session ভাগ করে না), lifecycle transition + commit ধাপে
    ধাপে করে — process মাঝপথে মরলেও run row সৎ অবস্থায় থাকে এবং
    ``resume=True`` দিয়ে আবার চালানো যায়।
    """

    def __init__(
        self,
        session_factory: SessionFactory | None = None,
        service: RunService | None = None,
    ) -> None:
        self._session_factory = session_factory or _default_session_factory
        self._service = service or RunService()
        self._tasks: dict[str, asyncio.Task[dict[str, Any]]] = {}

    async def _advance_to_running(self, session: Any, run: Any) -> None:
        """Walk the legal pre-execution chain up to RUNNING (idempotent)."""
        chain = {REQUESTED: POLICY_CHECKED, POLICY_CHECKED: PLANNED, PLANNED: RUNNING}
        while run.status in chain:
            await self._service.transition(
                session,
                run.id,
                chain[run.status],
                actor="run-executor",
                detail={"via": "background_execution"},
            )
            await session.commit()

    async def execute(
        self,
        run_id: uuid.UUID | str,
        runner: GraphRunner,
        *,
        task: str = "",
        task_type: str = "general",
        resume: bool = False,
    ) -> dict[str, Any]:
        """Execute one run in the background; never raises."""
        rid = uuid.UUID(str(run_id))
        try:
            async with self._session_factory() as session:
                run = await self._service.get_run(session, rid)
                if run.status in TERMINAL_STATES:
                    logger.info(
                        "[RunExecutor] run %s already terminal (%s) — not re-executing",
                        rid,
                        run.status,
                    )
                    return {"success": False, "error": "run_terminal", "status": run.status}

                await self._advance_to_running(session, run)
                if run.status != RUNNING:
                    return {
                        "success": False,
                        "error": f"run_not_executable:{run.status}",
                        "status": run.status,
                    }

                result: dict[str, Any] | None = None
                if resume:
                    result = await runner.resume(str(rid))
                    if result is not None:
                        logger.info(
                            "[RunExecutor] run %s resumed from checkpoint", rid
                        )
                if result is None:
                    result = await runner.invoke(
                        str(rid), {"task": task, "task_type": task_type, "attempts": 0}
                    )

                if result.get("success", True):
                    await self._service.transition(
                        session,
                        rid,
                        "succeeded",
                        actor="run-executor",
                        detail={"via": "background_execution"},
                    )
                else:
                    error_text = str(result.get("error") or result.get("result") or "failed")
                    await self._service.classify_failure(
                        session,
                        rid,
                        "deterministic",
                        error=error_text,
                        actor="run-executor",
                    )
                    await self._service.transition(
                        session,
                        rid,
                        "failed",
                        actor="run-executor",
                        detail={"via": "background_execution"},
                    )
                await session.commit()
                return result
        except IllegalTransition as exc:
            logger.warning("[RunExecutor] run %s illegal transition: %s", rid, exc)
            return {"success": False, "error": f"illegal_transition:{exc}"}
        except Exception as exc:  # noqa: BLE001 - background task must land honestly
            logger.exception("[RunExecutor] run %s execution crashed: %s", rid, exc)
            await self._land_failed(rid, exc)
            return {"success": False, "error": str(exc)}

    async def _land_failed(self, rid: uuid.UUID, exc: Exception) -> None:
        """Best-effort FAILED landing after a crash (own session)."""
        try:
            async with self._session_factory() as session:
                run = await self._service.get_run(session, rid)
                if run.status in TERMINAL_STATES:
                    return
                await self._advance_to_running(session, run)
                if run.status == RUNNING:
                    await self._service.classify_failure(
                        session,
                        rid,
                        "transient",
                        error=str(exc),
                        actor="run-executor",
                    )
                    await self._service.transition(
                        session,
                        rid,
                        "failed",
                        actor="run-executor",
                        detail={"via": "background_execution_crash"},
                    )
                    await session.commit()
        except Exception as land_exc:  # noqa: BLE001 - DB-ও নেই; লগই সার
            logger.error(
                "[RunExecutor] could not land FAILED for run %s: %s", rid, land_exc
            )

    def schedule(
        self,
        run_id: uuid.UUID | str,
        runner: GraphRunner,
        *,
        task: str = "",
        task_type: str = "general",
        resume: bool = False,
    ) -> asyncio.Task[dict[str, Any]]:
        """Launch :meth:`execute` as a tracked background task."""
        rid = str(run_id)
        existing = self._tasks.get(rid)
        if existing is not None and not existing.done():
            return existing
        future = asyncio.ensure_future(
            self.execute(rid, runner, task=task, task_type=task_type, resume=resume)
        )
        self._tasks[rid] = future
        future.add_done_callback(lambda _t, r=rid: self._tasks.pop(r, None))
        return future

    async def wait(self, run_id: uuid.UUID | str) -> dict[str, Any] | None:
        """Await a scheduled execution (tests / graceful shutdown)."""
        task = self._tasks.get(str(run_id))
        if task is None:
            return None
        return await task


#: Pre-execution states from which scheduling is legal (API guard uses this).
SCHEDULABLE_STATES: frozenset[str] = PRE_EXECUTION_STATES

#: Process-wide executor (API layer schedules onto this).
run_executor = RunExecutor()
