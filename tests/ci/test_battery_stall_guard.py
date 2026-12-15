"""tests/ci/test_battery_stall_guard.py — ব্যাটারির stall-detector চুক্তি (#2220)।

মাপা (~৪০ PR run): ব্যাটারি স্বাভাবিকভাবে ৯৩–১৬৫s, কিন্তু ~১০% run-এ সেশন ঝুলে budget-guard-এর
৪৫৩s পর্যন্ত বসে থাকত, আর কোন টেস্ট — তা শুধু job log-এ। এখানে লক করা হয়:
  * stall-সীমা প্রতি-টেস্ট `--timeout`-এর যথেষ্ট উপরে (স্বাভাবিক রানে কখনো false abort নয়) আর
    বাজেটের soft deadline-এর নিচে (নাহলে লাভ নেই);
  * beacon চলমান টেস্ট/অবস্থা ঠিক বলে (worker-crash সহ);
  * সত্যিকারের ঝুলে-থাকা টেস্ট stall-এ থামে, exit 75 (EX_TEMPFAIL, "টেস্ট-ব্যর্থতা নয়"), আর
    status/annotation-এ তার নাম থাকে; সবুজ রান অপরিবর্তিত।
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import pytest_progress_beacon as beacon
import run_pytest_budgeted as budgeted

WORKFLOW = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
BATTERY_ARGS = ROOT / "config" / "ci" / "pr-battery.args"
BATTERY_STEP = "Run Full Unit & Component Guard Battery"
JOBS = ("render-heavy-gate-fallback", "render-heavy-gate-emergency")
RUNNER = ROOT / "scripts" / "ci" / "run_pytest_budgeted.py"


def _battery_run(job_name: str) -> str:
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"][job_name]
    return next(s for s in job["steps"] if s.get("name") == BATTERY_STEP)["run"]


def _flag(run: str, name: str) -> int:
    match = re.search(rf"--{name}\s+(\d+)", run)
    assert match, f"battery step must pass --{name}"
    return int(match.group(1))


# ── ১. ওয়্যারিং: stall-সীমা নিরাপদ জানালায় ────────────────────────────────
def test_stall_limit_sits_between_the_per_test_timeout_and_the_budget() -> None:
    per_test = int(re.search(r"^--timeout=(\d+)$", BATTERY_ARGS.read_text(), re.MULTILINE).group(1))
    for job_name in JOBS:
        run = _battery_run(job_name)
        stall, budget = _flag(run, "stall-seconds"), _flag(run, "budget-seconds")
        # বাংলা: per-test timeout (thread method) worker মেরে ইভেন্ট আনে; তার উপরে বড় মার্জিন — স্বাভাবিক
        # রানে মাপা সর্বোচ্চ নীরবতা ~২৮s, তাই এখানে false abort অসম্ভব।
        assert stall >= per_test + 45, f"{job_name}: stall {stall}s per-test timeout {per_test}s-এর খুব কাছে"
        soft = budgeted.plan_deadlines(budget).soft
        assert soft is not None and stall + 60 <= soft, f"{job_name}: stall {stall}s বাজেটের চেয়ে কিছু বাঁচায় না"


# ── ২. beacon: কী চলছে, কতগুলো শেষ ─────────────────────────────────────────
def test_beacon_tracks_inflight_done_and_worker_crash(tmp_path: Path) -> None:
    path = tmp_path / "b.json"
    b = beacon.Beacon(str(path))
    b.add_total(3)
    b.add_total(2)  # xdist: প্রতিটি worker জানায়; সর্বোচ্চটাই মোট
    for nodeid in ("t::a", "t::b", "t::c"):
        b.start(nodeid)
    b.report("t::a", "setup")
    b.report("t::a", "call")
    b.report("t::a", "teardown")
    b.report("t::b", "???")  # xdist worker crash — teardown আসে না
    data = beacon.read_beacon(str(path))
    assert data["phase"] == "tests" and data["total"] == 3 and data["done"] == 2
    assert [item["nodeid"] for item in data["inflight"]] == ["t::c"]
    assert "running: t::c (running" in beacon.describe(data)


def test_describe_distinguishes_collection_and_teardown_hangs(tmp_path: Path) -> None:
    assert "before the first test" in beacon.describe(None)
    b = beacon.Beacon(str(tmp_path / "b.json"))
    b.write()
    assert "collection/startup" in beacon.describe(beacon.read_beacon(b.path))
    b.add_total(1)
    b.start("t::only")
    b.report("t::only", "teardown")
    b.set_phase("sessionfinish")
    text = beacon.describe(beacon.read_beacon(b.path))
    assert "done=1/1" in text and "session teardown / worker exit" in text


def test_beacon_is_inert_without_its_env_and_in_xdist_workers(monkeypatch) -> None:
    class Config:
        workerinput = ("gw0",)

    monkeypatch.setenv(beacon.ENV_VAR, "/nonexistent/should-not-be-written.json")
    beacon.pytest_configure(Config())  # type: ignore[arg-type]
    assert beacon._BEACON is None
    monkeypatch.delenv(beacon.ENV_VAR)
    beacon.pytest_configure(object())  # type: ignore[arg-type]
    assert beacon._BEACON is None


def test_summary_explains_a_stall_abort(tmp_path: Path) -> None:
    import battery_status_summary as summary

    status = tmp_path / "s.json"
    status.write_text(json.dumps({"outcome": "stall-abort", "pytest_exit": 75, "where": "running: t::x"}))
    text = "\n".join(summary.summarize(status))
    assert "stall limit" in text and "where=running: t::x" in text


# ── ৩. end-to-end: আসল pytest সন্তান-প্রসেস ─────────────────────────────────
def _run(tmp_path: Path, body: str, stall: int, retries: int = 0) -> tuple[int, dict, str, float]:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_case.py").write_text(body, encoding="utf-8")
    status = tmp_path / "status.json"
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(RUNNER), "--budget-seconds", "120", "--stall-seconds", str(stall),
         "--stall-retries", str(retries), "--status-json", str(status), "--",
         str(suite), "-q", "-p", "no:cacheprovider", "-p", "no:xdist"],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    return proc.returncode, json.loads(status.read_text()), proc.stdout, time.monotonic() - started


def test_a_real_hang_stops_at_the_stall_limit_and_names_the_test(tmp_path: Path) -> None:
    body = (
        "import time, pytest\n"
        "def test_fine():\n    pass\n"
        "@pytest.mark.timeout(0)\n"  # pytest-timeout ধরতে পারে না এমন hang-এর অনুকরণ
        "def test_blocks_forever():\n    time.sleep(10_000)\n"
    )
    code, status, out, wall = _run(tmp_path, body, stall=3)
    assert code == budgeted.EXIT_DEADLINE_ABORT, out[-800:]
    assert status["outcome"] == "stall-abort" and status["halt_reason"] == "stall"
    assert "test_case.py::test_blocks_forever" in status["where"]
    assert "::error title=Battery stalled::" in out and "test_blocks_forever" in out
    assert wall < 60, f"stall-এ থামেনি, বাজেট পর্যন্ত বসে ছিল ({wall:.0f}s)"


def test_a_green_run_is_untouched(tmp_path: Path) -> None:
    code, status, out, _ = _run(tmp_path, "def test_a():\n    pass\ndef test_b():\n    pass\n", stall=30)
    assert code == 0, out[-800:]
    assert status["outcome"] == "clean" and status["halt_reason"] is None and "where" not in status
    assert status["progress"]["done"] == status["progress"]["total"] == 2
    assert status["max_progress_gap_seconds"] < 30


# ── ৪. stall-retry (#2320 flake): re-run-এ সেরে যাওয়া deadlock-এর স্বয়ংক্রিয় পুনরায় চালা ──
def test_a_stall_retry_passes_when_the_second_attempt_is_clean(tmp_path: Path) -> None:
    """প্রথম প্রচেষ্টায় একবারের hang → stall-abort; retry-তে পরিষ্কার → মোট ফল সবুজ (#2308/#2320 মাপা)।"""
    body = '''import time, pytest
from pathlib import Path
MARKER = Path(__file__).with_name("attempt.marker")

@pytest.mark.timeout(0)
def test_hang_once_then_pass():
    if not MARKER.exists():
        MARKER.write_text("x")
        time.sleep(10_000)
'''
    code, status, out, wall = _run(tmp_path, body, stall=3, retries=1)
    assert code == 0, out[-1200:]
    assert status["outcome"] == "clean" and status["retried_after_stall"] is True
    assert [a["outcome"] for a in status["attempts"]] == ["stall-abort", "clean"]
    assert "::warning title=Battery stall retry::" in out
    assert wall < 90


def test_a_repeated_stall_stays_red(tmp_path: Path) -> None:
    """পুনরাবৃত্ত stall = সত্যিকারের সমস্যা — retry-এর পরেও লাল, শেষ প্রচেষ্টার ফলই ফিরে।"""
    body = '''import time, pytest

@pytest.mark.timeout(0)
def test_blocks_forever():
    time.sleep(10_000)
'''
    code, status, out, wall = _run(tmp_path, body, stall=3, retries=1)
    assert code == budgeted.EXIT_DEADLINE_ABORT, out[-800:]
    assert status["outcome"] == "stall-abort"
    assert len(status["attempts"]) == 2 and status["attempts"][-1]["outcome"] == "stall-abort"
    assert wall < 90


def test_retry_budget_is_the_remaining_deadline_and_never_exceeds_the_plan() -> None:
    """retry-এর বাজেট = মূল hard-deadline-এর বাকি — মোট wall-clock সীমা স্থির (#2139 চুক্তি)।"""
    plan = budgeted.plan_deadlines(480)
    assert budgeted.retry_budget(plan, 200) == plan.hard - 200
    assert budgeted.retry_budget(plan, 430) is None  # < 60s বাকি → retry-এর অর্থ নেই
    assert budgeted.retry_budget(budgeted.plan_deadlines(100), 50) is None
