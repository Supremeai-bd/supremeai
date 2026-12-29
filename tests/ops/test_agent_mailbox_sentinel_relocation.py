"""Phase 3d: agent mailbox ও sentinel domain relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.agent_mailbox": "core.agents.runtime.agent_mailbox",
    "core.sentinel_agent": "core.agents.runtime.sentinel_agent",
}

PUBLIC_SYMBOLS = {
    "core.agents.runtime.agent_mailbox": ("AgentMailbox", "get_agent_mailbox", "MailboxMessage"),
    "core.agents.runtime.sentinel_agent": ("SentinelAgent", "sentinel"),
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


def test_sentinel_instance_identity_is_preserved():
    legacy = importlib.import_module("core.sentinel_agent")
    canonical = importlib.import_module("core.agents.runtime.sentinel_agent")
    assert legacy.sentinel is canonical.sentinel
