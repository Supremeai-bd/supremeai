"""Write Tiny Brain Stage-2 compare & Colab training reports to Supabase.

বাংলা মন্তব্য (Phase 1B): brain-dataset-refresh.yml-এর compare ও colab-run
জবের আউটপুট JSON পড়ে Supabase (`stage2_compare_reports` / `brain_training_runs`)
টেবিলে সেভ করে। সিক্রেট না থাকলে নীরবে skip করে (advisory — আর্টিফ্যাক্ট অক্ষত)।
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path
from typing import Any


def _post_row(table: str, row: dict[str, Any]) -> bool:
    url_base = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    # Plan Phase 2: public brain pipeline uses the insert-only writer key
    # (BRAIN_REPORT_WRITER_KEY) — never the service-role key outside core.
    # বাংলা (2027-01-01): সংকীর্ণ writer key-কে অগ্রাধিকার — আগে service-role আগে পড়া হত,
    # কিন্তু মন্তব্যের নীতির বিপরীতে কোনো (stale) org-level SUPABASE_SERVICE_ROLE_KEY
    # থাকলে সেটাই বেছে নিত (public run #53013218753 → 401, compare report হারায়)।
    # Insert-only key থাকলে সেটাই ব্যবহার; না থাকলে core-এর service-role fallback।
    key = (os.getenv("BRAIN_REPORT_WRITER_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not (url_base and key):
        print(f"[brain_report_writer] skipped {table}: SUPABASE_URL/KEY not set")
        return False
    req = urllib.request.Request(
        f"{url_base}/rest/v1/{table}",
        data=json.dumps(row).encode("utf-8"),
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:  # advisory: টেবিল অনুপস্থিত/network — traceback নয়, skip
        print(f"[brain_report_writer] skipped {table}: {type(exc).__name__}: {exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["compare", "colab"], required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--run-id", default=os.getenv("GITHUB_RUN_ID", "local"))
    parser.add_argument("--commit-sha", default=os.getenv("GITHUB_SHA", ""))
    parser.add_argument("--target", default="colab-t4")
    parser.add_argument("--mode", default="smoke")
    args = parser.parse_args(argv)

    if not args.input.is_file():
        print(f"[brain_report_writer] input missing: {args.input}")
        return 0
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[brain_report_writer] input unreadable: {exc}")
        return 0

    if args.kind == "compare":
        row = {
            "run_id": args.run_id,
            "commit_sha": args.commit_sha or None,
            "runner_target": args.target,
            "cases_n": int(data.get("cases_n") or 0),
            "models": data.get("models") or {},
        }
        ok = _post_row("stage2_compare_reports", row)
    else:
        row = {
            "run_id": args.run_id,
            "commit_sha": args.commit_sha or None,
            "spec_requested": str(data.get("spec_requested") or args.target),
            "colab_mode": args.mode,
            "ok": bool(data.get("ok")),
            "runtime_name": data.get("runtime"),
            "payload": data.get("output") or {},
        }
        ok = _post_row("brain_training_runs", row)

    print(f"[brain_report_writer] kind={args.kind} persisted={ok}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
