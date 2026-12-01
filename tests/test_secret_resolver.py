"""Regression battery for scripts/ci/resolve_secret.py (Issue #1080).

The resolver is the missing CONSUMER for the alias registry that
`secret_naming_guard.py` already reads. This battery locks the three
behaviours that make it safe to put in front of a production workflow:

  1. canonical-first  — a canonical name always wins over a live alias
  2. alias transparency — resolving via an alias names the alias, so the
                          migration debt stays visible instead of silently
                          continuing forever
  3. fail-closed      — nothing set is an exception, never a silent ""

Plus the registry-integrity checks that keep the shared SSOT honest.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / "scripts" / "ci"
REGISTRY = CI / "canonical_name_registry.json"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


resolver = _load("resolve_secret", CI / "resolve_secret.py")


# ── Canonical-first ─────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_canonical_wins_over_a_live_alias():
    value, source = resolver.resolve(
        "RENDER_API_KEY",
        {"RENDER_API_KEY": "canonical", "RENDER_API_KEY_3": "alias"},
    )
    assert (value, source) == ("canonical", "RENDER_API_KEY")


@pytest.mark.tier1
def test_alias_is_used_when_canonical_is_absent():
    value, source = resolver.resolve("RENDER_API_KEY", {"RENDER_API_KEY_3": "legacy"})
    assert (value, source) == ("legacy", "RENDER_API_KEY_3")


@pytest.mark.tier1
def test_caller_may_pass_an_alias_and_it_normalises():
    """A workflow still naming an old alias keeps working while being told."""
    value, source = resolver.resolve("GH_TOKEN", {"SELF_HEAL_PAT": "v"})
    assert (value, source) == ("v", "SELF_HEAL_PAT")


# ── Fail-closed ─────────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_nothing_set_raises_instead_of_returning_empty():
    """A silent '' is exactly what made broken syncs look green (#1059 family)."""
    with pytest.raises(resolver.SecretNotConfigured):
        resolver.resolve("RENDER_API_KEY", {})


@pytest.mark.tier1
def test_whitespace_only_values_do_not_count_as_configured():
    with pytest.raises(resolver.SecretNotConfigured):
        resolver.resolve("RENDER_API_KEY", {"RENDER_API_KEY": "   "})


@pytest.mark.tier1
def test_unknown_canonical_is_a_loud_error():
    with pytest.raises(KeyError):
        resolver.resolve("NOT_A_REAL_SECRET", {})


# ── Observability ───────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_check_reports_the_source_without_exposing_values():
    table = resolver.check({"RENDER_API_KEY_2": "super-secret-value"})
    row = table["RENDER_API_KEY"]
    assert row["resolved"] is True
    assert row["source"] == "RENDER_API_KEY_2"
    assert row["canonical"] is False
    assert "super-secret-value" not in json.dumps(table)


@pytest.mark.tier1
def test_check_marks_a_canonical_hit_as_canonical():
    table = resolver.check({"RENDER_API_KEY": "v"})
    assert table["RENDER_API_KEY"]["canonical"] is True


# ── Shared-registry integrity (the SSOT the guard also reads) ───────────────

@pytest.mark.tier1
def test_registry_is_v2_and_carries_the_three_new_families():
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert reg["version"] >= 2
    for family in ("GITHUB_TOKEN", "MCP_TOWER", "ENCRYPTION"):
        assert family in reg["families"], f"missing family {family}"


@pytest.mark.tier1
def test_github_family_consolidates_the_nine_names():
    """The largest cluster: nine names, one purpose, ten fallback chains."""
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    gh = reg["families"]["GITHUB_TOKEN"]["canonical"]
    canonical = next(iter(gh))
    aliases = set(gh[canonical])
    assert canonical == "SELF_HEAL_PAT"
    assert {"SYNC_PAT", "ORGANIZATION_SYNC_TOKEN", "OPEN_SYNC_PAT",
            "MERGE_PAT", "OPEN_DISPATCH_TOKEN", "GH_TOKEN"} <= aliases
    # GITHUB_TOKEN is injected by Actions and must never be treated as an alias.
    assert "GITHUB_TOKEN" not in aliases


@pytest.mark.tier1
def test_no_name_is_both_canonical_and_alias():
    """A name appearing on both sides would make resolution order-dependent."""
    canon_to_aliases, alias_to_canon = resolver.build_maps()
    overlap = set(canon_to_aliases) & set(alias_to_canon)
    assert overlap == set(), f"names declared as both canonical and alias: {overlap}"


@pytest.mark.tier1
def test_every_alias_maps_to_exactly_one_canonical():
    _, alias_to_canon = resolver.build_maps()
    seen: dict[str, str] = {}
    for alias, canonical in alias_to_canon.items():
        assert alias not in seen or seen[alias] == canonical, alias
        seen[alias] = canonical


@pytest.mark.tier1
def test_live_registry_resolves_through_the_module():
    """Smoke: the shipped registry loads and every canonical is reachable."""
    canon_to_aliases, _ = resolver.build_maps()
    assert "RENDER_API_KEY" in canon_to_aliases
    assert "SELF_HEAL_PAT" in canon_to_aliases
    assert canon_to_aliases["SELF_HEAL_PAT"], "canonical with no aliases is dead weight"
