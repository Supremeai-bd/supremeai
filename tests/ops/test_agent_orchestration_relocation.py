"""Phase 3c: agent supervisor ও mailbox domain relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.agent_supervisor": "core.agents.runtime.agent_supervisor",
}

PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_supervisor": ("AgentSupervisor", "agent_supervisor"),
}


@pytest.mark.parametrize("legacy,canonical", list(RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")


@pytest.mark.parametrize("module_name", list(PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation(module_name):
    mod = importlib.import_module(module_name)
    for symbol in PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"


def test_supervisor_singleton_is_shared_across_paths():
    legacy = importlib.import_module("core.agent_supervisor")
    canonical = importlib.import_module("core.agents.runtime.agent_supervisor")
    assert legacy.agent_supervisor is canonical.agent_supervisor
