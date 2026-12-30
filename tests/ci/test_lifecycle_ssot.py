"""বাংলা মন্তব্য: #1102-এর নাম, enum ও lifecycle contract regression tests."""

import ast
import sys
from pathlib import Path

import pytest

_REPO = str(Path(__file__).resolve().parents[2])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
ROOT = Path(_REPO)

from core.contracts.canonical import (
    DeploymentStatus,
    TaskState,
    TaskStatus,
)


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _declares(rel: str, name: str) -> bool:
    for node in ast.walk(ast.parse(_src(rel))):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
    return False


def _only_declaration(name: str) -> list[str]:
    found = []
    for path in ROOT.rglob("*.py"):
        # বাংলা: `make venv`-এর রিপো-রুটের `.venv/` (vendored deps-এ ওই enum থাকলেও
        # সেটা ঘোষণা নয়) এবং site-packages কখনোই রিপো-ঘোষণা গণনায় আসবে না।
        if any(p in path.parts for p in ("__pycache__", ".git", "node_modules", "tests",
                                         ".venv", "venv", "site-packages")):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                # বাংলা মন্তব্য: Windows-এ str() backslash দেয়; as_posix() দিয়ে OS-নিরপেক্ষ রাখি।
                found.append(path.relative_to(ROOT).as_posix())
    return found


# ── One declaration each ────────────────────────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("name", ["TaskStatus", "TaskState", "DeploymentStatus"])
def test_each_lifecycle_enum_has_exactly_one_declaration(name):
    assert _only_declaration(name) == ["apps/core/contracts/canonical.py"]


# ── TaskStatus: union of the two execution vocabularies ─────────────────────

@pytest.mark.tier1
def test_task_status_covers_both_execution_vocabularies():
    contract = {"pending", "planning", "executing", "verifying",
                "completed", "failed", "rolled_back"}
    patch = {"pending", "queued", "running", "completed",
             "failed", "cancelled", "timeout"}
    present = {t.value for t in TaskStatus}
    assert contract <= present, contract - present
    assert patch <= present, patch - present


@pytest.mark.tier1
def test_is_terminal_is_fail_closed():
    for done in ("completed", "failed", "cancelled", "timeout", "rolled_back"):
        assert TaskStatus.is_terminal(done) is True, done
    for live in ("pending", "queued", "planning", "running", "executing", "verifying"):
        assert TaskStatus.is_terminal(live) is False, live
    # An unrecognised status must NOT be treated as finished, or a poller stops
    # waiting on a task that is still running.
    assert TaskStatus.is_terminal("nonsense") is False


# ── TaskState: the two rich machines are renamed, not flattened ─────────────

@pytest.mark.tier1
def test_task_state_keeps_the_lowercase_contract_and_dashboard_vocabularies():
    contract = {"queued", "running", "succeeded", "failed", "cancelled"}
    dashboard = {"ready", "waiting", "assigned", "executing",
                 "verifying", "done", "failed", "blocked"}
    present = {t.value for t in TaskState}
    assert contract <= present, contract - present
    assert dashboard <= present, dashboard - present


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", [
    ("apps/core/adaptive_engine/task_engine.py", "TaskEngineState"),
    ("apps/core/external_agents/contracts/task_contract.py", "AgentTaskState"),
])
def test_the_rich_machines_are_renamed_not_flattened(rel, name):
    """A 14-state engine must not be squeezed into a 5-state vocabulary."""
    assert _declares(rel, name), f"{name} missing from {rel}"
    assert not _declares(rel, "TaskState"), f"{rel} still declares TaskState"


@pytest.mark.tier1
def test_the_engine_machine_kept_all_fourteen_states():
    src = _src("apps/core/adaptive_engine/task_engine.py")
    for state in ("RECEIVED", "UNDERSTANDING", "CAPABILITY_CHECK", "RESOURCE_CHECK",
                  "PREPARING", "REPAIRING", "DELIVERING", "ESCALATED"):
        assert state in src, state


@pytest.mark.tier1
def test_the_agent_contract_machine_kept_its_uppercase_values():
    src = _src("apps/core/external_agents/contracts/task_contract.py")
    assert "WAITING_FOR_CHANNEL" in src and "CHECKPOINT" in src


# ── DeploymentStatus: the uppercase site had no .value reads ────────────────

@pytest.mark.tier1
def test_deployment_status_covers_all_three_vocabularies():
    tracker = {"pending", "in_progress", "succeeded", "failed",
               "rolled_back", "superseded"}
    prod = {"pending", "building", "deploying", "health_checking",
            "active", "failed", "rolling_back", "rolled_back"}
    bluegreen = {"pending", "deploying", "testing", "switching",
                 "rolled_back", "success", "failed"}
    present = {d.value for d in DeploymentStatus}
    assert tracker <= present, tracker - present
    assert prod <= present, prod - present
    assert bluegreen <= present, bluegreen - present


@pytest.mark.tier1
def test_is_settled_is_fail_closed():
    for settled in ("active", "succeeded", "success", "failed",
                    "rolled_back", "superseded"):
        assert DeploymentStatus.is_settled(settled) is True, settled
    for moving in ("pending", "building", "in_progress", "deploying",
                   "health_checking", "testing", "switching", "rolling_back"):
        assert DeploymentStatus.is_settled(moving) is False, moving
    # Unknown is NOT settled — a watcher keeps waiting rather than assuming done.
    assert DeploymentStatus.is_settled("nonsense") is False


