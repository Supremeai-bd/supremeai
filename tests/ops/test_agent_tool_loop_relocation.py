"""Phase 3e: agent chat loop ও tool policy relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.agent_chat_loop": "core.agents.runtime.agent_chat_loop",
    "core.agent_tool_policy": "core.agents.runtime.agent_tool_policy",
}

PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_chat_loop": (
        "AgentChatLoop",
        "DEFAULT_MAX_STEPS",
        "HARD_MAX_STEPS",
    ),
    "core.agents.runtime.agent_tool_policy": ("tenant_tool_view",),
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


def test_chat_loop_uses_canonical_policy_module():
    loop = importlib.import_module("core.agents.runtime.agent_chat_loop")
    policy = importlib.import_module("core.agents.runtime.agent_tool_policy")
    assert loop.tenant_tool_view is policy.tenant_tool_view
