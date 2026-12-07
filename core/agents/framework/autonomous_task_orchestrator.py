import asyncio
import uuid
from collections import deque
from typing import Any

from admin.god import AdminGodLayer
from brain.autonomous_agent import AutonomousAgent
from brain.model_router import ModelRouter
from brain.reasoning_orchestrator import ReasoningOrchestrator
from core.config import settings
from core.intent import IntentClassifier
from core.monitoring.logging_config import logger
from core.runs.stategraph import END, StateGraph, StateGraphError
from tools.security_tools.vpn_switcher import VPNRotator

# বাংলা: StateGraph backbone-এ generate ধাপের বাজেট — প্রথম চেষ্টা + সর্বোচ্চ
# একটি bounded recover-retry (cyclic edge)। বেশি দিলে cost runaway হয়।
_MAX_GENERATE_ATTEMPTS = 2


class _InMemoryGraphCheckpointer:
    """Bounded in-memory checkpoint store for the orchestrator's execution graph.

    বাংলা: প্রতি node-transition-এ state snapshot রাখে — ভবিষ্যতে `resume()` দিয়ে
    বাধাপ্রাপ্ত রান পুনঃচালুর পথ খোলা। মেমরি-সীমা মানতে শুধু সর্বশেষ `max_runs`
    রানের checkpoint থাকে (পুরোনোগুলো evict) — 512MB compliance।
    """

    def __init__(self, max_runs: int = 100) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self._order: deque[str] = deque()
        self._max_runs = max_runs

    def save_graph_state(
        self, run_id: str, node: str, state: dict[str, Any], step_index: int = 0
    ) -> None:
        self._store[run_id] = {
            "node": node,
            "state": dict(state),
            "step_index": step_index,
        }
        self._order.append(run_id)
        while len(self._order) > self._max_runs:
            old = self._order.popleft()
            self._store.pop(old, None)

    def load_graph_state(self, run_id: str) -> dict[str, Any] | None:
        record = self._store.get(run_id)
        return dict(record["state"]) if record else None


