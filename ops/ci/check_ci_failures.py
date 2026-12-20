#!/usr/bin/env python3
"""Check CI failures — #2928 থেকে single-funnel thin wrapper.

# বাংলা মন্তব্য: আগের সংস্করণের ৩টি মারাত্মক বাগ ছিল —
#   ১) GITHUB_TOKEN পড়ত কিন্তু workflow GH_TOKEN দেয় → খালি token → 401 → issue কখনোই জন্মাত না
#   ২) শুধু main-branch স্ক্যান → PR-branch ব্যর্থতা (যেমন PR #2926) চিরকাল অদৃশ্য
#   ৩) প্রতি-ব্যর্থতায় ছড়ানো issue → কোনো গ্রুপিং নেই
# এখন সব লজিক `pipeline_failure_register.py`-এ (একক-ফানেল) — এই ফাইল শুধু
# পুরনো কল-সাইটের (continuous_agent_loop-এর scheduled ci_failure_check)
# সামঞ্জস্যের জন্য দাঁড়িয়ে আছে। --warn-only হলো local hook-এর read-only advisory;
# এই mode কোনো register scan/issue mutation চালায় না।
"""
from __future__ import annotations

import sys
import json
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import time
from urllib.parse import quote
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pipeline_failure_register as pfr


def warning_client(seconds: float = 5):
    # বাংলা মন্তব্য (#1498): শুধু GET; পুরো hook-এর shared deadline, raw stderr
    # কখনো output নয়। Legacy pfr.scan hook-এ নিষিদ্ধ — সেটি issue লিখতে পারে।
    deadline = time.monotonic() + seconds

    def get(endpoint: str):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("warning deadline")
        result = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["gh", "api", "--method", "GET", endpoint],
            capture_output=True, text=True, check=True, timeout=remaining,
        )
        return json.loads(result.stdout)

    return get


def pipeline_warnings(repo: str, branches: list[str], get) -> list[dict]:
    failures = {"failure", "timed_out", "startup_failure"}
    rows: list[dict] = []
    detail_budget = 3
    for branch in dict.fromkeys(branches):
        scope = {"repo": repo, "branch": branch}
        try:
            head = get(f"repos/{repo}/commits/{quote(branch, safe='')}")["sha"]
            if not isinstance(head, str) or not re.fullmatch(r"[a-fA-F0-9]{40,64}", head):
                raise ValueError("invalid head")
            runs = get(f"repos/{repo}/actions/runs?branch={quote(branch, safe='')}&per_page=30")["workflow_runs"]
            if not isinstance(runs, list):
                raise ValueError("invalid runs")
            # বাংলা: latest attempt/workflow/event-ই authority; healed বা পুরনো
            # tip-এর লাল রানকে বর্তমান branch failure বলা যাবে না। Window bounded।
            latest = {}
            for run in sorted(runs, key=lambda r: (int(r["id"]), int(r.get("run_attempt", 1))), reverse=True):
                if run.get("head_sha") == head and run.get("head_branch") == branch:
                    latest.setdefault((run["workflow_id"], run["event"]), run)
            if not latest:
                rows.append({"status": "unknown", **scope, "reason": "no_current_tip_runs_in_window"})
                continue
        except Exception:
            # বাংলা: missing gh/auth/offline/rate-limit কখনো green বা blocking নয়।
            rows.append({"status": "unknown", **scope, "reason": "github_unavailable"})
            continue
        failed = [r for r in latest.values()
                  if r.get("status") == "completed" and r.get("conclusion") in failures]
        for run in failed:
            row = {"status": "failure", **scope, "head_sha": head,
                   "run_id": run["id"], "conclusion": run["conclusion"],
                   "job_name": None, "failed_step": None,
                   "url": f"https://github.com/{repo}/actions/runs/{int(run['id'])}"}
            if detail_budget <= 0:
                rows.append({**row, "details": "budget_limited"})
                continue
            detail_budget -= 1
            try:
                data = get(f"repos/{repo}/actions/runs/{int(run['id'])}/jobs?per_page=100")
                jobs = [j for j in data["jobs"] if j.get("conclusion") in failures]
                if not jobs:
                    rows.append({**row, "details": "no_failed_jobs_returned"})
                for job in jobs[:10]:
                    steps = [s for s in job.get("steps", []) if s.get("conclusion") in failures]
                    rows.append({**row, "job_name": str(job.get("name", ""))[:160],
                                 "failed_step": str(steps[0].get("name", ""))[:160] if steps else None,
                                 "details": "bounded", "details_truncated":
                                 data.get("total_count", 0) > 100 or len(jobs) > 10})
            except Exception:
                rows.append({**row, "details": "unavailable"})
        rows.append({"status": "observed", **scope, "head_sha": head,
                     "failures": len(failed), "window": "latest_30_runs",
                     "pending": sum(r.get("conclusion") is None for r in latest.values())})
    return rows


def warn_only() -> int:
    # বাংলা: এক JSON/লাইন; hook advisory-র জন্য আলাদা API/token/cache/CI job নয়।
    try:
        branches = ["main"]
        current = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True, text=True, timeout=1,
        )
        if current.returncode == 0 and current.stdout.strip() != "main":
            branches.insert(0, current.stdout.strip())
        repo = pfr.REPO
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise ValueError("invalid repo")
        rows = pipeline_warnings(repo, branches, warning_client())
    except Exception:
        rows = [{"status": "unknown", "reason": "warning_unavailable"}]
    for row in rows:
        print("PIPELINE_WARNING " + json.dumps(row, ensure_ascii=False))
    return 0


def main() -> int:
    if "--warn-only" in sys.argv:
        return warn_only()
    # বাংলা মন্তব্য: --dry-run পাস-থ্রু; exit-0 = বুককিপিং সফল (ব্যর্থতা-নিজেই নয়)।
    dry_run = "--dry-run" in sys.argv
    summary = pfr.scan(dry_run=dry_run)
    print(f"✅ register updated: {summary.get('register')} "
          f"(active={summary.get('active')}, healed={summary.get('healed')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
