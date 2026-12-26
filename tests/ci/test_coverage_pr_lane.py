"""tests/ci/test_coverage_pr_lane.py — P1-৬: PR-লেনে কভারেজ গেট সত্যিই চলে।

বাংলা: অডিট ২০২৬-১২-০৯-এ পাওয়া গেল — `ops/ci/coverage_policy.yaml`-এর
থ্রেশহোল্ড (critical 76 / important 59 / overall 57) **nightly full-suite
union**-এ মাপা (~৮৬k টেস্ট), কিন্তু তা ব্যবহার করত একমাত্র nightly জব। কোনো
PR-এ `--cov` চলত না (grep → ০), তাই কভারেজ রিগ্রেশন PR-এ অদৃশ্য ছিল।

সমস্যার দ্বিতীয় অর্ধেকটি আরও ধূর্ত: শুধু `--cov` যোগ করলে গেট **প্রতি PR-এ
লাল** হত — কারণ PR battery (~৫১ ফাইল) দিয়ে মাপা মান critical ৩৩.৩৮% /
important ২৪.৮৭% / overall ২১.৯৩%, অর্থাৎ nightly ফ্লোরের অর্ধেকের কম। যে গেট
কখনো পাস করে না, সেটি গেট নয় — decor। তাই PR-লেনের জন্য আলাদা, **মাপা মানের
সামান্য নিচে** ফ্লোর (`pr_lane:`), আর nightly-র নিজের উঁচু ফ্লোর অপরিবর্তিত।

এই ফাইলটি সাতটি জিনিস পিন করে:
1. policy-তে pr_lane ফ্লোর আছে এবং nightly `pr:` ফ্লোরের চেয়ে **কম**;
2. `--profile pr-lane` সত্যিই pr_lane ফ্লোর ব্যবহার করে (nightly নয়);
3. pr_lane ফ্লোর অনুপস্থিত হলে fail-closed (exit 2), নীরব fallback নয়;
4. মাপা মানের উপরে/নিচে থাকলে যথাক্রমে pass/fail — অর্থাৎ গেট কাজ করে;
5. Tier 2 জব সত্যিই `--cov` + গেট চালায় (ওয়্যারিং);
6. nightly জব অপরিবর্তিত (নিজের প্রোফাইল, নিজের ফ্লোর);
7. থ্রেশহোল্ড নীরবে নামানো হয়নি — nightly `pr:` মান আগের মতোই আছে।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE = REPO_ROOT / "ops" / "ci" / "coverage_quality_gate.py"
POLICY = REPO_ROOT / "ops" / "ci" / "coverage_policy.yaml"
PIPELINE = REPO_ROOT / ".github" / "workflows" / "unified-pipeline.yml"


def _policy() -> dict:
    return yaml.safe_load(POLICY.read_text(encoding="utf-8"))


def _coverage(*, critical: float, important: float) -> dict:
    """একটি কৃত্রিম coverage.json — tiers-এর শতাংশ সরাসরি নিয়ন্ত্রণে।

    বাংলা: প্রতিটি ফাইলে ১০০ স্টেটমেন্ট, `covered` দিয়ে শতাংশ ঠিক করা হয় —
    তাই টেস্টটি আসল battery-র উপর নির্ভরশীল নয় (দ্রুত ও নির্ধারক)।
    """
    files = {}
    # আসল policy-গ্লব মেলে এমন নাম — গেটের ক্রম-০-ম্যাচ fail-closed আচরণ এড়াতে।
    for i, pct in enumerate([critical] * 2):
        files[f"core/security/_synthetic_crit{i}.py"] = {
            "summary": {"num_statements": 100, "covered_lines": int(pct)}
        }
    for i, pct in enumerate([important] * 2):
        files[f"core/services/_synthetic_imp{i}.py"] = {
            "summary": {"num_statements": 100, "covered_lines": int(pct)}
        }
    totals_stmts = sum(v["summary"]["num_statements"] for v in files.values())
    totals_covered = sum(v["summary"]["covered_lines"] for v in files.values())
    return {
        "files": files,
        "totals": {
            "num_statements": totals_stmts,
            "covered_lines": totals_covered,
            "percent_covered": 100 * totals_covered / totals_stmts,
        },
    }


def _run(tmp_path: Path, payload: dict, *args: str, policy: Path = POLICY):
    cov = tmp_path / "coverage.json"
    cov.write_text(json.dumps(payload), encoding="utf-8")
    # loguru stderr-এ লেখে — তাই সব assertion combined output-এ (CI-ও `2>&1 | tee` করে)।
    return subprocess.run(
        [sys.executable, str(GATE), str(cov), str(policy), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


# ── 1. policy আকৃতি ────────────────────────────────────────────────────────
@pytest.mark.parametrize("tier", ["overall", "critical", "important"])
def test_pr_lane_floor_exists_and_is_lower_than_the_nightly_floor(tier: str) -> None:
    policy = _policy()
    floor = policy["pr_lane"][tier]["floor"]
    nightly = policy["thresholds"][tier]["pr"]
    assert isinstance(floor, (int, float))
    assert floor < nightly, (
        f"{tier}: PR battery সেই ফ্লোর পূরণ করতে পারে না (মাপা মান অনেক কম); "
        "pr_lane ফ্লোর nightly ফ্লোরের চেয়ে কম না হলে গেট প্রতি PR-এ লাল হত"
    )


def test_nightly_thresholds_are_unchanged_by_the_pr_lane_work() -> None:
    """nightly-র ফ্লোর নামিয়ে PR-কে সবুজ করা হয়নি — সেটাই হত সবচেয়ে খারাপ ঠিক।"""
    thresholds = _policy()["thresholds"]
    assert thresholds["critical"]["pr"] == 76
    assert thresholds["important"]["pr"] == 59
    assert thresholds["overall"]["pr"] == 57


# ── 2/3. প্রোফাইল নির্বাচন ─────────────────────────────────────────────────
def test_pr_lane_profile_uses_the_pr_lane_floor(tmp_path: Path) -> None:
    """critical ৫০% — nightly ফ্লোরে (৭৬) ব্যর্থ, pr_lane ফ্লোরে (৩২) পাস।"""
    result = _run(
        tmp_path,
        _coverage(critical=50, important=40),
        "--profile",
        "pr-lane",
        "--tiers",
        "critical",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Profile: pr-lane" in result.stdout + result.stderr


def test_nightly_profile_still_enforces_the_high_floor(tmp_path: Path) -> None:
    result = _run(tmp_path, _coverage(critical=50, important=40), "--tiers", "critical")
    assert result.returncode == 1, "50% critical must fail the nightly floor (76)"
    assert "below 76" in (result.stdout + result.stderr)  # nightly ফ্লোর অটুট


def test_missing_pr_lane_floor_fails_closed_instead_of_falling_back(
    tmp_path: Path,
) -> None:
    """pr_lane ব্লক মুছে ফেললে গেট যেন nightly ফ্লোরে নীরবে ফিরে না যায়।"""
    policy = _policy()
    policy.pop("pr_lane")
    stripped = tmp_path / "policy.yaml"
    stripped.write_text(yaml.safe_dump(policy), encoding="utf-8")
    result = _run(
        tmp_path,
        _coverage(critical=50, important=40),
        "--profile",
        "pr-lane",
        "--tiers",
        "critical",
        policy=stripped,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "pr_lane" in (result.stdout + result.stderr)


# ── 4. গেট আসলে কাজ করে ───────────────────────────────────────────────────
def test_pr_lane_fails_on_a_real_regression(tmp_path: Path) -> None:
    """মাপা মানের অনেক নিচে নামলে pr-lane-ও লাল — নাহলে গেটটি সাজানো।"""
    result = _run(
        tmp_path,
        _coverage(critical=10, important=5),
        "--profile",
        "pr-lane",
        "--tiers",
        "overall,critical,important",
    )
    assert result.returncode == 1
    assert "Quality Gate FAILED" in (result.stdout + result.stderr)


# ── 5/6. ওয়্যারিং ─────────────────────────────────────────────────────────
def test_tier2_battery_measures_coverage_and_runs_the_gate() -> None:
    """Tier 2 জব (Fallback/Priority 3) — যেটি সত্যিই CI-তে চলে।"""
    workflow = yaml.safe_load((PIPELINE.parent / "ci-pr.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["tests"]
    gate_job = workflow["jobs"]["coverage-gate"]
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    gate_runs = "\n".join(step.get("run", "") for step in gate_job["steps"])
    # #2708 #2: batteries measure all three production packages — core, gateway, browser.
    for pkg in ("apps/core", "apps/gateway", "apps/browser"):
        assert f"--cov={pkg}" in runs, (
            f"PR-লেনে {pkg} কভারেজ মাপা না হলে তার গেট চালানোরও কিছু নেই"
        )
    assert "--cov-config=apps/core/.coveragerc" in runs
    assert "ops/ci/coverage_quality_gate.py /tmp/pr-coverage.json" in gate_runs
    assert "--profile pr-lane" in gate_runs
    # #2708 #2: the PR-lane gate evaluates the gateway/browser tiers too
    assert "--tiers overall,critical,important,gateway,browser" in gate_runs
    gate_step = next(
        s for s in gate_job["steps"] if "coverage_quality_gate.py" in s.get("run", "")
    )
    # বাংলা (P5): coverage battery-shard-এই মাপা হয়, তাই gate-ও সেখানে — battery ব্যর্থ হলেও
    # (!cancelled() = status-function; cancel হলে বাদ) চলে; ${{ }} wrapper সহ সরাসরি।
    assert gate_job["if"] == "${{ always() && needs.tests.result != 'skipped' }}", (
        "বattery ব্যর্থ হলেও কভারেজ-সংকেত দেখা উচিত — নাহলে দুই সংকেত মিশে যায়"
    )


def test_nightly_full_suite_job_keeps_its_own_profile() -> None:
    """nightly গেট PR-lane প্রোফাইলে নামিয়ে দেওয়া হয়নি।"""
    nightly = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "_nightly-tests.yml").read_text(
            encoding="utf-8"
        )
    )
    runs = "\n".join(
        step.get("run", "") for step in nightly["jobs"]["full-suite-ratchet"]["steps"]
    )
    assert "ops/ci/coverage_quality_gate.py /tmp/coverage.json" in runs
    assert "--profile pr-lane" not in runs
