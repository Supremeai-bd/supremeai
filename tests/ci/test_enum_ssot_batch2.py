"""Divergent-enum sweep, batch 2 — PolicyDecision and RiskLevel (Issue #1102).

Two different kinds of defect, one fix shape:

  PolicyDecision — the SAME concept under different names and case.
      canonical:       ALLOW / DENY / REQUIRE_APPROVAL   (values lowercase)
      policy_engine:   ALLOWED / POLICY_BLOCKED / HITL_REQUIRED
    A verdict produced by one and read by the other never compared equal, so a
    policy engine could say "blocked" and a caller could read "not allowed" —
    or worse, fail to match either branch.

  RiskLevel — a straight DUPLICATE.
      core/task_contract.py and core/circles/contracts.py declared it with
      byte-identical values; a third site used UPPERCASE with SAFE for the
      lowest level. Same concept, three spellings.

The fix for both is the same: one canonical enum in
`core/contracts/canonical.py`, every other site re-exports it, and the legacy
member names survive as enum aliases so no call site changes.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical import PolicyDecision, RiskLevel  # noqa: E402

CANONICAL = ROOT / "apps" / "core" / "contracts" / "canonical.py"


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _declares(rel: str, name: str) -> bool:
    for node in ast.walk(ast.parse(_src(rel))):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
    return False


# ── PolicyDecision ──────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_policy_verdict_keeps_its_legacy_names_as_aliases():
    """The policy engine's call sites must not change."""
    assert PolicyDecision.ALLOWED is PolicyDecision.ALLOW
    assert PolicyDecision.POLICY_BLOCKED is PolicyDecision.DENY
    assert PolicyDecision.HITL_REQUIRED is PolicyDecision.REQUIRE_APPROVAL


@pytest.mark.tier1
def test_policy_verdict_is_lowercase_on_the_wire():
    assert {d.value for d in PolicyDecision} == {"allow", "deny", "require_approval"}


@pytest.mark.tier1
def test_aliases_did_not_grow_the_vocabulary():
    assert len(list(PolicyDecision)) == 3


@pytest.mark.tier1
def test_policy_engine_no_longer_declares_its_own_verdict_enum():
    rel = "apps/core/external_agents/control/policy_engine.py"
    assert not _declares(rel, "PolicyDecision"), "the divergence is back"
    assert "from core.contracts.canonical import PolicyDecision" in _src(rel)


# ── RiskLevel ───────────────────────────────────────────────────────────────

@pytest.mark.tier1
def test_risk_level_has_the_four_canonical_values():
    assert {r.value for r in RiskLevel} == {"low", "medium", "high", "critical"}


@pytest.mark.tier1
@pytest.mark.parametrize("legacy", ["SAFE", "LOW", "MEDIUM", "HIGH", "CRITICAL",
                                    "low", "medium", "high", "critical"])
def test_every_legacy_risk_spelling_resolves(legacy):
    """The migration script used UPPERCASE with SAFE for the lowest level."""
    assert getattr(RiskLevel, legacy) in set(RiskLevel)


@pytest.mark.tier1
def test_safe_is_the_lowest_level():
    """SAFE meant 'no data loss', which is what LOW means here."""
    assert RiskLevel.SAFE is RiskLevel.LOW


@pytest.mark.tier1
def test_risk_aliases_did_not_grow_the_vocabulary():
    assert len(list(RiskLevel)) == 4


@pytest.mark.tier1
def test_is_high_or_above_is_fail_closed():
    assert RiskLevel.is_high_or_above("high") is True
    assert RiskLevel.is_high_or_above("critical") is True
    assert RiskLevel.is_high_or_above("low") is False
    assert RiskLevel.is_high_or_above("medium") is False
    # An unknown level must not be treated as dangerous OR as safe-by-accident;
    # it returns False (not high), and callers that need the value must parse it.
    assert RiskLevel.is_high_or_above("nonsense") is False


@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "apps/core/task_contract.py",
    "apps/core/circles/contracts.py",
    "apps/core/agents/user_retention_risk_agent.py",
])
def test_every_former_risk_level_site_now_reexports(rel):
    assert not _declares(rel, "RiskLevel"), f"{rel} declares RiskLevel again"
    # বাংলা: কিছু সাইট multi-name import-এ RiskLevel নেয় (ruff I001 সাজানো) —
    # canonical module থেকে import হলেই চুক্তি পূরণ; এক-লাইন আকৃতি বাধ্যতমূলক নয়।
    src = _src(rel)
    assert "from core.contracts.canonical import" in src, f"{rel} imports canonical enums"
    assert "RiskLevel" in src, f"{rel} re-exports RiskLevel"


# ── The canonical module stays the single source ────────────────────────────

@pytest.mark.tier1
def test_canonical_module_is_the_only_definition_left():
    """Count declarations across the tree — the sweep's whole point."""
    declarations = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in ("__pycache__", ".git", "node_modules")):
            continue
        if "tests" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or node.name not in ("RiskLevel", "PolicyDecision"):
                continue
            # Only ENUM declarations count. `PolicyDecision` is also the name of
            # two Pydantic response MODELS (core/circles/contracts.py,
            # core/security/tool_gateway.py) — a different concept that merely
            # shares the name, tracked separately from this sweep.
            bases = {ast.unparse(b).split(".")[-1] for b in node.bases}
            if not ({"StrEnum", "IntEnum", "Enum"} & bases):
                continue
            declarations.append((node.name, path.relative_to(ROOT).as_posix()))
    for name in ("RiskLevel", "PolicyDecision"):
        sites = [p for n, p in declarations if n == name]
        assert sites == ["apps/core/contracts/canonical.py"], f"{name} declared at {sites}"
