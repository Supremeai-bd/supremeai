"""Severity SSOT regression battery — divergent-enum sweep (Issue #1102).

NINE modules declared `Severity` with SEVEN value sets, spanning two different
scales plus two presentation variants:

    log-style     info / warning / error / critical          (config_validator,
                                                              pyerrorfix, devops)
    risk-style    critical / high / medium / low / info      (auto_healer,
                                                              security_auditor)
    no-issue      safe / good                                (free-tier monitor,
                                                              error checker)
    glyphs        red / yellow / green                       (pydantic checker)
    ci tuples     (glyph, code, colour)                      (ci_summary_v2)

Only the first three are the SAME concept. The last two are presentation models
that merely shared the name — they are renamed, not folded in, because their
values are rendered and (for the CI one) are tuples.

The tests below pin both halves: the union covers every legacy spelling, and the
presentation variants keep their rendering byte-for-byte.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical import Severity  # noqa: E402


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _declares(rel: str, name: str) -> bool:
    for node in ast.walk(ast.parse(_src(rel))):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
    return False


# ── The union covers every legacy spelling ──────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("member", [
    # log-style
    "INFO", "WARNING", "ERROR", "CRITICAL",
    # no-issue family
    "SAFE", "GOOD",
    # risk-style
    "LOW", "MEDIUM", "HIGH",
])
def test_every_legacy_severity_member_resolves(member):
    assert member in Severity.__members__, member


@pytest.mark.tier1
def test_every_legacy_value_is_representable():
    """No module's vocabulary may become unrepresentable."""
    legacy_values = {
        "error", "warning", "info",                      # config_validator
        "info", "warning", "critical", "safe",           # free-tier monitor
        "info", "warning", "error", "critical",          # pyerrorfix / devops
        "critical", "high", "medium", "low", "info",     # auto_healer
    }
    present = {s.value for s in Severity}
    assert legacy_values <= present, legacy_values - present


# ── The ordering answers a question nobody could answer before ──────────────

@pytest.mark.tier1
def test_critical_is_the_top_of_both_scales():
    assert Severity.order("critical") == max(Severity.order(s.value) for s in Severity)


@pytest.mark.tier1
def test_the_two_scales_are_interleaved_by_meaning():
    """`high` sat where `error` sat and `medium` where `warning` sat — otherwise
    a caller comparing across the two scales got a nonsense answer."""
    assert Severity.order("high") == Severity.order("error")
    assert Severity.order("medium") == Severity.order("warning")
    assert Severity.order("low") == Severity.order("info")


@pytest.mark.tier1
def test_at_least_is_fail_closed_on_an_unknown_value():
    assert Severity.at_least("critical", "error") is True
    assert Severity.at_least("info", "error") is False
    # An unrecognised severity must never clear a floor.
    assert Severity.at_least("nonsense", "info") is False
    assert Severity.at_least("critical", "nonsense") is False


@pytest.mark.tier1
def test_order_of_an_unknown_value_is_not_a_real_rank():
    assert Severity.order("nonsense") == -1


# ── The migrated sites re-export ────────────────────────────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "core/config_validator.py",
    "core/pyerrorfix/core/issue.py",
    "scripts/devops/config/models.py",
    "core/scripts/superai_free_tier_monitor.py",
    "core/services/auto_healer.py",
    "scripts/advanced_analysis/error_handling_consistency_checker.py",
])
def test_migrated_sites_reexport_the_canonical_severity(rel):
    assert not _declares(rel, "Severity"), f"{rel} declares Severity again"
    assert "from core.contracts.canonical import Severity" in _src(rel)


# ── The presentation variants are renamed, and keep their rendering ─────────

@pytest.mark.tier1
def test_security_auditor_keeps_its_uppercase_finding_scale():
    """Its values are serialized via to_dict() and asserted in tests as
    "HIGH" / "CRITICAL", so it must NOT adopt the lowercase canonical values."""
    rel = "core/security/audit/security_auditor.py"
    assert _declares(rel, "AuditSeverity")
    assert not _declares(rel, "Severity")
    src = _src(rel)
    assert 'CRITICAL = "CRITICAL"' in src and 'HIGH = "HIGH"' in src


@pytest.mark.tier1
def test_pydantic_checker_keeps_its_glyph_values():
    """The glyphs are rendered with f-strings, so the values must not change."""
    rel = "scripts/advanced_analysis/pydantic_schema_consistency_checker.py"
    assert _declares(rel, "FindingSeverity")
    assert not _declares(rel, "Severity")
    src = _src(rel)
    assert "🔴" in src and "🟡" in src and "🟢" in src


@pytest.mark.tier1
def test_ci_summary_keeps_its_tuple_values():
    """ci_summary_v2's values are (glyph, code, colour) tuples."""
    rel = "core/github/scripts/ci_summary_v2.py"
    assert _declares(rel, "CiSeverity")
    assert not _declares(rel, "Severity")
    assert '"P0"' in _src(rel) and '"P4"' in _src(rel)


# ── Only one Severity declaration survives ──────────────────────────────────

@pytest.mark.tier1
def test_canonical_module_is_the_only_severity_definition_left():
    declarations = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in ("__pycache__", ".git", "node_modules", "tests")):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "Severity":
                declarations.append(str(path.relative_to(ROOT)))
    assert declarations == ["core/contracts/canonical.py"], declarations
