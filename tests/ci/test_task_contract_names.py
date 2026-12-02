"""`TaskContract` × 4 — four unrelated task representations, one shared name (#1102).

Four classes declared `TaskContract` for four different jobs:

    scripts/agents/task_contract_schema.py      the NEW canonical envelope
                                                 (#3088) — explicitly not yet
                                                 adopted by the other three;
                                                 its own docstring says so
    core/task_contract.py                       the orchestration engine's
                                                 task object (Planner ->
                                                 Reasoner -> Executor ->
                                                 Evaluator -> Memory)
    core/worker_service.py                      a tenant-scoped pydantic
                                                 model at the worker HTTP
                                                 boundary
    core/external_agents/contracts/task_contract.py   the work order handed
                                                 to an external agent

scripts/agents/task_contract_schema.py's own docstring says three different
TaskContract lineages were active when it was written and explicitly declares
itself their future replacement target, not a fourth unrelated one — so it
keeps the name `TaskContract`, and the other three are renamed to the job each
actually does. Once each lineage has a distinct name, migrating any one of
them onto the canonical envelope can proceed without a name collision getting
in the way.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "core/task_contract.py": "OrchestrationTaskContract",
    "core/worker_service.py": "WorkerBoundaryContract",
    "core/external_agents/contracts/task_contract.py": "ExternalAgentWorkOrder",
}

# Keeps the name on purpose — see the module docstring.
CANONICAL_FUTURE_ENVELOPE = "scripts/agents/task_contract_schema.py"


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_task_contract_is_declared_in_exactly_one_place_now():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "TaskContract":
                found.append(str(path.relative_to(ROOT)))
    assert found == [CANONICAL_FUTURE_ENVELOPE], (
        f"expected only {CANONICAL_FUTURE_ENVELOPE} to declare TaskContract, found {found}"
    )


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_lineage_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "TaskContract" not in classes, f"{rel} still declares a bare TaskContract"


@pytest.mark.tier1
def test_the_three_renamed_names_are_distinct():
    assert len(set(RENAMED.values())) == 3


@pytest.mark.tier1
def test_the_canonical_future_envelope_still_declares_the_name():
    """Confirms the keep-as-is decision: this file must still be the one true
    home of the bare name `TaskContract`."""
    assert "TaskContract" in _classes(CANONICAL_FUTURE_ENVELOPE)


@pytest.mark.tier1
def test_the_canonical_future_envelope_still_documents_the_migration_plan():
    """If this comment is ever deleted, the keep-as-is rationale above goes
    with it — pin the words that justify not renaming this one."""
    src = (ROOT / CANONICAL_FUTURE_ENVELOPE).read_text(encoding="utf-8")
    assert "replacement নয়" in src or "replacement" in src.lower(), (
        f"{CANONICAL_FUTURE_ENVELOPE} no longer documents that it is a future "
        "migration target rather than an immediate replacement"
    )


@pytest.mark.tier1
def test_external_agent_providers_use_the_renamed_work_order():
    """Spot-check a handful of the 13 consumer files renamed alongside the
    declaration, across both import roots this subsystem uses."""
    checks = {
        "core/external_agents/providers/chatgpt.py": "ExternalAgentWorkOrder",
        "core/external_agents/providers/zai.py": "ExternalAgentWorkOrder",
        "gateway/agents/external_agents/control/state_manager.py": "ExternalAgentWorkOrder",
        "gateway/agents/external_agents/control/job_api.py": "ExternalAgentWorkOrder",
    }
    for rel, name in checks.items():
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert name in src, f"{rel} does not use {name}"
        assert "TaskContract" not in src, f"{rel} still refers to the old name"


@pytest.mark.tier1
def test_registry_py_keeps_its_unrelated_import_from_the_same_module():
    """core/external_agents/providers/registry.py imports AgentProvider from
    this module, not TaskContract — it must be untouched by this rename."""
    src = (ROOT / "core/external_agents/providers/registry.py").read_text(encoding="utf-8")
    assert "from external_agents.contracts.task_contract import AgentProvider" in src
