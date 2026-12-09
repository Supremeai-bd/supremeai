"""Failed-Job-First Recovery Gate for hold:ci-failed PRs.

When a new commit is pushed to a PR carrying `hold:ci-failed`, identifies the
exact job(s) that failed in the latest failed Unified CI/CD Pipeline run so ONLY
those jobs run first; only after they pass does `recovery-restore-rank` remove
`hold:ci-failed` and restore `queue:rank-N`.
"""
from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - static list-argv gh CLI invocation only
from typing import Any, Callable

JOB_NAME_MAP: tuple[tuple[str, str], ...] = (
    ("Fast Safety Gate", "fast-gate"),
    ("Scoped governance", "syntax-and-governance-gate"),
    ("Edge Gateway", "edge-gateway-gate"),
    ("Analyze (", "codeql"),
    ("Runtime", "runtime-readiness"),
    ("Readiness", "runtime-readiness"),
    ("Heavy Test Battery", "render-heavy-gate-fallback"),
)


def _gh_api(endpoint: str) -> Any:
    raw = subprocess.check_output(
        ["gh", "api", endpoint],  # nosec B603 B607 - static gh api invocation
        text=True,
        timeout=30,
    )
    return json.loads(raw) if raw.strip() else {}


def map_job_name(display_name: str) -> str | None:
    """Map a GitHub Actions job display name to its workflow job key."""
    for marker, key in JOB_NAME_MAP:
        if marker in display_name:
            return key
    return None


def resolve_recovery_jobs(
    repo: str,
    branch: str,
    labels: set[str],
    api: Callable[[str], Any] = _gh_api,
) -> dict[str, Any]:
    """Return {'recovery_mode': bool, 'failed_jobs': list[str]} for a PR."""
    if "hold:ci-failed" not in labels or not branch:
        return {"recovery_mode": False, "failed_jobs": []}
    try:
        runs_resp = api(
            f"repos/{repo}/actions/workflows/unified-pipeline.yml/runs"
            f"?branch={branch}&status=failure&per_page=3"
        )
        runs = runs_resp.get("workflow_runs") or []
        if not runs:
            return {"recovery_mode": False, "failed_jobs": []}
        run_id = runs[0]["id"]
        jobs_resp = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=50")
        failed_keys = {
            mapped
            for job in (jobs_resp.get("jobs") or [])
            if job.get("conclusion") == "failure"
            and (mapped := map_job_name(str(job.get("name") or ""))) is not None
        }
        if not failed_keys:
            return {"recovery_mode": False, "failed_jobs": []}
        return {"recovery_mode": True, "failed_jobs": sorted(failed_keys)}
    except Exception:
        return {"recovery_mode": False, "failed_jobs": []}


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    branch = os.environ.get("HEAD_REF", "").strip()
    raw_labels = os.environ.get("PR_LABELS", "")
    labels = {lbl.strip() for lbl in raw_labels.split(",") if lbl.strip()}
    result = resolve_recovery_jobs(repo, branch, labels)
    mode = "true" if result["recovery_mode"] else "false"
    jobs_csv = "," + ",".join(result["failed_jobs"]) + "," if result["failed_jobs"] else ""
    gh_out = os.environ.get("GITHUB_OUTPUT", "").strip()
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"recovery_mode={mode}\n")
            fh.write(f"recovery_jobs={jobs_csv}\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
