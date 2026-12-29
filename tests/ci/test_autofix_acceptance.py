"""Tier-2 acceptance measurement — ops/ci/measure_autofix_acceptance.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "acceptance_under_test", ROOT / "ops/ci/measure_autofix_acceptance.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_cohort_classification_and_rates():
    mod = _load_module()
    prs = [
        {"number": 1, "title": "chore: ruff autofix sweep", "head": {"ref": "feature/x"},
         "merged_at": "2026-12-29T00:00:00Z"},
        {"number": 2, "title": "normal work", "head": {"ref": "feature/autofix-ci"},
         "merged_at": None},
        {"number": 3, "title": "feat: something", "head": {"ref": "feature/y"},
         "merged_at": "2026-12-29T00:00:00Z"},
        {"number": 4, "title": "fix: other", "head": {"ref": "feature/z"},
         "merged_at": "2026-12-29T00:00:00Z"},
    ]
    assert mod.is_autofix_pr(prs[0]) and mod.is_autofix_pr(prs[1])
    assert not mod.is_autofix_pr(prs[2]) and not mod.is_autofix_pr(prs[3])
    summary = mod.summarize_prs(prs, "o/r")
    cohort = summary["autofix_cohort"]
    assert cohort == {"total": 2, "merged": 1, "closed_unmerged": 1, "acceptance_rate": 0.5}
    base = summary["baseline_all_closed"]
    assert base["total"] == 4 and base["merged"] == 3 and base["acceptance_rate"] == 0.75
    assert summary["autofix_pr_numbers"] == [1, 2] and summary["status"] == "measured"


def test_invalid_repo_is_unavailable_not_crash():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/measure_autofix_acceptance.py"),
         "--json", "--repo", "no-slash-here"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["status"] == "unavailable" and "owner/name" in payload["reason"]


def test_live_or_unavailable_contract():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "ops/ci/measure_autofix_acceptance.py"),
         "--json", "--repo", "Supremeai-bd/supremeai", "--limit", "5"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)  # network থাকুক বা না থাকুক, contract একই
    assert payload["status"] in ("measured", "unavailable") and payload["schema"] == 1
    if payload["status"] == "measured":
        assert "autofix_cohort" in payload and "baseline_all_closed" in payload
