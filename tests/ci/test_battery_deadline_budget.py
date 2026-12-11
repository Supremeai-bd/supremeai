#!/usr/bin/env python3
"""tests/ci/test_battery_deadline_budget.py — ব্যাটারির সময়-বাজেট চুক্তি (#2139)।

যে ঘটনা এই ব্যাটারি জন্ম দিয়েছে (মাপা, CI run `48688624477` attempt 1 **ও** 2):
    `render-heavy-gate-fallback`-এর `timeout-minutes: 15`, অথচ `pr-battery.args`-এ
    ছিল শুধু `--timeout=90` — **প্রতি টেস্টে**। ১৫৫৪ টেস্টে worst case ~৩৮ ঘণ্টা,
    তাই একটি ঝুলে-থাকা টেস্টে GitHub নিজেই ঠিক ৯০০s-এ job কেটে `cancelled` লেখে।
    pytest কোনোদিন বলে না **কোন টেস্টে** আটকেছে, আর coverage JSON-ও লেখা হয় না
    (মাপা: SIGINT-এও xdist JSON লেখে না) — ফলে coverage-গেট মিথ্যা কারণ
    "the battery step did not produce coverage" দেখায়।

তাই চুক্তি (এই ফাইল লক করে):
    ১. ওয়ার্কফ্লো আর খালি `pytest` চালায় না — deadline-guard র‍্যাপার চালায়,
       বাজেট job-ceiling-এর **ভেতরে** (৪৮০s ≤ ৯০০s এবং স্বাভাবিক রানের অনেক উপরে);
    ২. বাজেট-প্ল্যান: soft deadline ABRT (faulthandler) → hard deadline KILL,
       grace মাপা ও সীমাবদ্ধ, এবং ছোট বাজেটে soft হারিয়ে deadline-কে ভেঙে দেয় না;
    ৩. থামানো হলে exit code 75/76 — ১ নয় (১ = "টেস্ট ভাঙা", ভুল কারণ দেখাত);
    ৪. coverage-গেট ব্যাটারি-স্ট্যাটাস পড়ে সৎ কারণ ছাপে, শুধু "coverage নেই" নয়;
    ৫. বাইপাস/লোকাল: বাজেট ০ হলে ব্যাটারি অপরিবর্তিত (plain pytest)।
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import battery_status_summary  # noqa: E402
import run_pytest_budgeted as budgeted  # noqa: E402

BATTERY_STEP = "Run Full Unit & Component Guard Battery"
PR_JOB = "render-heavy-gate-fallback"
EMERGENCY_JOB = "render-heavy-gate-emergency"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _battery_step(job_name: str) -> tuple[dict, dict]:
    job = _workflow()["jobs"][job_name]
    step = next(s for s in job["steps"] if s.get("name") == BATTERY_STEP)
    return job, step


def _budget(job_name: str) -> int:
    _, step = _battery_step(job_name)
    match = re.search(r"--budget-seconds\s+(\d+)", step["run"])
    assert match, f"{job_name}: battery step must pass --budget-seconds"
    return int(match.group(1))


# ── ১. ওয়্যারিং: ব্যাটারি deadline-guard দিয়েই চলে ─────────────────────────
@pytest.mark.parametrize("job_name", [PR_JOB, EMERGENCY_JOB])
def test_battery_runs_through_the_budgeted_runner(job_name: str) -> None:
    job, step = _battery_step(job_name)
    run = step["run"]
    assert "scripts/ci/run_pytest_budgeted.py" in run, (
        f"{job_name}: খালি `python -m pytest` — job-ceiling-ই একমাত্র দেয়াল, "
        "হ্যাং-এ টেস্টের নাম কোনোদিন পাওয়া যাবে না (মাপা: ৯০০s-এ cancelled, attempt 1 ও 2)"
    )
    assert "--budget-seconds" in run
    # re-verify that the outer ceiling still exists: budget is meaningless without it
    assert isinstance(job.get("timeout-minutes"), int) and job["timeout-minutes"] > 0


def test_budget_sits_inside_the_job_ceiling_and_far_above_a_normal_run() -> None:
    """বাজেট = ৪৮০s ≤ ৯০০s job-ceiling; স্বাভাবিক রান মাপা ৯১–২২৫s।"""
    for job_name in (PR_JOB, EMERGENCY_JOB):
        job, _ = _battery_step(job_name)
        ceiling = job["timeout-minutes"] * 60
        budget = _budget(job_name)
        assert budget < ceiling, (
            f"{job_name}: বাজেট {budget}s ≥ ceiling {ceiling}s — GitHub আগেই কেটে দেবে, "
            "faulthandler ডাম্প পাব না"
        )
        # অন্তত একটা worker-সেটআপের জায়গা থাকা দরকার
        assert ceiling - budget >= 240, "deadline-এর পর status লেখার সময়ও দরকার"
        assert budget >= 300, "স্বাভাবিক রানের (২২৫s) চেয়ে যথেষ্ট উপরে নয় — flaky abort হবে"


def test_coverage_gate_reports_the_real_cause(tmp_path: Path) -> None:
    """coverage না-থাকলে শুধু উপসর্গ নয় — স্ট্যাটাস ফাইল পড়ে কারণ বলে।"""
    steps = _workflow()["jobs"][PR_JOB]["steps"]
    gate = next(s for s in steps if "coverage_quality_gate.py" in s.get("run", ""))
    assert "battery_status_summary.py" in gate["run"], (
        "coverage-গেট মিথ্যা কারণ দেখাবে: job-ceiling-এ কাটা পড়লে coverage নেই, "
        "কিন্তু আসল কারণ hang"
    )
    assert gate["run"].index("battery_status_summary.py") < gate["run"].index("exit 1")


# ── ২. ডেডলাইন-প্ল্যান: soft → hard, সীমিত grace ──────────────────────────
def test_deadline_plan_halves_the_warning_and_the_kill() -> None:
    plan = budgeted.plan_deadlines(480)
    assert plan.hard == 480
    assert plan.soft is not None and 0 < plan.soft < plan.hard
    assert 10 <= plan.grace <= 30, "faulthandler ডাম্পের জন্য বাস্তবসম্মত grace নয়"


def test_tiny_budget_never_breaks_its_own_deadline() -> None:
    """ছোট বাজেটে soft হারিয়ে যেতে পারে, কিন্তু hard কখনো বাজেট ছাড়ায় না।"""
    for seconds in (1, 5, 9, 10, 11, 60):
        plan = budgeted.plan_deadlines(seconds)
        assert plan.hard == seconds
        assert plan.soft is None or 0 < plan.soft < plan.hard


def test_zero_budget_is_a_passthrough() -> None:
    plan = budgeted.plan_deadlines(0)
    assert plan.soft is None and plan.hard == 0


# ── ৩. exit code: থামানো = 75/76, টেস্ট-ব্যর্থতা = pytest-এর নিজের কোড ───────
def test_halt_exit_codes_are_not_test_failure() -> None:
    assert budgeted.EXIT_DEADLINE_ABORT == 75
    assert budgeted.EXIT_HARD_KILL == 76
    assert 1 not in (budgeted.EXIT_DEADLINE_ABORT, budgeted.EXIT_HARD_KILL), (
        "১ = pytest-এর টেস্ট-ব্যর্থতা; deadline-এ ১ দিলে ল্যান্ডিং-লজিক ভুল কারণ দেখাবে"
    )


def test_status_writer_is_atomic_enough_and_reports_facts(tmp_path: Path) -> None:
    status = tmp_path / "nested" / "status.json"
    budgeted._write_status(str(status), {"schema": 1, "outcome": "clean"})
    assert json.loads(status.read_text())["outcome"] == "clean"


# ── ৪. সৎ ডায়াগনস্টিক ────────────────────────────────────────────────────
def test_summary_explains_a_deadline_abort(tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    status.write_text(
        json.dumps({"outcome": "deadline-abort", "pytest_exit": 75, "elapsed_seconds": 480})
    )
    text = "\n".join(battery_status_summary.summarize(status))
    assert "wall-clock budget" in text
    assert "hang" in text
    assert "coverage regression" in text, "উপসর্গকে কারণ বলে চালিয়ে দেওয়া চলবে না"


def test_summary_is_honest_about_a_missing_status_file(tmp_path: Path) -> None:
    text = "\n".join(battery_status_summary.summarize(tmp_path / "absent.json"))
    assert "cause is unknown" in text


def test_summary_never_fails_the_step() -> None:
    assert battery_status_summary.main(["/nonexistent/status.json"]) == 0
