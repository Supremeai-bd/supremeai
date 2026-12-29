"""Phase 3f: governed tool spec relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

LEGACY = "core.agent_tool_specs"
CANONICAL = "core.agents.runtime.agent_tool_specs"
ROOT = Path(__file__).resolve().parents[2]


def test_legacy_path_is_the_same_module_object():
    legacy = importlib.import_module(LEGACY)
    canonical = importlib.import_module(CANONICAL)
    assert legacy is canonical
    assert Path(canonical.__file__).resolve().is_relative_to(ROOT / "apps/core/agents/runtime")


def test_public_contract_survives_relocation():
    mod = importlib.import_module(CANONICAL)
    for symbol in ("TOOL_SPECS", "SPECS_BY_NAME", "openai_tool_entry"):
        assert hasattr(mod, symbol), f"{symbol} lost"


def test_policy_and_route_share_canonical_specs():
    from core.agents.runtime import agent_tool_policy
    from core.api.routes import agent_tools

    canonical = importlib.import_module(CANONICAL)
    assert agent_tool_policy.TOOL_SPECS is canonical.TOOL_SPECS
    assert agent_tool_policy.openai_tool_entry is canonical.openai_tool_entry
    assert agent_tools.SPECS_BY_NAME is canonical.SPECS_BY_NAME
