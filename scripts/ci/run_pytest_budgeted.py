#!/usr/bin/env python3
"""scripts/ci/run_pytest_budgeted.py — pytest-কে job-ceiling-এর *ভেতরে* মেরে ফেলো (#2139)।

কেন (মাপা, CI run `48688624477` attempt 1 **ও** 2 — দুবারই):
    `render-heavy-gate-fallback`-এর `timeout-minutes: 15`, কিন্তু
    `config/ci/pr-battery.args`-এ ছিল শুধু `--timeout=90` — সেটি **প্রতি টেস্টের**
    সীমা, session-এর নয়। ১৫৫৪ টেস্টে worst case ~৩৮ ঘণ্টা। ফলে একটি টেস্ট ব্লক
    করলে GitHub ঠিক ৯০০s-এ job কেটে `cancelled` লেখে; pytest কোনোদিন বলে না
    **কোন টেস্টে** আটকেছে, এবং coverage JSON-ও লেখা হয় না — ফলে পরের গেটটি
    "no /tmp/pr-coverage.json — the battery step did not produce coverage" বলে
    মিথ্যা কারণ দেখায় (measure: SIGINT-এও xdist JSON লেখে না)।

এই রানার তিনটি দায়িত্ব নেয় — সবই job-সীমার *আগে*:
    ১. **soft deadline**: বাজেট-থেকে-grace বাদ দিয়ে সময় হলে সন্তান-প্রসেস-গ্রুপে
       `SIGABRT` পাঠায় → pytest-এর faulthandler সব worker-এর সব থ্রেডের
       traceback ডাম্প করে ⇒ লগে আসল আটকে-থাকা টেস্টের নাম থাকে।
    ২. **hard deadline**: বাজেট শেষে `SIGKILL` (প্রসেস-গ্রুপ) — GitHub-এর
       `cancelled` রহস্যময় ৯০০s আর কখনোই প্রথম সংকেত হবে না।
    ৩. **status** ফাইল (`--status-json`, ডিফল্ট `/tmp/pr-battery-status.json`)
       লেখে: outcome = `clean` | `deadline-abort` | `hard-kill`, বাজেট কত ছিল,
       coverage লেখা হলো কি না। coverage-গেট এই ফাইল পড়ে সৎ কারণ দেখায়,
       "coverage নেই" বলে আসল hang লুকায় না।

নকশা: `python -m pytest` সন্তান প্রসেসে চলে, তাই parent-এ `KeyboardInterrupt`/
signal আর `pytest`-এর exit code একে মিশিয়ে দেয় না। বাজেট না দিলে (`0`/অনুপস্থিত)
রানার কিছুই করে না — শুধু pytest চালায় (লোকাল ডিবাগ সহজ থাকে)।

ব্যবহার:
    python scripts/ci/run_pytest_budgeted.py --budget-seconds 480 \
        --status-json /tmp/pr-battery-status.json --coverage-json /tmp/pr-coverage.json \
        -- "@config/ci/pr-battery.args" -n auto --dist worksteal --cov=core ...

৪. **stall** (`--stall-seconds`, #2220): `pytest_progress_beacon` plugin প্রতিটি
   টেস্ট-ইভেন্টে একটা ফাইল ছোঁয়। এতক্ষণ কোনো ইভেন্ট না এলে (প্রতি-টেস্ট
   `--timeout`-এর চেয়ে বেশি — তাই স্বাভাবিক রানে অসম্ভব) বাজেটের বাকি অপেক্ষা না
   করেই ডাম্প + থামায় (outcome `stall-abort`), আর `::error` annotation-এ লেখে কোন
   টেস্ট চলছিল / সব শেষ হয়ে teardown-এ আটকে কি না — job log পড়া না গেলেও কারণ দেখা যায়।

৫. **stall-retry** (`--stall-retries`, #2320 flake): মাপা ~১০% রানে battery এমন
   একটা deadlock-এ ঝুলে যায় যা পুনরায় চালালেই সেরে যায় (#2308/#2320 — re-run দুবারই
   সবুজ)। `stall-abort` হলে বাকি বাজেটের ভেতরে সেশনটি **একবার** পুনরায় চলে
   (`::warning` সহ; attempts status-এ লেখা থাকে)। মোট সময়-সীমা একই থাকে — retry
   পায় শুধু `hard_deadline - ব্যয়িত সময়` (কমপক্ষে ৬০s থাকলে; নাহলে পুরনোই ফল),
   তাই job-ceiling চুক্তি ভাঙে না। পুনরাবৃত্ত stall = সত্যিকারের সমস্যা → লালই থাকে।

Exit codes: pytest-এর নিজের কোড; deadline-এ থামালে 75 (EX_TEMPFAIL — "পরিবেশ,
আসল টেস্ট-ব্যর্থতা নয়"), hard-kill-এ 76।
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import subprocess  # nosec B404 - pytest-কে সন্তান প্রসেস-গ্রুপে চালানোর জন্যই দরকার
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pytest_progress_beacon import ENV_VAR as BEACON_ENV
from pytest_progress_beacon import describe, read_beacon

EXIT_DEADLINE_ABORT = 75  # sysexits.h EX_TEMPFAIL — "Retry later; not a test failure"
EXIT_HARD_KILL = 76  # EX_PROTOCOL — "the process refused to end"
BEACON_PLUGIN = "scripts.ci.pytest_progress_beacon"
MIN_RETRY_BUDGET_SECONDS = 60.0  # বাংলা: এর চেয়ে কম বাজেটে retry-এর অর্থ নেই

DEFAULT_STATUS_JSON = "/tmp/pr-battery-status.json"  # nosec B108 - এই পথটাই coverage-গেট পড়ে; র‍্যাপার ডেটা নয়


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Plan:
    """budget → soft (faulthandler dump) ও hard (kill) সীমা, সেকেন্ডে।"""

    budget: float
    soft: float | None
    hard: float

    @property
    def grace(self) -> float:
        return self.hard - (self.soft or 0.0)


def plan_deadlines(budget_seconds: float) -> Plan:
    """bajget সেকেন্ড থেকে deadline-প্ল্যান।

    বাংলা: grace = বাজেটের ১০%, ১০–৩০s-এর মধ্যে সীমাবদ্ধ। এতটুকু সময়ে
    faulthandler-ডাম্প শেষ হয়ে বাজেটের ভেতরেই SIGKILL-এর পালা আসে; খুব ছোট
    বাজেটে (≤ ১০০s) soft একটা ছোট অংশ পায়, তাই hard-এর আগেই মরে।
    """
    budget = float(budget_seconds)
    if budget <= 0:
        return Plan(budget=0.0, soft=None, hard=0.0)
    grace = min(30.0, max(10.0, budget * 0.10))
    if grace >= budget:
        # অতি-ছোট বাজেট: শুধু hard deadline, soft-এর জন্য জায়গা নেই
        return Plan(budget=budget, soft=None, hard=budget)
    return Plan(budget=budget, soft=budget - grace, hard=budget)


def retry_budget(plan: Plan, elapsed_total: float) -> float | None:
    """বাংলা (#2320 flake): stall-retry-এর বাজেট = মূল plan-এর **বাকি** সময়।

    মোট wall-clock একই hard-deadline-এর ভেতরেই থাকে (job-ceiling চুক্তি অক্ষত);
    কমপক্ষে MIN_RETRY_BUDGET_SECONDS বাকি না থাকলে retry-এর অর্থ নেই (None)।
    """
    remaining = plan.hard - elapsed_total
    return remaining if remaining >= MIN_RETRY_BUDGET_SECONDS else None


def _write_status(path: str, payload: dict) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:  # স্ট্যাটাস লেখা না পারলে ci fails silently — নয়, shout
        print(f"::warning::could not write status file {path}: {exc}", flush=True)


def _send(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass
    except OSError as exc:
        print(f"::warning::could not signal process group {pgid}: {exc}", flush=True)


def _run_one_session(args: argparse.Namespace, plan: Plan, pytest_args: list[str]) -> tuple[str, int | None, dict]:
    """একটি pytest session চালায় + budget/stall মনিটর করে।

    ফেরত: (outcome, exit_code, per-attempt info) — info-তে elapsed_seconds,
    halt_reason, progress/where, max_progress_gap_seconds, coverage_written,
    halted_by (থাকলে)। status JSON-এর চূড়ান্ত লেখা main() সাজায়।
    """
    env = dict(os.environ)
    beacon_path = ""
    if args.stall_seconds > 0:
        beacon_path = args.status_json + ".beacon"
        Path(beacon_path).unlink(missing_ok=True)
        env[BEACON_ENV] = beacon_path

    launcher = [sys.executable, "-m", "pytest", *pytest_args]
    # বাংলা: pytest শেষ হলে ওর exit code শেষ লাইনে — hard-kill-এর পরেও যেন আসল
    # কোড (0/1/2/5) হারিয়ে না যায়; 75/76 শুধু "আমরা থামিয়েছি" বোঝায়।
    code_marker = Path(args.status_json + ".exitcode")
    code_marker.unlink(missing_ok=True)
    shell = f'"{sys.executable}" -m pytest ' + " ".join(
        shlex.quote(a) for a in pytest_args
    ) + f'; echo $? > {shlex.quote(str(code_marker))}'
    proc = subprocess.Popen(  # nosec B603 - sh শুধু exit code রেকর্ড করে; args shlex.quote করা
        ["/bin/sh", "-c", shell] if pytest_args else launcher,
        start_new_session=True,  # নিজের process group → একই সাথে worker-দেরও signal
        env=env,
    )
    pgid = os.getpgid(proc.pid)
    started = time.monotonic()
    soft_sent = False
    halt_reason: str | None = None
    hard_at = plan.hard
    last_progress = started
    beacon_mtime: int | None = None
    max_gap = 0.0  # বাংলা: সবচেয়ে লম্বা নীরবতা — stall-সীমা ক্যালিব্রেট করার মাপ
    outcome = "clean"
    exit_code: int | None = None
    halted_by: str | None = None

    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                exit_code = rc
                break
            now = time.monotonic()
            elapsed = now - started
            if beacon_path:
                try:
                    mtime: int | None = os.stat(beacon_path).st_mtime_ns
                except OSError:
                    mtime = None
                if mtime != beacon_mtime:
                    max_gap = max(max_gap, now - last_progress)
                    beacon_mtime, last_progress = mtime, now
            over_budget = plan.soft is not None and elapsed >= plan.soft
            stalled = args.stall_seconds > 0 and now - last_progress >= args.stall_seconds
            if not soft_sent and (over_budget or stalled):
                soft_sent = True
                halt_reason = "deadline" if over_budget else "stall"
                where = describe(read_beacon(beacon_path)) if beacon_path else "(no progress beacon)"
                if halt_reason == "stall":
                    # বাংলা: ডাম্পের পর শুধু grace — বাকি বাজেট আর পোড়াই না
                    hard_at = min(plan.hard, elapsed + plan.grace)
                    print(
                        f"\n::error title=Battery stalled::budget-guard: {now - last_progress:.0f}s ধরে "
                        f"কোনো টেস্ট-অগ্রগতি নেই (elapsed {elapsed:.0f}s, stall-সীমা "
                        f"{args.stall_seconds:.0f}s) — faulthandler ডাম্প নিয়ে থামাচ্ছি। {where}",
                        flush=True,
                    )
                else:
                    print(
                        f"\n::error title=Battery over budget::budget-guard: {elapsed:.0f}s এ সেশন "
                        f"এখনো শেষ নয় (স্বাভাবিক রান ৯১–২২৫s) — faulthandler ডাম্প নিচ্ছি; "
                        f"নিচের traceback-এ যে টেস্ট দেখা যাবে সেটাই অপরাধী। {where}",
                        flush=True,
                    )
                _send(pgid, signal.SIGABRT)
            if elapsed >= hard_at:
                outcome = "hard-kill" if soft_sent else "deadline-abort"
                # বাংলা: hard deadline = pytest নিজে শেষ হতে পারেনি (দুর্বল assertion
                # নয়), তাই exit code 75/76-ই রাখি — ১ হলে ল্যান্ডিং-লজিক একে
                # "কোড ভাঙা" ভেবে ভুল কাজ করত।
                halted_by = "hard-kill" if soft_sent else "deadline-abort"
                outcome = halted_by
                exit_code = EXIT_HARD_KILL if soft_sent else EXIT_DEADLINE_ABORT
                print(
                    f"\n::error::budget-guard: {elapsed:.0f}s সমাপ্ত — pytest এখনো "
                    f"শেষ হয়নি, প্রসেস-গ্রুপ SIGKILL করছি। GitHub-এর "
                    f"job-timeout আর প্রথম সংকেত নয় (আসল কারণ উপরে ডাম্প করা)।",
                    flush=True,
                )
                _send(pgid, signal.SIGKILL)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                break
            time.sleep(0.25)
    except KeyboardInterrupt:
        # মানুষের Ctrl-C: সন্তানকেও থামাই, তারপর pytest-এর কনভেনশনেই থাকি
        _send(pgid, signal.SIGINT)
        raise

    elapsed_total = time.monotonic() - started
    # বাংলা: sh লিখিত আসল pytest-কোড (থাকলে) hard-kill-এর চেয়ে বেশি সত্য বলে।
    observed: int | None = None
    if code_marker.is_file():
        try:
            observed = int(code_marker.read_text().strip())
        except (OSError, ValueError):
            observed = None
        finally:
            code_marker.unlink(missing_ok=True)
    if observed is not None:
        # বাংলা: sh লিখিত কোড থাকলে সেটাই সত্য (hard-kill-এর রেসেও — halted_by রেকর্ড থাকে)।
        exit_code = observed
        outcome = "clean"
    if exit_code is not None and exit_code < 0:
        # signal-এ মৃত্যু (যেমন আমাদেরই পাঠানো SIGABRT): pytest-কোডে রূপান্তর
        outcome = "stall-abort" if halt_reason == "stall" else "deadline-abort"
        exit_code = EXIT_DEADLINE_ABORT
    if exit_code is not None and exit_code not in (EXIT_DEADLINE_ABORT, EXIT_HARD_KILL):
        # বাংলা: pytest নিজে শেষ করেছে → সৎ (সবুজ বা লাল) ফল। আমরা থামিয়েছি
        # (soft deadline-এর ABRT বা hard kill) হলে outcome ইতিমধ্যেই deadline-*
        # অবস্থানে; সেটিকেই সম্মান করি, নাহলে "clean" লেখা মিথ্যা হবে।
        outcome = "clean"

    info: dict = {
        "elapsed_seconds": round(elapsed_total, 1),
        "halt_reason": halt_reason,
    }
    if halted_by:
        info["halted_by"] = halted_by
    if beacon_path:
        info["max_progress_gap_seconds"] = round(max(max_gap, time.monotonic() - last_progress), 1)
        progress = read_beacon(beacon_path)
        info["progress"] = progress
        if halt_reason:
            info["where"] = describe(progress)
    if args.coverage_json:
        info["coverage_written"] = Path(args.coverage_json).is_file()
    return outcome, exit_code, info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--budget-seconds",
        type=float,
        default=0.0,
        help="wall-clock বাজেট; 0 = কোনো deadline নয় (প্লেন pytest-এর মতো)",
    )
    parser.add_argument("--status-json", default=DEFAULT_STATUS_JSON)
    parser.add_argument(
        "--coverage-json",
        default="",
        help="এই ফাইল থাকা উচিত; অনুপস্থিত হলে status-এ coverage_written=false",
    )
    parser.add_argument(
        "--stall-seconds",
        type=float,
        default=0.0,
        help="এতক্ষণ কোনো টেস্ট-অগ্রগতি না হলে বাজেটের অপেক্ষা ছাড়াই ডাম্প+থামাও; "
        "0 = বন্ধ। প্রতি-টেস্ট --timeout-এর চেয়ে বড় হতে হবে (#2220)",
    )
    parser.add_argument(
        "--stall-retries",
        type=int,
        default=1,
        help="stall-abort হলে বাকি বাজেটে সেশন কতবার পুনরায় চালাবে (ডিফল্ট 1; "
        "0 = পুরনো আচরণ)। deadline/hard-kill-এ retry হয় না (#2320 flake)",
    )
    parser.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="`--` এর পরের সব pytest আর্গুমেন্ট অপরিবর্তিত পাস হয়",
    )
    args = parser.parse_args(argv)
    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]

    plan = plan_deadlines(args.budget_seconds)
    status: dict = {
        "schema": 1,
        "started_at": _now(),
        "budget_seconds": plan.budget,
        "soft_deadline_seconds": plan.soft,
        "hard_deadline_seconds": plan.hard,
        "outcome": "clean",
        "pytest_exit": None,
        "coverage_json": args.coverage_json or None,
        "coverage_written": None,
        "stall_seconds": args.stall_seconds or None,
        "stall_retries": int(args.stall_retries),
    }

    if plan.budget <= 0:
        # deadline ছাড়া — একেবারে সাধারণ pytest (লোকাল ব্যবহার, অন্য job)
        status["command"] = [sys.executable, "-m", "pytest", *pytest_args]
        return subprocess.call(  # nosec B603 - argv-তালিকা, shell নেই
            [sys.executable, "-m", "pytest", *pytest_args])

    print(
        f"budget-guard: wall-clock {plan.budget:.0f}s · faulthandler dump @ "
        f"{plan.soft if plan.soft is not None else -1:.0f}s · SIGKILL @ {plan.hard:.0f}s "
        f"(per-test --timeout=90 এই সীমার বিকল্প নয়)",
        flush=True,
    )

    # বাংলা (#2220): stall-detector — beacon-plugin প্রতিটি টেস্ট-ইভেন্টে একটা ফাইল
    # ছোঁয়; mtime না বদলালে অগ্রগতি থেমে আছে। প্রতি-টেস্ট --timeout (thread method)
    # কাজ করলে worker নিজেই মরে আর ইভেন্ট আসে, তাই timeout-এর চেয়ে লম্বা নীরবতা
    # = এমন hang যা pytest-timeout ধরতে পারেনি (GIL-আটকা C কল, teardown/worker-exit)।
    if args.stall_seconds > 0:
        pytest_args = ["-p", BEACON_PLUGIN, *pytest_args]
    status["command"] = [sys.executable, "-m", "pytest", *pytest_args]

    # বাংলা (#2320 flake): stall-abort হলে বাকি বাজেটে একবার retry — মাপা ~১০% রানের
    # এক-অপেক্ষ deadlock re-run-এই সেরে যায় (#2308/#2320)। পুনরাবৃত্তি হলে লালই।
    attempts: list[dict] = []
    total_attempts = 1 + max(0, int(args.stall_retries))
    started_all = time.monotonic()
    attempt_plan = plan
    while True:
        attempt_no = len(attempts) + 1
        outcome, exit_code, info = _run_one_session(args, attempt_plan, pytest_args)
        info = {"attempt": attempt_no, "outcome": outcome, "pytest_exit": exit_code, **info}
        attempts.append(info)
        if outcome != "stall-abort" or attempt_no >= total_attempts:
            break
        remaining = retry_budget(plan, time.monotonic() - started_all)
        if remaining is None:
            break  # বাংলা: retry-এর জন্য যথেষ্ট বাজেট নেই — পুরনোই ফল যথেষ্ট সৎ
        print(
            f"::warning title=Battery stall retry::attempt {attempt_no}/{total_attempts} "
            f"stall-abort ({info.get('where', '')}) — বাকি {remaining:.0f}s বাজেটে "
            f"পুনরায় চালাচ্ছি (একবারের deadlock; পুনরাবৃত্ত হলেই সত্যিকারের ব্যর্থতা)।",
            flush=True,
        )
        attempt_plan = plan_deadlines(remaining)

    last = attempts[-1]
    outcome = last["outcome"]
    exit_code = last["pytest_exit"]
    status.update(
        {
            "outcome": outcome,
            "pytest_exit": exit_code,
            "elapsed_seconds": round(time.monotonic() - started_all, 1),
            "finished_at": _now(),
            "halt_reason": last.get("halt_reason"),
            "attempts": attempts,
            "retried_after_stall": len(attempts) > 1,
        }
    )
    if "halted_by" in last:
        status["halted_by"] = last["halted_by"]
    if "max_progress_gap_seconds" in last:
        status["max_progress_gap_seconds"] = last["max_progress_gap_seconds"]
    if "progress" in last:
        status["progress"] = last["progress"]
    if "where" in last:
        status["where"] = last["where"]
    if args.coverage_json:
        status["coverage_written"] = Path(args.coverage_json).is_file()
    _write_status(args.status_json, status)

    if outcome != "clean":
        print(
            f"\nbudget-guard: outcome={outcome} elapsed={status['elapsed_seconds']:.0f}s "
            f"exit={exit_code} status={args.status_json}"
            + (f" · {status['where']}" if status.get("where") else "")
            + (f" · attempts={len(attempts)}" if len(attempts) > 1 else ""),
            flush=True,
        )
    return int(exit_code if exit_code is not None else EXIT_HARD_KILL)


if __name__ == "__main__":
    sys.exit(main())
