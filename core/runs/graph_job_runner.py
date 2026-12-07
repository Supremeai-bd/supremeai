"""Graph-backed long-task runner (issue #1796 ধাপ ২ — async execution + resume + SSE).

Free-tier single-service model (worker_service.py-র docstring-এর সাথে সামঞ্জস্য):
দীর্ঘ টাস্ক HTTP request থেকে সরিয়ে in-process asyncio background task হিসেবে
চলে; প্রতিটি node-transition checkpoint (#1796 ধাপ ১-এর durable backend হলে
restart-সহনশীল) হয়; client পায় —

- ``POST``-style start → সাথে সাথেই ``{run_id, status: running}`` (edge timeout এড়াতে);
- ``status(run_id)`` → registry + durable checkpoint merge (restart-এর পরেও
  ``resumable`` দেখায় — honest, কোনো নীরব মিথ্যা নয়);
- ``resume(run_id)`` → engine-এর ``CompiledGraph.resume()`` durable checkpoint
  থেকে pending node-এ চালু করে (stategraph.py-তে crash-resume প্যাচ সহ);
- ``stream_events(run_id)`` → SSE (``event: status|result|done``) async generator —
  route স্তরের জন্য; নিজে কোনো HTTP জানে না।

বাংলা নোট: result mapping ``map_graph_final_state`` — orchestrator-এর
``_execute_task_via_graph``-এর হুবহু contract (engine/additive keys সহ), শুধু
এখানে runner-domain হিসেবে আলাদা ফাংশনে।
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

from core.monitoring.logging_config import logger
from core.runs.stategraph import StateGraphError

#: বাংলা: একসাথে ট্র্যাক করা active job-সীমা (মেমরি-বাজেট; 512MB compliance)।
_ACTIVE_MAX = 500
#: বাংলা: শেষ Nটা শেষ হওয়া job-এর রেজিস্ট্রি ধরে রাখা (result পুনঃপাঠের জন্য)।
_FINISHED_MAX = 500
#: বাংলা: SSE-তে status-poll interval ও সর্বোচ্চ stream-সময় (anti-hang)।
_STREAM_POLL_SECONDS = 1.0
_STREAM_MAX_SECONDS = 900.0

_TERMINAL_STATUSES = ("completed", "failed")


def map_graph_final_state(final: dict[str, Any]) -> dict[str, Any]:
    """Graph final state → ``execute_task`` contract mapping।

    বাংলা: orchestrator-এর ম্যাপিংয়ের হুবহু প্রতিরূপ — additive ``engine``/
    ``attempts`` key সহ; ভবিষ্যতে orchestrator এটিকে reuse করতে পারে।
    """
    raw = final.get("raw") or {}
    attempts = int(final.get("attempts", 0)) + 1
    if raw.get("success"):
        return {
            "success": True,
            "completed": True,
            "current_step": "completed",
            "result": raw.get("text", ""),
            "cost": raw.get("cost", 0.0),
            "provider": raw.get("provider"),
            "engine": "stategraph",
            "attempts": attempts,
        }
    return {
        "success": False,
        "result": raw.get("error", "Unknown upstream error"),
        "cost": raw.get("cost", 0.0),
        "provider": raw.get("provider"),
        "engine": "stategraph",
        "attempts": attempts,
    }


class GraphJobRunner:
    """StateGraph-backed background job registry (per-process singleton-friendly)।

    বাংলা: ``orchestrator_factory`` inject করা যায় (tests); production-এ lazy
    SupremeOrchestrator — import-time ভারী dependency টানে না।
    """

    def __init__(self, orchestrator_factory: Callable[[], Any] | None = None) -> None:
        self._orchestrator_factory = orchestrator_factory
        self._orchestrator: Any | None = None
        self._jobs: dict[str, dict[str, Any]] = {}
        self._finished: deque[str] = deque()

    # ── orchestration internals ──────────────────────────────────────────────

    def _get_orchestrator(self) -> Any:
        if self._orchestrator is None:
            if self._orchestrator_factory is not None:
                self._orchestrator = self._orchestrator_factory()
            else:
                from brain.langgraph_agent import SupremeOrchestrator

                self._orchestrator = SupremeOrchestrator()
        return self._orchestrator

    def _checkpointer(self) -> Any | None:
        try:
            return getattr(self._get_orchestrator(), "_graph_checkpointer", None)
        except Exception as exc:
            logger.warning("[GraphJobRunner] orchestrator unavailable (%s) — durable peek skipped", exc)
            return None

    def _register(self, job: dict[str, Any]) -> None:
        self._jobs[job["run_id"]] = job
        if len(self._jobs) > _ACTIVE_MAX:
            # বাংলা: সবচেয়ে পুরোনো finished job evict (running job কখনো নয়)।
            for rid in list(self._finished):
                if self._jobs.get(rid, {}).get("status") in _TERMINAL_STATUSES:
                    self._jobs.pop(rid, None)
                    self._finished.remove(rid)
                if len(self._jobs) <= _ACTIVE_MAX:
                    break

    def _on_done(self, run_id: str, future: asyncio.Future) -> None:
        job = self._jobs.get(run_id)
        if job is None:
            return
        if future.cancelled():
            job["status"] = "resumable"
            job["error"] = "cancelled before completion — durable checkpoint থেকে resume করা যায়"
        elif future.exception() is not None:
            job["status"] = "failed"
            job["error"] = str(future.exception())
        else:
            job["status"] = "completed"
            job["result"] = map_graph_final_state(future.result())
        self._finished.append(run_id)
        while len(self._finished) > _FINISHED_MAX:
            old = self._finished.popleft()
            self._jobs.pop(old, None)

    # ── public API ────────────────────────────────────────────────────────────

    async def start(self, task: str, task_type: str = "general") -> dict[str, Any]:
        """দীর্ঘ টাস্ক background-এ শুরু — সাথে সাথেই run_id ফেরত (edge-timeout-safe)।"""
        orch = self._get_orchestrator()
        compiled = orch._build_execution_graph()
        run_id = str(uuid.uuid4())
        job: dict[str, Any] = {
            "run_id": run_id,
            "status": "running",
            "task": task,
            "task_type": task_type,
            "started_at": datetime.now(UTC).isoformat(),
            "future": None,
            "result": None,
            "error": None,
            "last_node": "prepare",
        }
        future = asyncio.ensure_future(
            compiled.invoke(
                {"task": task, "task_type": task_type, "attempts": 0},
                config={"run_id": run_id, "max_iterations": 8},
            )
        )
        job["future"] = future
        future.add_done_callback(lambda f: self._on_done(run_id, f))
        self._register(job)
        return {"run_id": run_id, "status": "running"}

    async def status(self, run_id: str) -> dict[str, Any]:
        """Registry snapshot; restart-এর পরে durable checkpoint থেকে honest রায়।"""
        job = self._jobs.get(run_id)
        if job is not None:
            out = {k: v for k, v in job.items() if k != "future"}
            if job["status"] == "running":
                cp = self._checkpointer()
                saved = cp.load_graph_state(run_id) if cp is not None else None
                if saved:
                    out["last_node"] = saved.get("__resume_point__") or out.get("last_node")
            return out
        # বাংলা: প্রসেস restart হয়ে গেলে registry খালি — durable checkpoint-ই সত্য।
        cp = self._checkpointer()
        saved = cp.load_graph_state(run_id) if cp is not None else None
        if not saved:
            return {"run_id": run_id, "status": "unknown"}
        return {
            "run_id": run_id,
            "status": "resumable",
            "last_node": saved.get("__resume_point__", "prepare"),
        }

    async def resume(self, run_id: str) -> dict[str, Any]:
        """Durable checkpoint থেকে pending node-এ চালু; না পেলে ``LookupError``।"""
        orch = self._get_orchestrator()
        job = self._jobs.get(run_id)
        if job is not None and job["status"] == "completed":
            return {"run_id": run_id, "status": "completed", "result": job["result"]}
        cp = self._checkpointer()
        saved = cp.load_graph_state(run_id) if cp is not None else None
        if not saved:
            raise LookupError(f"No durable checkpoint for run '{run_id}'")

        compiled = orch._build_execution_graph()
        new_job: dict[str, Any] = {
            "run_id": run_id,
            "status": "running",
            "task": saved.get("task", ""),
            "task_type": saved.get("task_type", "general"),
            "started_at": datetime.now(UTC).isoformat(),
            "future": None,
            "result": None,
            "error": None,
            "last_node": saved.get("__resume_point__", "prepare"),
            "resumed": True,
        }
        future = asyncio.ensure_future(compiled.resume(run_id))
        new_job["future"] = future
        future.add_done_callback(lambda f: self._on_done(run_id, f))
        self._register(new_job)
        return {"run_id": run_id, "status": "running", "resumed": True}

    async def stream_events(
        self,
        run_id: str,
        poll_seconds: float = _STREAM_POLL_SECONDS,
        max_seconds: float = _STREAM_MAX_SECONDS,
    ) -> AsyncIterator[str]:
        """SSE async generator — ``event: status|result|done`` (route-নিরপেক্ষ)।"""
        last_key: tuple | None = None
        deadline = time.monotonic() + max_seconds
        while True:
            snap = await self.status(run_id)
            key = (snap.get("status"), snap.get("last_node"))
            if key != last_key:
                yield f"event: status\ndata: {json.dumps(snap, ensure_ascii=False, default=str)}\n\n"
                last_key = key
            if snap.get("status") in _TERMINAL_STATUSES:
                yield (
                    "event: result\ndata: "
                    + json.dumps(
                        {"run_id": run_id, "result": snap.get("result"), "error": snap.get("error")},
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n\n"
                )
                yield "event: done\ndata: {}\n\n"
                return
            if time.monotonic() > deadline:
                yield 'event: done\ndata: {"timeout": true}\n\n'
                return
            await asyncio.sleep(poll_seconds)

    async def wait_for_result(self, run_id: str, timeout: float = 120.0) -> dict[str, Any]:
        """Test/CLI-বান্ধব synchronous-ish helper — job শেষ না হওয়া পর্যন্ত অপেক্ষা।"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snap = await self.status(run_id)
            if snap.get("status") in _TERMINAL_STATUSES:
                return snap
            await asyncio.sleep(0.05)
        return {"run_id": run_id, "status": "timeout"}


#: Production singleton — routes import এটিকে। (factory inject করতে চাইলে
#: নিজস্ব ``GraphJobRunner`` বানান; test-এ monkeypatch-friendly attribute।)
graph_job_runner = GraphJobRunner()
