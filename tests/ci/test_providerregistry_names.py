"""`ProviderRegistry` × 4 — three unrelated registries, one legitimate fallback stub (#1102).

Three classes declared `ProviderRegistry` for three different jobs:

    core/external_agents/providers/registry.py    registers EXTERNAL-AGENT
                                                    capabilities (ChatGPT/
                                                    Gemini/ZAI), fail-closed
                                                    lookup by AgentProvider
    core/services/dynamic_ai/provider_registry.py  the dynamic AI routing
                                                    layer's runtime registry —
                                                    startup templates, 5-minute
                                                    refresh cycle
    core/llm/provider_registry.py                  capability -> provider
                                                     *selection*, built from a
                                                     caller-supplied model map
                                                     (deliberately avoids
                                                     hardcoding a model list)

A fourth declaration, inside `core/services/dynamic_ai/orchestrator.py`'s
`except ImportError:` branch, is a degraded fallback stub for the middle one —
it MUST keep the name `ProviderRegistry` so the `self.registry = ProviderRegistry()`
call three lines below it works unchanged regardless of which branch of the
try/except succeeded, exactly the same pattern as the `WebScraper` fallback
stub in `browser/browser_agent.py` (see `test_webscraper_injection_parity.py`).
It is renamed here too, in lockstep with the module it falls back for, because
the substitution only has to agree with its OWN success-path import, not with
the other two unrelated registries.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}

RENAMED = {
    "core/external_agents/providers/registry.py": "ExternalAgentProviderRegistry",
    "core/services/dynamic_ai/provider_registry.py": "DynamicAiProviderRegistry",
    "core/llm/provider_registry.py": "ModelCapabilityProviderRegistry",
}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
def test_provider_registry_is_declared_nowhere_as_a_top_level_class():
    """The only remaining `ProviderRegistry` in the repo must be the nested
    fallback stub inside orchestrator.py, which is required to share its
    success-path sibling's name."""
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in SKIP_PARTS for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "ProviderRegistry":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"ProviderRegistry declared again outside its fallback stub in {found}"


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(RENAMED.items()))
def test_each_registry_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "ProviderRegistry" not in classes, f"{rel} still declares a bare ProviderRegistry"


@pytest.mark.tier1
def test_the_three_renamed_names_are_distinct():
    assert len(set(RENAMED.values())) == 3


@pytest.mark.tier1
def test_the_fallback_stub_matches_its_own_success_path_name():
    """orchestrator.py's try/except must import and fall back to the SAME
    name — DynamicAiProviderRegistry — not the bare old one, and not either of
    the other two unrelated registries."""
    src = (ROOT / "core/services/dynamic_ai/orchestrator.py").read_text(encoding="utf-8")
    assert "from .provider_registry import ProviderConfig, DynamicAiProviderRegistry" in src
    assert "class DynamicAiProviderRegistry:" in src
    assert "self.registry = DynamicAiProviderRegistry()" in src
    assert "ProviderRegistry" not in src.replace("DynamicAiProviderRegistry", "")


@pytest.mark.tier1
def test_external_agent_registry_consumers_use_the_new_name():
    for rel in [
        "gateway/agents/external_agents/providers/__init__.py",
        "gateway/agents/external_agents/control/router.py",
        "core/external_agents/channels/browser_channel.py",
        "core/external_agents/control/policy_engine.py",
    ]:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "ExternalAgentProviderRegistry" in src, f"{rel} does not use the renamed class"
        assert "ProviderRegistry" not in src.replace("ExternalAgentProviderRegistry", ""), (
            f"{rel} still refers to the old bare name"
        )
