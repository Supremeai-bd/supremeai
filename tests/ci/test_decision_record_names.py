"""Decision-record naming — four clusters, eighteen renames (Issue #1102).

Four names were each declared by several modules as a DIFFERENT record:

  RoutingDecision x5   cost estimate / tier / adaptive / governance audit / arbiter
  ExecutionResult x5   canonical + orchestrator / swarm / sandbox / circle
  CheckResult    x4    git verifier / rehearsal / pre-merge / drill
  TaskRecord     x5    router queue / agent contract / engine / ORM / gateway copy

None of these were the same shape, and several were not even the same KIND of
thing: a governance AUDIT record with a decision_id and a policy reference is
not a cost estimate with an affordability verdict, even though both are "a
routing decision".

They are renamed rather than merged. A union of every field across five record
shapes would be a 25-field struct in which each caller uses six, which is a
worse outcome than five honest names.

Two keep the name they earn: `ExecutionResult` in core/contracts/canonical.py
(it was already the canonical one) and `TaskRecord` in core/models/task_record.py
(it IS the database row — it carries __tablename__).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

#: name -> (canonical owner, renamed sites)
CLUSTERS = {
    "RoutingDecision": (None, {
        "core/optimization/economic_optimizer.py": "CostRoutingDecision",
        "core/intelligence/models.py": "TierRoutingDecision",
        "core/intelligence/adaptive_model_router.py": "AdaptiveRoutingDecision",
        "core/governance/routing_tiers.py": "GovernanceRoutingDecision",
        "gateway/service/route_arbiter.py": "ArbiterRouteDecision",
    }),
    "ExecutionResult": ("core/contracts/canonical.py", {
        "core/multi_platform_orchestrator.py": "MultiPlatformExecutionResult",
        "core/orchestration/swarm_orchestrator.py": "SwarmExecutionResult",
        "core/sandbox/base.py": "SandboxExecutionResult",
        "core/circles/contracts.py": "CircleExecutionResult",
    }),
    "CheckResult": (None, {
        "core/external_agents/verification/git_verifier.py": "GitCheckResult",
        "scripts/deploy/rollback_rehearsal_preflight.py": "RehearsalCheckResult",
        "scripts/ops/pre_merge_guard.py": "PreMergeCheckResult",
        "scripts/backup/drill_preflight.py": "DrillCheckResult",
        "scripts/testing/test_runners.py": "RunnerCheckResult",
    }),
    "TaskRecord": ("core/models/task_record.py", {
        "core/task_router.py": "QueueTaskRecord",
        "core/external_agents/control/state_manager.py": "AgentTaskRecord",
        "core/adaptive_engine/task_engine.py": "EngineTaskRecord",
        "gateway/agents/external_agents/control/state_manager.py": "GatewayAgentTaskRecord",
    }),
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


def _all_declarations(name: str) -> list[str]:
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in SKIP_PARTS):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                found.append(str(path.relative_to(ROOT)))
    return found


@pytest.mark.tier1
@pytest.mark.parametrize("name,spec", sorted(CLUSTERS.items()))
def test_each_cluster_has_at_most_one_declaration(name, spec):
    canonical, renamed = spec
    found = _all_declarations(name)
    expected = [canonical] if canonical else []
    assert found == expected, f"{name} declared at {found}, expected {expected}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,new_name", sorted(
    (rel, new) for _, (_, sites) in CLUSTERS.items() for rel, new in sites.items()
))
def test_each_renamed_site_declares_its_new_name(rel, new_name):
    assert new_name in _classes(rel), f"{new_name} missing from {rel}"


@pytest.mark.tier1
def test_every_new_name_is_unique_across_all_clusters():
    """A rename that produced a name already in use would move the problem."""
    names = [new for _, (_, sites) in CLUSTERS.items() for new in sites.values()]
    assert len(names) == len(set(names)) == 18


@pytest.mark.tier1
def test_the_orm_model_kept_the_name_because_it_is_the_row():
    src = (ROOT / "core/models/task_record.py").read_text(encoding="utf-8")
    assert "class TaskRecord(Base):" in src
    assert "__tablename__" in src


@pytest.mark.tier1
def test_the_canonical_execution_result_kept_its_name():
    src = (ROOT / "core/contracts/canonical.py").read_text(encoding="utf-8")
    assert "class ExecutionResult" in src


@pytest.mark.tier1
def test_renames_did_not_flatten_any_record():
    """Each renamed record must still carry the fields that made it distinct."""
    markers = {
        "core/optimization/economic_optimizer.py": "estimated_cost_usd",
        "core/intelligence/models.py": "override_applied",
        "core/intelligence/adaptive_model_router.py": "fallback_chain",
        "core/governance/routing_tiers.py": "policy_reference",
        "gateway/service/route_arbiter.py": "candidate_slots",
        "core/sandbox/base.py": "resource_exceeded",
        "core/circles/contracts.py": "capability",
        "core/external_agents/verification/git_verifier.py": "exit_code",
        "scripts/ops/pre_merge_guard.py": "duration_s",
    }
    for rel, field in markers.items():
        assert field in (ROOT / rel).read_text(encoding="utf-8"), f"{rel} lost {field}"


@pytest.mark.tier1
def test_the_two_preflight_checkers_kept_their_identical_shape():
    """rollback_rehearsal_preflight and drill_preflight had byte-identical field
    sets — they are genuinely the same record, kept under two names only because
    each script owned its own copy."""
    a = (ROOT / "scripts/deploy/rollback_rehearsal_preflight.py").read_text(encoding="utf-8")
    b = (ROOT / "scripts/backup/drill_preflight.py").read_text(encoding="utf-8")
    for field in ("check_id", "severity", "ok", "detail"):
        assert field in a and field in b, field
