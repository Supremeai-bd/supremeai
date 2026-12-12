#!/usr/bin/env python3
"""CI failure triage right after a red PR run (#2220 phase 2).

বাংলা মন্তব্য — প্রবাহ (pr-queue-controller.yml → `triage-failed-run`, workflow_run completed=failure, attempt 1):
  ১. লাল job-গুলোর annotation + job log (ci_failure_evidence) পড়া — শুধু পড়া, PR-কোড চলে না।
  ২. বাছাই:
     - **infra** (runner বন্ধ, network/5xx, rate limit, disk …; `bounded_pr_recovery.INFRA_PATTERNS`) আর কোনো
       টেস্ট-ফেল নেই → একবার `gh run rerun --failed` — একই `bounded-ci-rerun:<sha>:N` marker, তাই main-push-এর
       bounded recovery আর দ্বিতীয়বার চালায় না (per-SHA সীমা ১)।
     - **কোড** (টেস্ট/guard লাল) → rerun নয় (একই SHA আবার লাল হতো); বাংলা সারাংশ-মন্তব্য — কোন job, কোন
       টেস্ট, মূল error লাইন। এরপর স্তর ২/৩ (deterministic fixer / bounded_ai_fixer — এখন log-প্রমাণসহ)।
     - শুধু gate/aggregator job লাল (আসল কারণ upstream) → কিছু নয়।
  কখনো merge/label/approve নয়; সব ব্যর্থতা fail-open (triage advisory)।
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess  # nosec B404 - static list-argv gh invocation only
from typing import Any

import ci_failure_evidence as evidence  # বাংলা: script-mode sibling import
from bounded_pr_recovery import INFRA_PATTERNS, parse_rerun_count

MARKER = "<!-- ci-failure-triage -->"
#: বাংলা: aggregator/রিপোর্টার — নিজেরা কারণ নয়, upstream লালের প্রতিফলন।
AGGREGATE_JOBS = ("PR Verification", "PR Landing Decision", "Rank-1 Landing Gate", "Sync queue:needs-fix",
                  "Pipeline warning", "Cancel ")
MAX_JOBS = 4


def _api(args: list[str], run: evidence.Runner) -> Any:
    res = run(["gh", "api", *args])
    if res.returncode != 0:
        raise RuntimeError(f"gh api {args[-1].split('?')[0]} failed ({res.returncode})")
    return json.loads(res.stdout or "null")


def real_failures(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [j for j in jobs if j.get("conclusion") in ("failure", "timed_out")
            and not str(j.get("name") or "").startswith(AGGREGATE_JOBS)]


def collect(repo: str, run_id: str, run: evidence.Runner) -> list[dict[str, Any]]:
    jobs = (_api([f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"], run) or {}).get("jobs") or []
    out = []
    for job in real_failures(jobs)[:MAX_JOBS]:
        try:
            notes = _api([f"repos/{repo}/check-runs/{job['id']}/annotations?per_page=50"], run) or []
        except (RuntimeError, ValueError):
            notes = []
        messages = [str(n.get("message") or "") for n in notes if isinstance(n, dict)
                    and n.get("annotation_level") == "failure" and not evidence.NOISE_RE.match(str(n.get("message")))]
        parsed = evidence.parse_log(evidence.job_log(repo, job["id"], run))
        out.append({"name": str(job.get("name") or ""), "conclusion": job.get("conclusion"),
                    "notes": messages[:6], **parsed})
    return out


def classify(failures: list[dict[str, Any]]) -> str:
    """বাংলা: infra | code | gate_only — সন্দেহ হলে code (rerun নয়; মানুষ/স্তর ২-৩ দেখে)।"""
    if not failures:
        return "gate_only"
    if any(f["tests"] for f in failures):
        return "code"
    infra = [any(INFRA_PATTERNS.search(text) for text in [*f["notes"], *f["lines"]]) for f in failures]
    return "infra" if all(infra) else "code"


def _sanitize(text: str, limit: int = 240) -> str:
    return " ".join(str(text).replace("`", "'").split())[:limit]


def summary(kind: str, failures: list[dict[str, Any]], run_id: str, rerun: bool) -> str:
    head = {"infra": "🔄 **CI infra-ব্যর্থতা** — কোডের দোষ নয়; লাল job একবার নিজে থেকে আবার চালানো হলো।"
            if rerun else "⚠️ **CI infra-ব্যর্থতা আবার** — একবার rerun-এর পরেও লাল; মানুষের দেখা দরকার (runner/secret/নেটওয়ার্ক)।",
            "code": "❌ **CI লাল — কোডের সমস্যা** (rerun করলে আবার লাল হতো, তাই করা হয়নি)।"}[kind]
    out = [MARKER, f"### 🩺 CI ব্যর্থতার বাছাই (run `{run_id}`)", "", head, ""]
    for f in failures:
        out.append(f"- **{_sanitize(f['name'], 120)}** ({f['conclusion']})")
        out += [f"  - ফেল টেস্ট: `{_sanitize(t, 160)}`" for t in f["tests"][:8]]
        lines = [*f["notes"][:3], *[ln for ln in f["lines"] if not ln.startswith("FAILED ")][:5]]
        if lines:
            out.append("  <details><summary>মূল error লাইন</summary>\n\n  ```text")
            out += [f"  {_sanitize(ln)}" for ln in lines[:8]]
            out.append("  ```\n  </details>")
    if kind == "code":
        out += ["", ("**এরপর:** author ঠিক করে push করুন — নতুন commit-এ CI আবার চলবে। ততক্ষণ স্তর ২ (deterministic "
                     "fixer) আর স্তর ৩ (AI patch প্রস্তাব, এখন এই log-প্রমাণসহ) main push-এ চেষ্টা করবে।")]
    out += ["", "<sub>স্বয়ংক্রিয় বাছাই (#2220) — শুধু পরামর্শ; merge/label সিদ্ধান্ত বদলায় না।</sub>"]
    return "\n".join(out)


def _upsert(repo: str, pr: int, body: str, run: evidence.Runner) -> None:
    comments = _api([f"repos/{repo}/issues/{pr}/comments?per_page=100"], run) or []
    mine = [c for c in comments if MARKER in str(c.get("body") or "")
            and str((c.get("user") or {}).get("login") or "") == "github-actions[bot]"]
    if mine:
        _api(["-X", "PATCH", f"repos/{repo}/issues/comments/{mine[-1]['id']}", "-f", f"body={body}"], run)
    else:
        _api(["-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-f", f"body={body}"], run)


def triage(repo: str, run_id: str, pr: int, head_sha: str, *, run: evidence.Runner = evidence.gh_runner,
           dry_run: bool = False) -> dict[str, Any]:
    failures = collect(repo, run_id, run)
    kind = classify(failures)
    if kind == "gate_only":
        return {"kind": kind, "action": "none"}
    comments = [str(c.get("body") or "") for c in _api([f"repos/{repo}/issues/{pr}/comments?per_page=100"], run) or []]
    used = parse_rerun_count(comments, head_sha)
    rerun = kind == "infra" and used < 1
    if rerun and not dry_run:
        res = run(["gh", "run", "rerun", str(run_id), "--failed", "--repo", repo])
        rerun = res.returncode == 0
        if rerun:
            note = (f"body=<!-- bounded-ci-rerun:{head_sha[:12]}:{used + 1} -->\n🔄 Infra failure — auto-reran the "
                    f"failed jobs once (run `{run_id}`, attempt {used + 1}).")
            _api(["-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-f", note], run)
    body = summary(kind, failures, run_id, rerun)
    if not dry_run:
        _upsert(repo, pr, body, run)
    path = os.getenv("GITHUB_STEP_SUMMARY", "")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(body.replace(MARKER, "") + "\n")
    return {"kind": kind, "action": "rerun_failed" if rerun else "summary", "jobs": [f["name"] for f in failures]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", ""))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not (args.run_id.isdigit() and args.pr.isdigit() and re.fullmatch(r"[0-9a-f]{40}", args.head_sha)):
        print("::notice::CI triage: no PR/run evidence — skipped.")
        return 0
    try:
        print(json.dumps(triage(args.repo, args.run_id, int(args.pr), args.head_sha, dry_run=args.dry_run)))
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f"::warning::CI triage unavailable ({type(exc).__name__}: {exc}) — advisory, nothing changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
