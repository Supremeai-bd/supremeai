"""Classify CI failures for safe auto-rerun decisions.

Rule-based and fail-closed: unknown/ambiguous failures => no_action.
Only narrow, infrastructure-like failures are eligible for one rerun.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Classification:
    kind: str  # rerun_once | no_action
    reason: str
    confidence: str  # high | medium | low


# High-confidence infra/stall patterns safe for a single rerun.
RERUN_ONCE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("budget-guard", "stall_budget_guard"),
    ("no test progress", "stall_no_progress"),
    ("runner has received a shutdown signal", "runner_shutdown"),
    ("startup_failure", "runner_startup_failure"),
)

# Real failures that must not be auto-rerun.
BLOCK_PATTERNS: tuple[tuple[str, str], ...] = (
    ("failed tests/", "test_failure"),
    ("assertionerror", "assertion_failure"),
    ("traceback (most recent call last)", "code_error"),
    ("codeql", "codeql_finding"),
    ("security", "security_failure"),
    ("permission denied", "permission_error"),
)


def classify_failure_text(text: str) -> Classification:
    hay = str(text or "").lower()
    if not hay.strip():
        return Classification(kind="no_action", reason="empty_failure_text", confidence="low")
    for needle, reason in BLOCK_PATTERNS:
        if needle in hay:
            return Classification(kind="no_action", reason=reason, confidence="high")
    for needle, reason in RERUN_ONCE_PATTERNS:
        if needle in hay:
            return Classification(kind="rerun_once", reason=reason, confidence="high")
    return Classification(kind="no_action", reason="unknown_failure", confidence="low")


def collect_run_failure_text(repo: str, run_id: str) -> str:
    """Best-effort: collect failed job/step names + annotations for a run."""
    import json
    import subprocess

    parts: list[str] = []
    try:
        raw = subprocess.check_output(
            ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "--paginate"],
            text=True,
            timeout=30,
        )
        for chunk in raw.splitlines():
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                data = json.loads(chunk)
            except Exception:
                continue
            for job in (data.get("jobs") or []):
                if job.get("conclusion") != "failure":
                    continue
                parts.append(str(job.get("name") or ""))
                for step in (job.get("steps") or []):
                    if step.get("conclusion") == "failure":
                        parts.append(str(step.get("name") or ""))
                check_url = str(job.get("check_run_url") or "")
                check_id = check_url.rsplit("/", 1)[-1] if "/check-runs/" in check_url else ""
                if check_id.isdigit():
                    try:
                        ann = subprocess.check_output(
                            ["gh", "api", f"repos/{repo}/check-runs/{check_id}/annotations", "--jq", ".[].message"],
                            text=True,
                            timeout=30,
                        )
                        parts.append(ann)
                    except Exception:
                        pass
    except Exception:
        pass
    return "\n".join(p for p in parts if p)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import sys

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--text", default="", help="Failure text to classify")
    p.add_argument("--text-file", default="", help="Path to file containing failure text")
    p.add_argument("--repo", default="", help="GitHub repo (owner/name) for --run-id mode")
    p.add_argument("--run-id", default="", help="Collect failure text from this Actions run")
    args = p.parse_args(argv)
    text = args.text
    if args.text_file:
        text = open(args.text_file, encoding="utf-8", errors="replace").read()
    if args.run_id and args.repo:
        text = (text + "\n" + collect_run_failure_text(args.repo, args.run_id)).strip()
    if not text:
        text = sys.stdin.read() if not sys.stdin.isatty() else ""
    c = classify_failure_text(text)
    print(json.dumps({"kind": c.kind, "reason": c.reason, "confidence": c.confidence}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
