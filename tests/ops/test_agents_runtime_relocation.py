"""Phase 3b: agent runtime flat module-দের domain relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.agent_factory": "core.agents.runtime.agent_factory",
    "core.agent_heartbeat": "core.agents.runtime.agent_heartbeat",
    "core.agent_registry": "core.agents.runtime.agent_registry",
    "core.agent_review_workflow": "core.agents.runtime.agent_review_workflow",
}

PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_factory": ("DynamicAgentFactory",),
    "core.agents.runtime.agent_heartbeat": (
        "redis_configured_for_heartbeat",
        "run_agent_heartbeat_loop",
    ),
    "core.agents.runtime.agent_registry": ("AgentRecord", "AgentRegistry", "get_agent_registry"),
    "core.agents.runtime.agent_review_workflow": (
        "AgentReviewWorkflow",
        "run_agent_review_workflow",
    ),
}


@pytest.mark.parametrize("legacy,canonical", list(RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object(legacy, canonical):
    if legacy == "core.agent_factory":
        pytest.importorskip("sqlalchemy")
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")


@pytest.mark.parametrize("module_name", list(PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation(module_name):
    if module_name.endswith("agent_factory"):
        pytest.importorskip("sqlalchemy")
    mod = importlib.import_module(module_name)
    for symbol in PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"


def test_registry_default_path_points_at_canonical_yaml():
    mod = importlib.import_module("core.agents.runtime.agent_registry")
    assert Path(mod.DEFAULT_REGISTRY_PATH).resolve() == (ROOT / "apps/core/config/agent_roles.yaml").resolve()
    assert Path(mod.DEFAULT_REGISTRY_PATH).is_file()


def test_review_workflow_is_orchestration_implementation():
    runtime = importlib.import_module("core.agents.runtime.agent_review_workflow")
    canonical = importlib.import_module("core.orchestration.trio_pipeline")
    assert runtime.AgentReviewWorkflow is canonical.AgentReviewWorkflow
