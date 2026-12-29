"""Contract checks for #2297 R3 Batch 2 relocation into ``core.routing``."""
# বাংলা মন্তব্য (#2297 R3-2a/2b): routing মডিউলগুলোর canonical অবস্থান,
# thin sys.modules alias identity, এবং public API অক্ষুণ্ণ থাকার যাচাই।
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROUTING_DIR = REPO_ROOT / "apps" / "core" / "routing"

BATCH_2_EXPORTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("intent_router", ("IntentRouter", "PromptAction", "ACTION_PATTERNS")),
    ("intent_router_v2", ("IntentRouterV2", "PromptAction", "ACTION_PATTERNS", "intent_router_v2")),
    ("ai_routing", ("DEFAULT_ROUTING", "RoutingDecision", "route", "list_tasks")),
    ("dag_planner", ("DAGPlanner", "TaskNode", "CycleDetectedError")),
    ("task_router", ("TaskRouter", "TaskRecord", "ClaimedTask", "get_task_router", "reset_task_router_for_tests")),
    ("multi_platform_orchestrator", ("MultiPlatformOrchestrator", "ActionType", "OrchestrationPlan", "default_orchestrator")),
    ("kaggle_orchestrator", ("KaggleOrchestrator", "KaggleAccount", "KaggleJob", "KaggleTaskType")),
)


@pytest.mark.parametrize("stem,exports", BATCH_2_EXPORTS)
def test_batch_2_alias_resolves_to_canonical_routing_module(stem, exports):
    # বাংলা মন্তব্য: legacy import যেন হুবহু একই module object দেয় (monkeypatch সুরক্ষা)।
    shim = importlib.import_module(f"core.{stem}")
    target = importlib.import_module(f"core.routing.{stem}")
    assert shim is target
    assert Path(target.__file__).resolve() == (ROUTING_DIR / f"{stem}.py").resolve()
    missing = [name for name in exports if not hasattr(target, name)]
    assert not missing, f"core.routing.{stem} missing exports: {missing}"


def test_intent_routers_remain_distinct_and_share_scoring():
    from core.routing.intent_router import IntentRouter
    from core.routing.intent_router_v2 import IntentRouterV2, _is_research_query

    assert IntentRouter is not IntentRouterV2
    assert IntentRouter().route("hello friend").action_type == "chat"
    assert _is_research_query("current situation of dhaka city?")
    assert _is_research_query("dhakaer current situation")
    assert _is_research_query("বাংলাদেশের বর্তমান পরিস্থিতি।")
    assert not _is_research_query("er current situation")
    assert not _is_research_query("0" * 10_000 + "!")


def test_dag_planner_smoke():
    from core.dag_planner import DAGPlanner as LegacyDAG
    from core.routing.dag_planner import DAGPlanner, TaskNode

    assert LegacyDAG is DAGPlanner
    planner = DAGPlanner()
    planner.add_task(TaskNode(task_id="a", title="first", target_repo="core"))
    planner.add_task(TaskNode(task_id="b", title="second", target_repo="core", dependencies={"a"}))
    assert planner.topological_sort() == ["a", "b"]


def test_multi_platform_linear_parser():
    from core.routing.multi_platform_orchestrator import MultiPlatformOrchestrator

    orch = MultiPlatformOrchestrator()
    plan = orch.parse_ai_output("```python filepath=pkg/mod.py\nx = 1\n```\nrun: `pytest -q`\n")
    assert [a.file_path for a in plan.file_actions] == ["pkg/mod.py"]
    assert plan.verification_commands == ["pytest -q"]
    assert orch.parse_ai_output("a." * 20_000).file_actions == []


def test_kaggle_kernel_template_compiles():
    from core.routing._kaggle_kernel_template import KERNEL_TEMPLATE

    compile(KERNEL_TEMPLATE, "<kaggle_kernel_template>", "exec")
