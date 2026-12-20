#!/usr/bin/env python3
"""Actions run/job JSON-এর offline timing baseline (#1760)।

Usage: python scripts/ci/analyze_pipeline_timing.py --input INPUT.json
Input: {"schema": "pipeline-timing-input/1", "runs": [run metadata +
        "jobs": attempt-scoped GitHub jobs, "jobs_complete": pagination proof]}.
Raw metadata ignored .cache-এ থাকে; collector transport/auth এই pure tool-এর বাইরে।
কোনো workflow, network, log, secret, label বা merge policy পরিবর্তন করে না।
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

JOB_PREFIXES = {
    "governance": "Tier 1: Scoped governance",
    "fast": "Tier 1: Fast Safety Gate",
    "runtime": "Tier 1: Runtime Readiness",
    "cancel": "Fail-Fast: Cancel Run",
}
NON_EXECUTED = {"skipped"}


def timestamp(value):
    """বাংলা মন্তব্য: missing/invalid সময় শূন্য নয়; timezone-ও আবশ্যক।"""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def seconds(start, end):
    start, end = timestamp(start), timestamp(end)
    if start is None or end is None or end < start:
        return None
    return (end - start).total_seconds()


def interval(job):
    if job.get("conclusion") in NON_EXECUTED or job.get("status") != "completed":
        return None
    start, end = job.get("started_at"), job.get("completed_at")
    return (
        (timestamp(start), timestamp(end)) if seconds(start, end) is not None else None
    )


def summarize_run(run):
    jobs = run.get("jobs", [])
    complete = run.get("jobs_complete") is True
    known = [span for job in jobs if (span := interval(job)) is not None]
    executed = [j for j in jobs if j.get("conclusion") not in NON_EXECUTED]
    # বাংলা মন্তব্য: partial job list-এর মোট runtime-কে পূর্ণ মাপ বলা যাবে না।
    timing_complete = (
        complete and run.get("status") == "completed" and len(known) == len(executed)
    )
    first = min((s for s, _ in known), default=None)
    last = max((e for _, e in known), default=None)
    active_span = (
        (last - first).total_seconds() if first and last and timing_complete else None
    )
    role_jobs = {}
    for role, prefix in JOB_PREFIXES.items():
        matches = [j for j in jobs if j.get("name", "").startswith(prefix)]
        # বাংলা মন্তব্য: duplicate নাম/নতুন matrix হলে অনুমান নয়।
        role_jobs[role] = matches[0] if len(matches) == 1 else None
    gov = role_jobs["governance"]
    prerequisites = [role_jobs["fast"], role_jobs["runtime"]]
    ready = None
    if complete and all(
        j and j.get("conclusion") == "success" and interval(j) for j in prerequisites
    ):
        ready = max(interval(j)[1] for j in prerequisites)
    gov_end = interval(gov)[1] if gov and interval(gov) else None
    delay = max(0.0, (gov_end - ready).total_seconds()) if ready and gov_end else None
    failures = [
        {"name": s.get("name"), "conclusion": s.get("conclusion")}
        for s in (gov or {}).get("steps", [])
        if s.get("conclusion") == "failure"
    ]
    cancel = role_jobs["cancel"]
    cancel_start = (
        timestamp((cancel or {}).get("started_at"))
        if cancel and interval(cancel)
        else None
    )
    cancel_end = (
        timestamp((cancel or {}).get("completed_at"))
        if cancel and interval(cancel)
        else None
    )
    failed_ends = [
        span[1]
        for j in jobs
        if j.get("name", "").startswith("Tier 1:")
        and j.get("conclusion") == "failure"
        and (span := interval(j))
    ]
    first_failure = min(failed_ends, default=None)
    # বাংলা মন্তব্য: canceller job শেষ হওয়া actual heavy-stop acknowledgement নয়।
    cancellation = {
        "first_tier1_failure_to_cancel_start_s": seconds(
            first_failure.isoformat(), cancel_start.isoformat()
        )
        if first_failure and cancel_start
        else None,
        "first_tier1_failure_to_cancel_job_end_s": seconds(
            first_failure.isoformat(), cancel_end.isoformat()
        )
        if first_failure and cancel_end
        else None,
    }
    events = [(start, 1) for start, _ in known] + [(end, -1) for _, end in known]
    concurrent = peak = 0
    for _, change in sorted(events):
        concurrent += change
        peak = max(peak, concurrent)
    heavy = [
        j for j in jobs if j.get("name", "").startswith("Tier 2: Heavy Test Battery")
    ]
    # বাংলা মন্তব্য: verdict-এর গতি নয়, বর্তমান run-এ যতটুকু overlap সম্ভব ছিল তার window।
    tower_steps = [
        step
        for step in (gov or {}).get("steps", [])
        if "Build and verify Tower tool contracts" in step.get("name", "")
    ]
    tower_conclusion = (
        tower_steps[0].get("conclusion") if len(tower_steps) == 1 else None
    )
    success_window = delay if gov and gov.get("conclusion") == "success" else None
    failure_window = delay if gov and gov.get("conclusion") == "failure" else None
    return {
        "run_id": run.get("id"),
        "attempt": run.get("run_attempt", 1),
        "head_sha": run.get("head_sha"),
        "event": run.get("event"),
        "conclusion": run.get("conclusion"),
        "jobs_complete": complete,
        "collection_error": run.get("collection_error"),
        # বাংলা মন্তব্য: rerun-এ creation→start আগের attempt-ও ধরে; queue delay নয়।
        "initial_wait_s": seconds(run.get("created_at"), run.get("run_started_at"))
        if run.get("run_attempt", 1) == 1
        else None,
        "active_span_s": active_span,
        "runner_execution_s": sum((e - s).total_seconds() for s, e in known)
        if timing_complete
        else None,
        "peak_active_jobs": peak if timing_complete else None,
        "job_counts": dict(
            Counter(j.get("conclusion") or j.get("status", "unknown") for j in jobs)
        ),
        "timing_complete": timing_complete,
        "governance_conclusion": (gov or {}).get("conclusion"),
        "governance_duration_s": seconds(gov.get("started_at"), gov.get("completed_at"))
        if gov and interval(gov)
        else None,
        "governance_steps": [
            {
                "name": step.get("name"),
                "conclusion": step.get("conclusion"),
                "duration_s": seconds(step.get("started_at"), step.get("completed_at"))
                if step.get("conclusion") not in {None, "skipped"}
                else None,
            }
            for step in (gov or {}).get("steps", [])
        ],
        "governance_failed_steps": failures,
        "successful_governance_overlap_window_s": success_window,
        "failed_governance_after_prereqs_s": failure_window,
        "heavy_jobs": [
            {
                "name": j.get("name"),
                "conclusion": j.get("conclusion"),
                "duration_s": seconds(j.get("started_at"), j.get("completed_at"))
                if interval(j)
                else None,
            }
            for j in heavy
        ],
        "tower_contract_tests_executed": tower_conclusion != "skipped"
        if tower_conclusion is not None
        else None,
        **cancellation,
    }


def analyze(dataset):
    if (
        not isinstance(dataset, dict)
        or dataset.get("schema") != "pipeline-timing-input/1"
        or not isinstance(dataset.get("runs"), list)
    ):
        raise ValueError("expected pipeline-timing-input/1 with runs list")
    runs = [summarize_run(r) for r in dataset["runs"]]
    # বাংলা মন্তব্য: rerun একই independent sample নয়; প্রতিটি attempt আলাদা থাকে।
    seen = Counter(r["run_id"] for r in runs)
    attempts = Counter((r["run_id"], r["attempt"]) for r in runs)
    if any(n > 1 for n in attempts.values()):
        raise ValueError("duplicate run/attempt input")
    eligible = [
        r
        for r in runs
        if r["event"] == "pull_request"
        and r["jobs_complete"]
        and r["governance_conclusion"] in {"success", "failure"}
    ]
    success_windows = [
        r["successful_governance_overlap_window_s"]
        for r in eligible
        if r["successful_governance_overlap_window_s"] is not None
    ]
    return {
        "schema": "pipeline-timing-report/1",
        "collection": dataset.get("collection", {}),
        "runs": runs,
        "summary": {
            "sampled_runs": len(runs),
            "timing_complete_runs": sum(r["timing_complete"] for r in runs),
            "sampled_run_ids": len(seen),
            "rerun_attempts": sum(r["attempt"] > 1 for r in runs),
            "run_ids_with_multiple_attempts": [i for i, n in seen.items() if n > 1],
            "pr_governance_observed": len(eligible),
            "pr_governance_failed": sum(
                r["governance_conclusion"] == "failure" for r in eligible
            ),
            "successful_pr_overlap_windows_observed": len(success_windows),
            "successful_pr_overlap_window_median_s": statistics.median(success_windows)
            if success_windows
            else None,
        },
        "pr_overlap_by_tower_execution": {
            label: {
                "observations": len(values),
                "median_s": statistics.median(values) if values else None,
            }
            for label, values in (
                (
                    label,
                    [
                        r["successful_governance_overlap_window_s"]
                        for r in eligible
                        if r["tower_contract_tests_executed"] == enabled
                        and r["successful_governance_overlap_window_s"] is not None
                    ],
                )
                for label, enabled in (
                    ("tower_executed", True),
                    ("tower_not_executed", False),
                    ("tower_unknown", None),
                )
            )
        },
        "limitations": [
            "Convenience sample; reruns and changed scopes are not independent or workload-matched.",
            "Latest-attempt-only sampling can hide failures; inspect collection coverage and prior attempts.",
            "Execution seconds are not billed minutes; provisioning and billing rounding are excluded.",
            "Overlap windows are not predicted end-to-end savings or wasted compute; no DAG simulation is performed.",
            "Cancelled/skipped/missing governance is not a success or failure observation.",
            "Cancel-job timestamps do not prove actual heavy cancellation latency.",
            "Initial wait does not establish organization quota, concurrency saturation, or runner availability.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.input.read_text())
        report = analyze(data)
        print(json.dumps(report, indent=2))
    except (
        ValueError,
        OSError,
        RuntimeError,
        KeyError,
        TypeError,
    ):
        parser.exit(
            2, "Timing input/collection failed; no complete baseline claimed.\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
