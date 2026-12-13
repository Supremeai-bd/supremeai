#!/usr/bin/env python3
"""Plan safe CI auto-fixes from a failure classification.

Fail-closed: only allowlisted actions are emitted.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.ci_failure_classifier import Classification


@dataclass(frozen=True)
class FixPlan:
    action: str  # rerun_failed_jobs | none
    reason: str
    allowed: bool


ALLOWLIST = {
    "stall_budget_guard": FixPlan(action="rerun_failed_jobs", reason="infra_stall", allowed=True),
    "stall_no_progress": FixPlan(action="rerun_failed_jobs", reason="infra_stall", allowed=True),
    "runner_shutdown": FixPlan(action="rerun_failed_jobs", reason="runner_shutdown", allowed=True),
    "runner_startup_failure": FixPlan(action="rerun_failed_jobs", reason="runner_startup", allowed=True),
}


def plan_for(classification: Classification, *, run_attempt: int = 1) -> FixPlan:
    if run_attempt != 1:
        return FixPlan(action="none", reason="only_first_attempt_auto_rerun", allowed=False)
    if classification.kind != "rerun_once":
        return FixPlan(action="none", reason=classification.reason, allowed=False)
    return ALLOWLIST.get(
        classification.reason,
        FixPlan(action="none", reason="not_allowlisted", allowed=False),
    )
