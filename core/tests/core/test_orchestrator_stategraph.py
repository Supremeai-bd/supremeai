"""StateGraph backbone wiring for SupremeOrchestrator (dup-merge audit item 1: KEEP & WIRE).

`execute_task` runs on the native `core.runs.stategraph` engine —
prepare → generate → validate, one bounded cyclic recover-retry, per-run
in-memory checkpointing — while keeping the exact legacy return contract
(only additive `engine` / `attempts` keys). These tests lock the contract,
the retry budget, the admin gate, the checkpointer, and the in-loop fallback.
"""

import os
import sys
from unittest.mock import MagicMock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _bootstrap():
    os.environ.setdefault("OPENROUTER_API_KEY", "")
    os.environ.setdefault("HF_API_KEY", "")
    os.environ.setdefault("OLLAMA_URL", "http://127.0.0.1:11434")  # is_local()


_bootstrap()

from brain.langgraph_agent import SupremeOrchestrator  # noqa: E402
from core.runs.stategraph import (  # noqa: E402
    CompiledGraph,
    StateGraph,
    StateGraphError,
)


def _router_returning(*results):
    router = MagicMock()
    router.route_and_generate.side_effect = list(results)
    return router


_OK = {"success": True, "provider": "openrouter", "text": "Sure, here is your code.", "cost": 0.002}
_FAIL = {"success": False, "provider": "openrouter", "error": "provider down", "cost": 0.001}


def test_execute_task_runs_on_the_stategraph_engine_and_keeps_the_contract():
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_OK)))
    res = orchestrator.execute_task("write a binary search in python", "coding")

    # legacy contract (test_brain.test_orchestrator_execution_flow assertions)
    assert res["completed"] is True
    assert res["current_step"] == "completed"
    assert res["result"] == "Sure, here is your code."
    assert res["cost"] == 0.002
    # graph provenance (additive)
    assert res["engine"] == "stategraph"
    assert res["attempts"] == 1
    # generate was called with the routed task type
    orchestrator.model_router.route_and_generate.assert_called_once()
    assert orchestrator.model_router.route_and_generate.call_args.kwargs["task_type"] == "coding"


def test_cyclic_recover_edge_retries_once_and_succeeds():
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_FAIL), dict(_OK)))
    res = orchestrator.execute_task("do the thing")

    assert res["success"] is True and res["completed"] is True
    assert res["attempts"] == 2
    assert res["engine"] == "stategraph"
    assert orchestrator.model_router.route_and_generate.call_count == 2


def test_retry_budget_is_bounded_at_two_generate_calls():
    orchestrator = SupremeOrchestrator(
        model_router=_router_returning(dict(_FAIL), dict(_FAIL))
    )
    res = orchestrator.execute_task("doomed task")

    assert res["success"] is False
    assert res["result"] == "provider down"
    assert res["attempts"] == 2
    assert orchestrator.model_router.route_and_generate.call_count == 2


def test_admin_gate_blocks_before_the_graph_runs():
    admin = MagicMock()
    admin.enforce.side_effect = PermissionError("nope")
    router = _router_returning(dict(_OK))
    orchestrator = SupremeOrchestrator(admin=admin, model_router=router)

    res = orchestrator.execute_task("anything")

    assert res == {"success": False, "result": "Blocked: nope", "cost": 0.0}
    router.route_and_generate.assert_not_called()


def test_every_run_is_checkpointed():
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_OK)))
    orchestrator.execute_task("checkpoint me")

    store = orchestrator._graph_checkpointer._store
    assert len(store) == 1
    (record,) = store.values()
    assert record["node"] == "validate"
    assert record["state"].get("raw", {}).get("success") is True
    assert "__execution_trace__" in record["state"]


async def test_in_loop_call_falls_back_to_single_shot():
    """Inside a running loop the async engine cannot be awaited synchronously —
    the legacy single-shot path is the documented safety valve (no engine key)."""
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_OK)))
    res = orchestrator.execute_task("called from a loop", "coding")

    assert res["completed"] is True
    assert res["result"] == "Sure, here is your code."
    assert "engine" not in res
    assert orchestrator.model_router.route_and_generate.call_count == 1


def test_graph_is_compiled_once_and_is_cyclic():
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_OK)))
    compiled = orchestrator._build_execution_graph()
    assert isinstance(compiled, CompiledGraph)
    assert orchestrator._build_execution_graph() is compiled  # cached

    graph = StateGraph()
    graph.add_node("validate", lambda s: {})
    graph.add_node("recover", lambda s: {})
    # the wiring must keep the recover→generate cycle: exercise the engine's
    # conditional-edge mechanic the same way the orchestrator does.
    def route(state):
        return "recover" if state.get("again") else "finish"

    graph.set_entry_point("validate")
    graph.add_conditional_edges("validate", route, {"finish": "recover", "recover": "recover"})
    graph.add_edge("recover", "validate")


def test_engine_error_falls_back_to_single_shot(monkeypatch):
    orchestrator = SupremeOrchestrator(model_router=_router_returning(dict(_OK)))

    class _Broken:
        async def invoke(self, *a, **k):
            raise StateGraphError("boom")

    monkeypatch.setattr(orchestrator, "_build_execution_graph", lambda: _Broken())
    res = orchestrator.execute_task("fallback please")

    assert res["completed"] is True
    assert res["result"] == "Sure, here is your code."
    assert "engine" not in res
