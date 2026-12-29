#!/usr/bin/env python3
"""SLE (Standard Linux Equivalent) ledger/receipt for GitHub Actions jobs.

বাংলা: প্রতি job attempt আলাদাভাবে গণনা (rerun double-count বাদ নয় — rerun আলাদা attempt)।
 executed = started_at আছে এবং conclusion != skipped। observed_seconds = completed-started।
 billing minutes = ceil(seconds/60), executed হলে minimum 1 minute। Public/self-hosted = 0 SLE।
 unknown SKU fail-closed (None -> treated as unclassified; caller decides).

Usage:
  python3 ops/ci/sle_ledger.py --jobs jobs.json --repo-visibility private
  python3 ops/ci/sle_ledger.py --run-json run.json --jobs-json jobs.json
"""
from __future__ import annotations

import argparse
import json
import math
from decimal import Decimal
from typing import Any

LINUX_RATE = Decimal("0.006")
RATE = {
    "actions_linux_slim": Decimal("0.002"),
    "actions_linux": Decimal("0.006"),
    "actions_linux_arm": Decimal("0.005"),
    "actions_windows": Decimal("0.010"),
    "actions_windows_arm": Decimal("0.010"),
    "actions_macos": Decimal("0.062"),
}

# Best-effort label inference (GitHub API does not always expose SKU directly).
_LABEL_SKU = [
    (("ubuntu-slim",), "actions_linux_slim"),
    (("ubuntu-24.04-arm", "ubuntu-22.04-arm", "ubuntu-arm"), "actions_linux_arm"),
    (("ubuntu", "linux"), "actions_linux"),
    (("windows-11-arm", "windows-arm"), "actions_windows_arm"),
    (("windows",), "actions_windows"),
    (("macos",), "actions_macos"),
]


def sku_for_labels(labels: list[str] | tuple[str, ...] | None) -> str | None:
    lowered = [str(x).lower() for x in (labels or [])]
    for needles, sku in _LABEL_SKU:
        if any(any(n in label for n in needles) for label in lowered):
            # self-hosted labels may coexist; caller must check self_hosted first.
            return sku
    return None


def is_self_hosted(labels: list[str] | tuple[str, ...] | None) -> bool:
    lowered = {str(x).lower() for x in (labels or [])}
    return "self-hosted" in lowered


def parse_ts(ts: str | None) -> float | None:
    if not ts:
        return None
    # ISO8601 Z timestamps from GitHub API.
    from datetime import datetime

    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def job_receipt(job: dict[str, Any], *, repo_visibility: str = "private") -> dict[str, Any]:
    labels = job.get("labels") or []
    self_hosted = is_self_hosted(labels)
    sku = sku_for_labels(labels)
    started = parse_ts(job.get("started_at"))
    completed = parse_ts(job.get("completed_at"))
    conclusion = str(job.get("conclusion") or "")
    status = str(job.get("status") or "")
    executed = bool(started is not None and conclusion != "skipped")
    observed_seconds: float | None = None
    if started is not None and completed is not None:
        observed_seconds = max(0.0, completed - started)
    billable_minutes = 0
    if executed:
        secs = observed_seconds or 0.0
        billable_minutes = max(1, int(math.ceil(secs / 60.0))) if secs > 0 else 1
    public = str(repo_visibility).lower() == "public"
    sle = Decimal("0")
    usd = Decimal("0")
    rate = None
    unclassified = False
    if not public and not self_hosted and executed:
        rate = RATE.get(sku or "")
        if rate is None:
            unclassified = True
        else:
            sle = (Decimal(billable_minutes) * rate / LINUX_RATE)
            usd = Decimal(billable_minutes) * rate
    return {
        "id": job.get("id"),
        "name": job.get("name"),
        "status": status,
        "conclusion": conclusion,
        "labels": labels,
        "self_hosted": self_hosted,
        "sku": sku,
        "executed": executed,
        "observed_seconds": observed_seconds,
        "billable_minutes": billable_minutes,
        "sle": float(sle),
        "compute_usd": float(usd),
        "unclassified_private_hosted": unclassified,
    }


def summarize(jobs: list[dict[str, Any]], *, repo_visibility: str = "private", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    receipts = [job_receipt(j, repo_visibility=repo_visibility) for j in jobs]
    out: dict[str, Any] = {
        "repo_visibility": repo_visibility,
        "job_count": len(receipts),
        "executed_jobs": sum(1 for r in receipts if r["executed"]),
        "observed_seconds_total": sum((r["observed_seconds"] or 0.0) for r in receipts),
        "billable_minutes_total": sum(r["billable_minutes"] for r in receipts),
        "sle_total": sum(r["sle"] for r in receipts),
        "compute_usd_total": sum(r["compute_usd"] for r in receipts),
        "unclassified_jobs": [r["name"] for r in receipts if r["unclassified_private_hosted"]],
        "jobs": receipts,
    }
    if meta:
        out["meta"] = {k: v for k, v in meta.items() if v not in (None, "")}
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs-json", help="Path to JSON file containing jobs array or {jobs:[...]}.")
    p.add_argument("--repo-visibility", default="private", choices=["private", "public"])
    p.add_argument("--out", help="Optional output JSON path.")
    p.add_argument("--run-id", default="")
    p.add_argument("--run-attempt", default="")
    p.add_argument("--pr-number", default="")
    p.add_argument("--is-pr", default="")
    p.add_argument("--queue-eligible", default="")
    p.add_argument("--head-sha", default="")
    p.add_argument("--json", action="store_true",
                   help="uniform agent contract (output is always JSON; error-ও JSON)")
    args = p.parse_args(argv)
    raw = json.load(open(args.jobs_json, encoding="utf-8"))
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw
    if not isinstance(jobs, list):
        raise SystemExit("jobs-json must be a JSON array or an object with 'jobs'")
    meta = {
        "run_id": args.run_id,
        "run_attempt": args.run_attempt,
        "pr_number": args.pr_number,
        "is_pr": args.is_pr,
        "queue_eligible": args.queue_eligible,
        "head_sha": args.head_sha,
    }
    report = summarize(jobs, repo_visibility=args.repo_visibility, meta=meta)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
