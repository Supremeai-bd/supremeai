"""Phase 3g: routing/capability flat module-দের domain relocation contract।"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

RELOCATIONS = {
    "core.capability_activation": "core.routing.capability_activation",
    "core.capability_discovery": "core.routing.capability_discovery",
    "core.capability_gateway": "core.routing.capability_gateway",
    "core.decision_engine": "core.routing.decision_engine",
}

PUBLIC_SYMBOLS = {
    "core.routing.capability_activation": ("CapabilityActivationStore", "capability_activation_store"),
    "core.routing.capability_discovery": ("discover_capability", "discover_capabilities"),
    "core.routing.capability_gateway": ("register_core_capabilities", "execute_capability", "HEALTH_CAPABILITY"),
    "core.routing.decision_engine": ("AgentRole", "TaskClassification", "DecisionEngine"),
}


@pytest.mark.parametrize("legacy,canonical", list(RELOCATIONS.items()))
def test_legacy_path_is_the_same_module_object(legacy, canonical):
    legacy_mod = importlib.import_module(legacy)
    canonical_mod = importlib.import_module(canonical)
    assert legacy_mod is canonical_mod
    assert Path(canonical_mod.__file__).resolve().is_relative_to(ROOT / "apps/core/routing")


@pytest.mark.parametrize("module_name", list(PUBLIC_SYMBOLS))
def test_public_symbols_survive_relocation(module_name):
    mod = importlib.import_module(module_name)
    for symbol in PUBLIC_SYMBOLS[module_name]:
        assert hasattr(mod, symbol), f"{module_name}.{symbol} lost"


def test_discovery_uses_canonical_gateway_and_store():
    discovery = importlib.import_module("core.routing.capability_discovery")
    gateway = importlib.import_module("core.routing.capability_gateway")
    activation = importlib.import_module("core.routing.capability_activation")
    assert discovery.register_core_capabilities is gateway.register_core_capabilities
    assert discovery.capability_activation_store is activation.capability_activation_store
