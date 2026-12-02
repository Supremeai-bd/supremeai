"""Lifecycle enum SSOT — TaskStatus, TaskState, DeploymentStatus (Issue #1102).

Three lifecycle vocabularies, eleven declarations, and in every case the same
two failure shapes:

  A DUPLICATE  — two modules agreeing on the concept but not on the members.
                 task_contract and zero_cost_patch both describe task execution
                 and did not share a single enum.

  A COLLISION  — two modules sharing a name for different machines.
                 `TaskState` meant a 5-state contract in one file and a
                 14-state engine in another; `TaskStatus` meant execution
                 progress in one and an APPROVAL workflow in another.

Duplicates are merged onto one union. Collisions are renamed, because
flattening a 14-state engine into a 5-state vocabulary would lose states.

Both halves are pinned below, plus the fail-closed predicates the callers were
each open-coding.
"""

import ast
import sys
from pathlib import Path
import pytest

_REPO = str(Path(__file__).resolve().parents[2])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
ROOT = Path(_REPO)

from core.contracts.canonical import (  # noqa: E402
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
        if any(p in path.parts for p in ("__pycache__", ".git", "node_modules", "tests")):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                found.append(str(path.relative_to(ROOT)))
    return found


# ── One declaration each ────────────────────────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("name", ["TaskStatus", "TaskState", "DeploymentStatus"])
def test_each_lifecycle_enum_has_exactly_one_declaration(name):
    assert _only_declaration(name) == ["core/contracts/canonical.py"]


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
    ("core/adaptive_engine/task_engine.py", "TaskEngineState"),
    ("core/external_agents/contracts/task_contract.py", "AgentTaskState"),
])
def test_the_rich_machines_are_renamed_not_flattened(rel, name):
    """A 14-state engine must not be squeezed into a 5-state vocabulary."""
    assert _declares(rel, name), f"{name} missing from {rel}"
    assert not _declares(rel, "TaskState"), f"{rel} still declares TaskState"


@pytest.mark.tier1
def test_the_engine_machine_kept_all_fourteen_states():
    src = _src("core/adaptive_engine/task_engine.py")
    for state in ("RECEIVED", "UNDERSTANDING", "CAPABILITY_CHECK", "RESOURCE_CHECK",
                  "PREPARING", "REPAIRING", "DELIVERING", "ESCALATED"):
        assert state in src, state


@pytest.mark.tier1
def test_the_agent_contract_machine_kept_its_uppercase_values():
    src = _src("core/external_agents/contracts/task_contract.py")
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
    ("core/task_contract.py", "TaskStatus"),
    ("core/task_contract.py", "TaskState"),
    ("core/zero_cost_architecture/zero_cost_patch_phase1_4.py", "TaskStatus"),
    ("scripts/ci/task_dashboard.py", "TaskState"),
    ("core/adaptive_engine/deployment_tracker.py", "DeploymentStatus"),
    ("core/deployment/production_deploy.py", "DeploymentStatus"),
    ("scripts/deploy/blue_green_deploy.py", "DeploymentStatus"),
])
def test_migrated_sites_reexport(rel, name):
    assert not _declares(rel, name), f"{rel} declares {name} again"
    assert f"from core.contracts.canonical import {name}" in _src(rel)


@pytest.mark.tier1
def test_the_approval_workflow_kept_its_own_uppercase_contract():
    """`pending_tasks` is an APPROVAL workflow, not execution status, and its
    UPPERCASE values are part of its contract."""
    rel = "core/models/pending_tasks.py"
    assert _declares(rel, "ApprovalTaskStatus")
    assert not _declares(rel, "TaskStatus")
    src = _src(rel)
    assert 'PENDING = "PENDING"' in src and 'APPROVED = "APPROVED"' in src


@pytest.mark.tier1
def test_the_swarm_machine_kept_its_auto_values():
    rel = "core/tier8/swarm_coordination_agent.py"
    assert _declares(rel, "SwarmTaskStatus")
    assert not _declares(rel, "TaskStatus")
    assert "auto()" in _src(rel)
