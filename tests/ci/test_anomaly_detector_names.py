"""বাংলা মন্তব্য: #1102-এর নাম, enum ও lifecycle contract regression tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

EXPECTED = {
    "apps/core/scripts/devops/bug_prophet.py": "BugProphetDetector",
    "apps/core/self_evolution/adversarial_defense/defense_system.py": "AdversarialAnomalyDetector",
    "apps/core/evolution/performance_monitor.py": "PerformanceAnomalyDetector",
    "apps/core/agents/data_trend_anomaly_agent.py": "DataTrendAnomalyDetector",
    "apps/core/agents/performance_guardian.py": "GuardianAnomalyDetector",
    "apps/core/agents/sentinel_agent.py": "SentinelAnomalyDetector",
    "apps/core/agents/devops/multicloud_quota_monitor.py": "QuotaAnomalyDetector",
    "apps/core/security/intelligence/behavioral_analyzer.py": "BehavioralAnomalyDetector",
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
                found.append(path.relative_to(ROOT).as_posix())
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
        "apps/core/scripts/devops/bug_prophet.py": "process_event",
        "apps/core/self_evolution/adversarial_defense/defense_system.py": "detect_anomaly",
        "apps/core/evolution/performance_monitor.py": "detect",
        "apps/core/security/intelligence/behavioral_analyzer.py": "detect_ip_churn",
        "apps/core/agents/devops/multicloud_quota_monitor.py": "add_value",
    }
    for rel, method in signatures.items():
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert f"def {method}" in src, f"{rel} lost {method}"


@pytest.mark.tier1
def test_insight_mage_reexports_the_renamed_detector():
    """বাংলা মন্তব্য: bridge ডেটা-ট্রেন্ড detector-এর নিজস্ব নাম re-export করে।"""
    src = (ROOT / "apps/core/agents/insight_mage.py").read_text(encoding="utf-8")
    assert "DataTrendAnomalyDetector" in src
    assert "AnomalyDetector" not in src.replace("DataTrendAnomalyDetector", "")


@pytest.mark.tier1
def test_the_tests_that_imported_the_old_name_still_resolve():
    """Three test modules imported `AnomalyDetector` by name; they now alias the
    renamed class, so the assertions inside them are unchanged."""
    for rel in ["apps/core/tests/agents/test_agents_unified.py",
                "apps/core/tests/services/test_phase3_evolution.py",
                "apps/core/tests/agents/test_agents_insight_mage.py"]:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "as AnomalyDetector" in src, f"{rel} no longer aliases the rename"


@pytest.mark.tier1
@pytest.mark.parametrize("namespace", ["core.agents", "agents"])
def test_insight_mage_exports_its_actual_data_trend_detector(namespace):
    # বাংলা মন্তব্য: একই নামের অন্য detector নয়; source class identity-ই চুক্তি।
    import importlib

    bridge = importlib.import_module(f"{namespace}.insight_mage")
    source = importlib.import_module(f"{namespace}.data_trend_anomaly_agent")
    assert bridge.DataTrendAnomalyDetector is source.DataTrendAnomalyDetector
    assert "DataTrendAnomalyDetector" in bridge.__all__
    assert not hasattr(bridge, "GuardianAnomalyDetector")
    assert bridge.DataTrendAnomalyDetector(z_threshold=3.0).z_threshold == 3.0


@pytest.mark.tier1
def test_adversarial_detector_keeps_sanitizer_and_anomaly_renames():
    # বাংলা মন্তব্য: conflict resolve-এ main-এর sanitizer fix বা PR-এর rename হারাবে না।
    tree = ast.parse((ROOT / "apps/core/self_evolution/adversarial_defense/defense_system.py").read_text())
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    assert "AdversarialInputSanitizer" in classes
    assert "AdversarialAnomalyDetector" in classes
    assert "InputSanitizer" not in classes
    assert "AnomalyDetector" not in classes
    constructor = next(node for node in classes["AdversarialDetector"].body
                       if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    bindings = {
        target.attr: node.value.func.id
        for node in ast.walk(constructor) if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
        for target in node.targets if isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name) and target.value.id == "self"
    }
    assert bindings["input_sanitizer"] == "AdversarialInputSanitizer"
    assert bindings["anomaly_detector"] == "AnomalyDetector"
    # বাংলা মন্তব্য: optional ML package ছাড়াই assignment-এর একই-class identity যাচাই।
    aliases = {target.id: node.value.id for node in tree.body
               if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name)
               for target in node.targets if isinstance(target, ast.Name)}
    assert aliases[bindings["anomaly_detector"]] == "AdversarialAnomalyDetector"
