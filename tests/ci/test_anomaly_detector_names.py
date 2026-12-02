"""AnomalyDetector naming — the widest duplicate-class cluster (Issue #1102).

Eight modules declared a class called `AnomalyDetector`. They were not the same
class, and not even the same KIND of detector:

    bug_prophet                predicts bugs from an event stream
    defense_system             detects adversarial input vs a reference distribution
    performance_monitor        z-score over recorded performance metrics
    data_trend_anomaly_agent   trend breaks in business data
    performance_guardian       the guardian's statistical detector
    sentinel_agent             the sentinel's monitoring detector
    multicloud_quota_monitor   quota and usage anomalies across cloud accounts
    behavioral_analyzer        IP churn, unusual time, rapid actions

Nothing was shared but the name. A reader searching for "the anomaly detector"
found eight, and a refactor touching one could not be sure which.

Each is renamed for what it actually detects. The name is not deleted — it was
never a concept, only a label eight things happened to wear.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

EXPECTED = {
    "core/scripts/devops/bug_prophet.py": "BugProphetDetector",
    "core/self_evolution/adversarial_defense/defense_system.py": "AdversarialAnomalyDetector",
    "core/evolution/performance_monitor.py": "PerformanceAnomalyDetector",
    "core/agents/data_trend_anomaly_agent.py": "DataTrendAnomalyDetector",
    "core/agents/performance_guardian.py": "GuardianAnomalyDetector",
    "core/agents/sentinel_agent.py": "SentinelAnomalyDetector",
    "core/agents/devops/multicloud_quota_monitor.py": "QuotaAnomalyDetector",
    "core/security/intelligence/behavioral_analyzer.py": "BehavioralAnomalyDetector",
}

SKIP_PARTS = {"__pycache__", ".git", "node_modules", "dist", "build", "target",
              "venv", ".venv", "gen", "out", "tests", "generated"}


def _classes(rel: str) -> set[str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


@pytest.mark.tier1
@pytest.mark.parametrize("rel,name", sorted(EXPECTED.items()))
def test_each_detector_has_its_own_name(rel, name):
    classes = _classes(rel)
    assert name in classes, f"{name} missing from {rel}"
    assert "AnomalyDetector" not in classes, f"{rel} still declares AnomalyDetector"


@pytest.mark.tier1
def test_no_module_declares_anomaly_detector_any_more():
    found = []
    for path in ROOT.rglob("*.py"):
        if any(p in path.parts for p in SKIP_PARTS):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "AnomalyDetector":
                found.append(str(path.relative_to(ROOT)))
    assert found == [], f"AnomalyDetector declared again in {found}"


@pytest.mark.tier1
def test_the_eight_names_are_distinct():
    """A rename that produced two identical names would just move the problem."""
    names = list(EXPECTED.values())
    assert len(names) == len(set(names)) == 8


@pytest.mark.tier1
def test_each_detector_kept_its_own_methods():
    """The rename must not have merged or dropped behaviour."""
    signatures = {
        "core/scripts/devops/bug_prophet.py": "process_event",
        "core/self_evolution/adversarial_defense/defense_system.py": "detect_anomaly",
        "core/evolution/performance_monitor.py": "detect",
        "core/security/intelligence/behavioral_analyzer.py": "detect_ip_churn",
        "core/agents/devops/multicloud_quota_monitor.py": "add_value",
    }
    for rel, method in signatures.items():
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert f"def {method}" in src, f"{rel} lost {method}"


@pytest.mark.tier1
def test_insight_mage_reexports_the_renamed_detector():
    """It re-exported the guardian's detector under the old name."""
    src = (ROOT / "core/agents/insight_mage.py").read_text(encoding="utf-8")
    assert "GuardianAnomalyDetector" in src
    assert "AnomalyDetector" not in src.replace("GuardianAnomalyDetector", "")


@pytest.mark.tier1
def test_the_tests_that_imported_the_old_name_still_resolve():
    """Three test modules imported `AnomalyDetector` by name; they now alias the
    renamed class, so the assertions inside them are unchanged."""
    for rel in ["core/tests/agents/test_agents_unified.py",
                "core/tests/services/test_phase3_evolution.py",
                "core/tests/agents/test_agents_insight_mage.py"]:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "as AnomalyDetector" in src, f"{rel} no longer aliases the rename"
