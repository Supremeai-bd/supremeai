"""AlertSeverity and ExecutionMode — divergent-enum sweep (Issue #1102).

Two different kinds of divergence, and the fix differs accordingly.

AlertSeverity — ONE concept, five member sets. All lowercase, all on the same
    scale, but no two modules agreed on which levels exist:

        _monitoring_legacy   info / warning / critical / emergency
        performance_monitor  info / warning / critical
        sentinel_agent       critical / high / medium / low
        alert_manager        critical / warning / info / debug
        audit_log_analyzer   critical / high / medium / low / info

    An alert raised as HIGH in one module had no representation in another, and
    alert_manager carried a hand-written `severity_order` list because the enum
    offered no ranking. Merged into one union with `order()`.

ExecutionMode — FOUR different concepts wearing one name:

        execution_policy     cache / server / queued / client / byoc   (where)
        providers/registry   native_mcp / goal_mode / browser_channel  (how integrated)
        kernel/interface     sync / async / stream / debate            (invocation)
        llm/interfaces       cloud / local / auto                      (locality)

    Nothing could be compared across them because nothing meant the same thing.
    Three are renamed; `execution_policy` keeps the name it earns.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.contracts.canonical import AlertSeverity  # noqa: E402


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _declares(rel: str, name: str) -> bool:
    for node in ast.walk(ast.parse(_src(rel))):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return True
    return False


# ── AlertSeverity: one union, every legacy level kept ───────────────────────

@pytest.mark.tier1
@pytest.mark.parametrize("member", [
    "DEBUG", "INFO", "LOW", "MEDIUM", "WARNING", "HIGH", "CRITICAL", "EMERGENCY",
])
def test_every_legacy_alert_level_resolves(member):
    assert member in AlertSeverity.__members__, member


@pytest.mark.tier1
def test_the_union_covers_every_module_s_vocabulary():
    """No module may lose a level it can currently emit."""
    per_module = [
        {"info", "warning", "critical", "emergency"},   # _monitoring_legacy
        {"info", "warning", "critical"},                # performance_monitor
        {"critical", "high", "medium", "low"},          # sentinel_agent
        {"critical", "warning", "info", "debug"},       # alert_manager
        {"critical", "high", "medium", "low", "info"},  # audit_log_analyzer
    ]
    present = {a.value for a in AlertSeverity}
    for vocab in per_module:
        assert vocab <= present, vocab - present


@pytest.mark.tier1
def test_debug_is_below_everything_and_emergency_above():
    ranks = {a.value: AlertSeverity.order(a.value) for a in AlertSeverity}
    assert ranks["debug"] == min(ranks.values())
    assert ranks["emergency"] == max(ranks.values())


@pytest.mark.tier1
def test_the_two_sub_scales_are_interleaved_by_meaning():
    """log-scale: debug < info < warning < critical
       risk-scale: low < medium < high < critical

    Both terminate at CRITICAL, so the lower rungs pair up (low~info,
    medium~warning) and `high` lands between warning and critical — a HIGH
    alert is worse than a WARNING one and better than a CRITICAL one.
    """
    assert AlertSeverity.order("low") == AlertSeverity.order("info")
    assert AlertSeverity.order("medium") == AlertSeverity.order("warning")
    assert AlertSeverity.order("warning") < AlertSeverity.order("high")
    assert AlertSeverity.order("high") < AlertSeverity.order("critical")


@pytest.mark.tier1
def test_alert_order_is_fail_closed():
    assert AlertSeverity.order("nonsense") == -1
    assert AlertSeverity.at_least("nonsense", "info") is False
    assert AlertSeverity.at_least("critical", "nonsense") is False
    assert AlertSeverity.at_least("critical", "warning") is True
    assert AlertSeverity.at_least("info", "critical") is False


@pytest.mark.tier1
def test_alert_manager_no_longer_needs_a_hand_written_order_list():
    """Its severity_order list existed only because the enum had no ranking."""
    rel = "scripts/testing/alert_manager.py"
    assert "from core.contracts.canonical import AlertSeverity" in _src(rel)
    assert not _declares(rel, "AlertSeverity")


@pytest.mark.tier1
@pytest.mark.parametrize("rel", [
    "core/_monitoring_legacy.py",
    "core/evolution/performance_monitor.py",
    "core/agents/sentinel_agent.py",
    "scripts/testing/alert_manager.py",
    "scripts/security/audit_log_analyzer.py",
])
def test_every_alert_severity_site_reexports(rel):
    assert not _declares(rel, "AlertSeverity"), f"{rel} declares AlertSeverity again"
    assert "from core.contracts.canonical import AlertSeverity" in _src(rel)


# ── ExecutionMode: four concepts, three renamed ─────────────────────────────

@pytest.mark.tier1
def test_only_one_module_still_calls_it_execution_mode():
    declarations = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in ("__pycache__", ".git", "node_modules", "tests")):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "ExecutionMode":
                declarations.append(str(path.relative_to(ROOT)))
    assert declarations == ["core/execution_policy.py"], declarations


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", [
    ("core/external_agents/providers/registry.py", "ProviderIntegrationKind"),
    ("core/kernel/interface.py", "InvocationStyle"),
    ("core/llm/interfaces.py", "ModelLocality"),
])
def test_the_three_unrelated_concepts_are_renamed(rel, name):
    assert _declares(rel, name), f"{name} missing from {rel}"
    assert not _declares(rel, "ExecutionMode"), f"{rel} still declares ExecutionMode"


@pytest.mark.tier1
def test_the_renamed_concepts_keep_their_own_vocabularies():
    """A rename must not quietly change what each enum can express."""
    assert "NATIVE_MCP" in _src("core/external_agents/providers/registry.py")
    assert "STREAM" in _src("core/kernel/interface.py")
    assert "AUTO" in _src("core/llm/interfaces.py")


@pytest.mark.tier1
def test_the_kept_name_is_the_one_that_earned_it():
    """`execution_policy` really is about where a task executes."""
    src = _src("core/execution_policy.py")
    for member in ("CACHE", "SERVER", "QUEUED", "CLIENT", "BYOC"):
        assert member in src, member