class AutonomousTaskOrchestrator:
    """Autonomous Task Orchestrator with VPN rotation, intent routing and episodic memory.

    Execution backbone (owner decision: KEEP & WIRE — dup-merge audit item 1):
    ``execute_task`` runs on the native StateGraph engine
    (:mod:`core.runs.stategraph`) — prepare → generate → validate, with one
    bounded cyclic recover-retry and a per-run in-memory checkpoint. The
    return contract of ``execute_task`` is unchanged (only additive keys
    ``engine`` / ``attempts`` appear).

    Legacy single-shot path remains as the in-loop safety valve: when
    ``execute_task`` is called from inside a running event loop (the async
    engine cannot be awaited synchronously there), it falls back to the
    previous direct behaviour.
    """

    def __init__(
        self,
        admin: AdminGodLayer | None = None,
        model_router: ModelRouter | None = None,
        intent_clf: IntentClassifier | None = None,
        admin_god: AdminGodLayer | None = None,
    ):
        self.admin = admin or admin_god
        self.model_router = model_router or ModelRouter()
        self.intent_clf = intent_clf or IntentClassifier()
        self.reasoning_orchestrator = ReasoningOrchestrator()
        self.autonomous_agent = AutonomousAgent()
        self.vpn_rotator = VPNRotator()
        self._graph_checkpointer = _InMemoryGraphCheckpointer()
        self._execution_graph: Any | None = None

    def _maybe_rotate_vpn(self, task_type: str) -> None:
        try:
            if not getattr(settings, "vpn_endpoints", None):
                return
            sensitive = ["completion", "voice", "realtime", "browser"]
            if task_type in sensitive:
                rotation = self.vpn_rotator.rotate()
                endpoint = rotation.get("endpoint")
                if endpoint:
                    logger.info(f"VPN rotated for {task_type} -> {endpoint}")
        except Exception as exc:
            logger.warning(f"VPN rotation skipped: {exc}")

    def run_autonomous(self, task_description: str, context: str | None = None) -> dict[str, Any]:
        self._maybe_rotate_vpn("general")
        run = self.autonomous_agent.run(task_description=task_description, context=context)
        try:
            self.reasoning_orchestrator.episodic_memory.store_episode(
                event_type="autonomous_run",
                context=task_description,
                outcome="success" if run.get("run", {}).get("success") else "failed",
                importance=1.0 if run.get("run", {}).get("success") else 0.2,
            )
        except Exception as exc:
            logger.exception(f"Failed to store episodic memory: {exc}")
        return run

    def route_reasoning(self, task_description: str, context: str | None = None) -> dict[str, Any]:
        self._maybe_rotate_vpn("general")
        return self.reasoning_orchestrator.route(task_description=task_description, context=context)

    # ── StateGraph execution backbone ────────────────────────────────────────

    def _build_execution_graph(self) -> Any:
        """Compile (and cache) the prepare → generate → validate ⇄ recover graph.

        বাংলা: এটিই SupremeOrchestrator-এর "Native StateGraph" backbone —
        validate-এর conditional edge-ই cyclic retry চালায়; checkpointer
        প্রতি রানের snapshot রাখে।
        """
        if self._execution_graph is not None:
            return self._execution_graph

        graph = StateGraph()
        graph.add_node("prepare", self._graph_prepare)
        graph.add_node("generate", self._graph_generate)
        graph.add_node("validate", self._graph_validate)
        graph.add_node("recover", self._graph_recover)
        graph.set_entry_point("prepare")
        graph.add_edge("prepare", "generate")
        graph.add_edge("generate", "validate")
        graph.add_conditional_edges(
            "validate",
            lambda state: state.get("verdict", "finish"),
            {"finish": END, "recover": "recover"},
        )
        graph.add_edge("recover", "generate")

        self._execution_graph = graph.compile(checkpointer=self._graph_checkpointer)
        return self._execution_graph

    def _graph_prepare(self, state: dict[str, Any]) -> dict[str, Any]:
        """Intent classification (same override rule as the legacy path)."""
        task = state.get("task", "")
        requested = state.get("task_type", "general")
        intent = self.intent_clf.classify(task)
        effective_type = requested
        if intent.task_type != "general" and requested == "general":
            effective_type = intent.task_type.value
        return {"effective_type": effective_type}

    def _graph_generate(self, state: dict[str, Any]) -> dict[str, Any]:
        raw = self.model_router.route_and_generate(
            prompt=state.get("task", ""),
            task_type=state.get("effective_type", "general"),
            max_cost=0.01,
        )
        return {"raw": raw}

    def _graph_validate(self, state: dict[str, Any]) -> dict[str, Any]:
        raw = state.get("raw") or {}
        if raw.get("success"):
            return {"verdict": "finish"}
        if state.get("attempts", 0) + 1 >= _MAX_GENERATE_ATTEMPTS:
            # বাংলা: retry বাজেট শেষ — fail অবস্থাতেই finish (result mapping এ যাবে)
            return {"verdict": "finish"}
        return {"verdict": "recover"}

    def _graph_recover(self, state: dict[str, Any]) -> dict[str, Any]:
        raw = state.get("raw") or {}
        logger.warning(
            "[Orchestrator-StateGraph] generate failed (attempt %s): %s — one bounded retry",
            state.get("attempts", 0) + 1,
            raw.get("error", "unknown"),
        )
        return {"attempts": state.get("attempts", 0) + 1}

    async def _execute_task_via_graph(self, task: str, task_type: str) -> dict[str, Any]:
        compiled = self._build_execution_graph()
        initial = {"task": task, "task_type": task_type, "attempts": 0}
        config = {"run_id": str(uuid.uuid4()), "max_iterations": 8}
        try:
            final = await compiled.invoke(initial, config=config)
        except StateGraphError as exc:
            logger.warning(
                "[Orchestrator-StateGraph] engine error (%s) — single-shot fallback", exc
            )
            return self._execute_task_single_shot(task, task_type)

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

    def _execute_task_single_shot(self, task: str, task_type: str = "general") -> dict[str, Any]:
        """Pre-graph behaviour — in-loop safety valve and engine-error fallback."""
        intent = self.intent_clf.classify(task)
        effective_type = task_type
        if intent.task_type != "general" and task_type == "general":
            effective_type = intent.task_type.value

        raw = self.model_router.route_and_generate(
            prompt=task,
            task_type=effective_type,
            max_cost=0.01,
        )

        if not raw.get("success"):
            return {
                "success": False,
                "result": raw.get("error", "Unknown upstream error"),
                "cost": raw.get("cost", 0.0),
                "provider": raw.get("provider"),
            }

        return {
            "success": True,
            "completed": True,
            "current_step": "completed",
            "result": raw.get("text", ""),
            "cost": raw.get("cost", 0.0),
            "provider": raw.get("provider"),
        }

    def execute_task(self, task: str, task_type: str = "general") -> dict[str, Any]:
        self._maybe_rotate_vpn(task_type)
        try:
            if self.admin:
                self.admin.enforce("execute")
        except PermissionError as exc:
            return {"success": False, "result": f"Blocked: {exc}", "cost": 0.0}

        # বাংলা: sync caller যদি চলমান event-loop-এর ভেতরে থাকে (async engine
        # সেখানে await করা যায় না) — legacy single-shot path-ই নিরাপদ।
        in_loop = False
        try:
            asyncio.get_running_loop()
            in_loop = True
        except RuntimeError:
            pass
        if in_loop:
            return self._execute_task_single_shot(task, task_type)
        return asyncio.run(self._execute_task_via_graph(task, task_type))


# Backward compatibility alias
SupremeOrchestrator = AutonomousTaskOrchestrator