# ── The migrated sites re-export ────────────────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", [
    ("apps/core/task_contract.py", "TaskStatus"),
    ("apps/core/task_contract.py", "TaskState"),
    # P2 split: the queue phase (and its canonical import) moved to zero_cost_queue.py;
    # the old module re-exports it (identity pinned in test_zero_cost_split_facade.py).
    ("apps/core/zero_cost_architecture/zero_cost_queue.py", "TaskStatus"),
    ("apps/core/adaptive_engine/deployment_tracker.py", "DeploymentStatus"),
    # Finding 10: production_deploy.py মুছে ফেলা হয়েছে (#2708) — র্যাচেট-রো বাদ;
    # পুনরুত্থান-গার্ড tests/ci/test_dead_production_deploy_removed.py-তে।
])
def test_migrated_sites_reexport(rel, name):
    assert not _declares(rel, name), f"{rel} declares {name} again"
    assert f"from core.contracts.canonical import {name}" in _src(rel)


@pytest.mark.tier1
def test_the_approval_workflow_kept_its_own_uppercase_contract():
    """`pending_tasks` is an APPROVAL workflow, not execution status, and its
    UPPERCASE values are part of its contract."""
    rel = "apps/core/models/pending_tasks.py"
    assert _declares(rel, "ApprovalTaskStatus")
    assert not _declares(rel, "TaskStatus")
    src = _src(rel)
    assert 'PENDING = "PENDING"' in src and 'APPROVED = "APPROVED"' in src


@pytest.mark.tier1
def test_the_swarm_machine_kept_its_auto_values():
    rel = "apps/core/tier8/swarm_coordination_agent.py"
    assert _declares(rel, "SwarmTaskStatus")
    assert not _declares(rel, "TaskStatus")
    assert "auto()" in _src(rel)


@pytest.mark.tier1
@pytest.mark.parametrize("module,old,new", [
    ("core.adaptive_engine.task_engine", "TaskState", "TaskEngineState"),
    ("core.adaptive_engine.approval_workflow", "ProposalState", "ApprovalProposalState"),
    ("core.evolution.change_proposal", "ProposalState", "ChangeProposalState"),
    ("core.external_agents.contracts.task_contract", "TaskState", "AgentTaskState"),
    ("core.models.pending_tasks", "TaskStatus", "ApprovalTaskStatus"),
    ("core.models.pending_tasks", "TaskType", "QueuedTaskType"),
    ("core.models.meta_ai", "MetricType", "MetricName"),
    ("core.models.execution_policy", "PolicyScope", "PolicyApplicability"),
    ("core.scaling.distributed_manager", "TaskPriority", "ClusterQueuePriority"),
    ("core.task_queue.task_queue_enhanced", "TaskPriority", "EnhancedQueuePriority"),
    ("core.zero_cost_architecture.zero_cost_patch_phase1_4", "TaskPriority", "PatchQueuePriority"),
    ("core.execution_policy", "ExecutionMode", "RoutingExecutionMode"),
    ("core.external_agents.providers.registry", "ExecutionMode", "ProviderExecutionMode"),
    ("core.llm.interfaces", "ExecutionMode", "InferenceExecutionMode"),
])
def test_existing_imports_are_identity_aliases_not_duplicate_classes(module, old, new):
    # বাংলা মন্তব্য: পুরোনো API ও নতুন স্পষ্ট নাম একই class; logic fork নয়।
    import importlib

    source = importlib.import_module(module)
    assert getattr(source, old) is getattr(source, new)
    assert getattr(source, new).__name__ == new


@pytest.mark.tier1
def test_analytics_legacy_bridge_uses_the_data_trend_detector():
    # বাংলা মন্তব্য: router-এর পুরোনো tool path-ও সঠিক detector identity পায়।
    from agents.data_trend_anomaly_agent import DataTrendAnomalyDetector

    from core.tools.analytics.insight_mage import AnomalyDetector

    assert AnomalyDetector is DataTrendAnomalyDetector


@pytest.mark.tier1
def test_contract_renames_do_not_silently_disable_existing_routers():
    # বাংলা মন্তব্য: create_app সফল হলেও rename-এ optional router হারানো regression।
    import json
    import os
    import subprocess

    code = (
        "import json; from core.app_builder import create_app; "
        "app = create_app(); print('RENAME_ROUTER_FAILURES=' + "
        "json.dumps(app.state.router_registration['failures']))"
    )
    env = {**os.environ, "CI": "true", "TESTING": "true", "RATE_LIMIT_ENABLED": "false"}
    # batch2: `core`/`api` packages now live under apps/ — keep standalone
    # `python -c` resolvable without inheriting the outer pytest PYTHONPATH.
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core")]
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        # বাংলা মন্তব্য: -n auto battery-এর লোডে create_app import 90s ছাড়াতে পারে (CI flake);
        # verdict-এর timeout নয়, আসল router-failure list-ই এখানে বিচার্য।
        capture_output=True, text=True, timeout=300, check=False,
    )
    # বাংলা মন্তব্য: configuration log echo নয়, শুধু structured failure verdict।
    assert result.returncode == 0
    marker = "RENAME_ROUTER_FAILURES="
    failures = json.loads(next(line.removeprefix(marker)
                              for line in result.stdout.splitlines() if line.startswith(marker)))
    affected = {
        "api.routes.analytics", "api.routes.agent_action", "api.routes.external_agents_admin",
        "api.routes.ecosystem", "api.routes.ecosystem_admin", "api.routes.approval_manager",
        "api.routes.agent_tasks",
    }
    assert not affected.intersection(failure["module"] for failure in failures)
