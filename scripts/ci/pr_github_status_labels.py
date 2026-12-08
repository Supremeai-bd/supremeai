#!/usr/bin/env python3
"""Live GitHub PR status label derivation helper for sync_pr_queue_labels."""

from __future__ import annotations

from typing import Any

STATUS_LABELS_EXTRA = {
    "needs-update": "queue:needs-update",
    "merge-conflict": "queue:merge-conflict",
    "ci-failed": "queue:ci-failed",
}
NEEDS_OWNER_REVIEW_LABEL = "queue:needs-owner-review"
FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED"}


def derive_github_status_labels(pr_info: dict[str, Any]) -> set[str]:
    """GitHub-এর লাইভ PR স্টেট থেকে স্বয়ংক্রিয়ভাবে সমস্যা/আপডেট লেবেল নির্ণয় করে।"""
    labels: set[str] = set()
    mergeable = str(pr_info.get("mergeable") or "").upper()
    merge_state = str(pr_info.get("mergeStateStatus") or "").upper()
    review_decision = str(pr_info.get("reviewDecision") or "").upper()
    checks = [c for c in (pr_info.get("statusCheckRollup") or []) if isinstance(c, dict)]

    if mergeable == "CONFLICTING" or merge_state == "DIRTY":
        labels.add(STATUS_LABELS_EXTRA["merge-conflict"])
    if merge_state == "BEHIND":
        labels.add(STATUS_LABELS_EXTRA["needs-update"])
    if review_decision in {"REVIEW_REQUIRED", "CHANGES_REQUESTED"}:
        labels.add(NEEDS_OWNER_REVIEW_LABEL)
    if any(
        (str(c.get("status") or "").upper() == "COMPLETED"
         and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS)
        or str(c.get("state") or "").upper() in {"FAILURE", "ERROR"}
        for c in checks
    ):
        labels.add(STATUS_LABELS_EXTRA["ci-failed"])
    return labels
