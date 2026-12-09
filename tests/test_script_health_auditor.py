"""tests/test_script_health_auditor.py — স্ক্রিপ্ট-স্বাস্থ্য অডিটর চুক্তি টেস্ট।

বাংলা: অডিটর auto-adapting মেকানিজম — কোডবেস বদলালে প্রার্থী-তালিকাও নিজে বদলায়।
এই টেস্ট স্কোরিং-নিয়ম, র‍্যাচেট-চুক্তি ও fail-loud আচরণ pin করে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "quality" / "script_health_auditor.py"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts.quality.script_health_auditor import (  # noqa: E402
    MARKERS,
    score_file,
)

import pytest  # noqa: E402


@pytest.mark.tier1
def test_score_file_counts_weighted_markers() -> None:
    """বয়লারপ্লেট-মার্কার ওজন অনুযায়ী গণনা হয় — sys_path_insert সবচেয়ে ভারী।"""
    sample = (
        "REPO = Path(__file__).resolve().parents[2]\n"
        "sys.path.insert(0, str(REPO))\n"
        "sys.path.insert(0, str(REPO / 'lib'))\n"
        "subprocess.run(['ls'])\n"
        "p = argparse.ArgumentParser()\n"
    )
    s = score_file(sample)
    assert s["hits"]["path_parents"] == 1
    assert s["hits"]["sys_path_insert"] == 2
    assert s["hits"]["inline_subprocess"] == 1
    assert s["hits"]["argparse_boiler"] == 1
    expected = 1 * 2 + 2 * 3 + 1 * 1 + 1 * 1
    assert s["score"] == expected


@pytest.mark.tier1
def test_clean_file_scores_zero() -> None:
    """smart_common-মাইগ্রেট করা ফাইলের মতো পরিষ্কার সোর্স স্কোর ০।"""
    clean = "from lib.smart_common import ROOT, run, log\n\nlog('hi')\n"
    assert score_file(clean)["score"] == 0


@pytest.mark.tier1
def test_all_markers_have_positive_weight() -> None:
    assert MARKERS, "মার্কার-তালিকা খালি হলে অডিট অন্ধ"
    for name, (_pat, weight) in MARKERS.items():
        assert weight > 0, name


@pytest.mark.tier1
def test_auditor_runs_and_writes_report() -> None:
    """আসল রান: টার্মিনাল রিপোর্ট আসে, exit 0।"""
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-1500:]
    assert "স্ক্যান:" in result.stdout


@pytest.mark.tier1
def test_ratchet_check_fails_loud_without_baseline_then_passes() -> None:
    """--check: baseline না-থাকলে fail-loud (exit অশূন্য); rebase-এর পরে পাস।"""
    baseline = ROOT / "config" / "ci" / "script_health_baseline.json"
    backup = baseline.with_suffix(".json.bak-t")
    had_baseline = baseline.exists()
    if had_baseline:
        backup.write_bytes(baseline.read_bytes())
        baseline.unlink()
    try:
        gone = subprocess.run(
            [sys.executable, str(SCRIPT), "--check"],
            cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
        )
        assert gone.returncode != 0, "baseline ছাড়া --check ফেইল-লাউড হতে হবে"
        assert "rebase" in (gone.stderr + gone.stdout)

        rebase = subprocess.run(
            [sys.executable, str(SCRIPT), "--rebase"],
            cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
        )
        assert rebase.returncode == 0, (rebase.stdout + rebase.stderr)[-1500:]

        check = subprocess.run(
            [sys.executable, str(SCRIPT), "--check"],
            cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
        )
        assert check.returncode == 0, (check.stdout + check.stderr)[-1500:]
    finally:
        if had_baseline:
            baseline.write_bytes(backup.read_bytes())
            backup.unlink()
