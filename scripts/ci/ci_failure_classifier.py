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
    import logging
    import shutil
    import subprocess  # nosec B404 - static list-argv gh api reads, shell=False

    log = logging.getLogger(__name__)
    parts: list[str] = []
    gh_bin = shutil.which("gh") or "gh"  # বাংলা: পরম পথে gh — PATH-হাইজ্যাক ও B607 বন্ধ
    try:
        raw = subprocess.check_output(  # nosec B603 - static list-argv gh api read, shell=False
            [gh_bin, "api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "--paginate"],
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
                log.debug("ci_failure_classifier: skip non-json jobs chunk", exc_info=True)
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
                        ann = subprocess.check_output(  # nosec B603 - static list-argv gh api read, shell=False
                            [gh_bin, "api", f"repos/{repo}/check-runs/{check_id}/annotations", "--jq", ".[].message"],
                            text=True,
                            timeout=30,
                        )
                        parts.append(ann)
                    except Exception:
                        log.debug("ci_failure_classifier: annotation fetch failed for check %s", check_id, exc_info=True)
    except Exception:
        log.debug("ci_failure_classifier: failed to collect run failure text", exc_info=True)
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
    p.add_argument("--run-attempt", type=int, default=1, help="Run attempt (only first attempt auto-rerun)")
    p.add_argument("--emit-plan", action="store_true", help="Include allowlisted auto-fix plan")
    args = p.parse_args(argv)
    text = args.text
    if args.text_file:
        text = open(args.text_file, encoding="utf-8", errors="replace").read()
    if args.run_id and args.repo:
        text = (text + "\n" + collect_run_failure_text(args.repo, args.run_id)).strip()
    if not text:
        text = sys.stdin.read() if not sys.stdin.isatty() else ""
    c = classify_failure_text(text)
    out = {"kind": c.kind, "reason": c.reason, "confidence": c.confidence}
    if args.emit_plan:
        try:
            from scripts.ci.ci_auto_fix_plan import plan_for
        except Exception:
            from ci_auto_fix_plan import plan_for  # type: ignore
        plan = plan_for(c, run_attempt=args.run_attempt)
        out["plan"] = {"action": plan.action, "reason": plan.reason, "allowed": plan.allowed}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
