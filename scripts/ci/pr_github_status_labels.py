#!/usr/bin/env python3
"""Live GitHub PR status label derivation helper for sync_pr_queue_labels."""

from __future__ import annotations

from typing import Any

STATUS_LABELS_EXTRA = {
    "needs-update": "queue:needs-update",
    "merge-conflict": "hold:merge-conflict",
    "ci-failed": "hold:ci-failed",
}
NEEDS_OWNER_REVIEW_LABEL = "hold:owner-review"
FAIL_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED"}
# বাংলা (২০২৬-১২-০৯): job-level `continue-on-error: true` read-only observer (#1493) — এদের লাল
# কখনো merge-gate নয়। আগে এর লাল check দেখে সবুজ PR (#2001) `hold:ci-failed` পেত ও queue থেকে ছিটকে পড়ত।
# tests/ci/test_pr_github_status_labels.py workflow-গুলোর সাথে এই তালিকা মিলিয়ে দেখে (drift-guard)।
ADVISORY_CHECK_NAMES = frozenset({"Summarize Workflow Warnings"})


def gating_checks(checks: Any) -> list[dict[str, Any]]:
    """statusCheckRollup-এর যে সারি merge আটকাতে পারে — advisory observer বাদ।"""
    return [c for c in checks or () if isinstance(c, dict)
            and str(c.get("name") or c.get("context") or "") not in ADVISORY_CHECK_NAMES]

# ── PR size policy (maintainability plan §10.6) ────────────────────────────
#
# বাংলা: plan-এ সিদ্ধান্ত ছিল "PR net-LOC cap **hard gate নয়**, label policy" —
# কারণ +১,০০০ লাইনের বৈধ security fix হঠাৎ অসম্ভব হয়ে যাওয়া উচিত নয়
# (new_code_budget_guard.py-এর ডকstring-এও একই কথা লেখা)। কিন্তু "policy" বলতে
# হলে কোথাও সেটা **মানতে হবে**; নাহলে ওটা শুধু দলিল। তাছাড়া approved-এর আগে
# এর কোনো মানে নেই, তাই এটা `hold:owner-review`-এ ভাঁজ করা হয়েছে: বড় PR
# ব্লক হয় না, কিন্তু চুপচাপ merge-ও হয় না — একই লেবেল যেটা ইতিমধ্যেই owner-এর
# দৃষ্টি আকর্ষণ করে, শুধু কারণটা body-তে লেখা থাকে।
#
# মাপা হয় **net** LOC (additions - deletions), যাতে বড় refactor যেটা কোড
# সরায় কিন্তু বাড়ায় না, ভুল করে শাস্তি না পায়।
LARGE_PR_NET_LOC_THRESHOLD = 400


def pr_net_loc(pr_info: dict[str, Any]) -> int | None:
    """net = additions - deletions। GitHub না দিলে None (policy নীরবে প্রযোজ্য নয়)।"""
    try:
        additions = int(pr_info.get("additions") or 0)
        deletions = int(pr_info.get("deletions") or 0)
    except (TypeError, ValueError):
        return None
    if not pr_info.get("additions") and not pr_info.get("deletions"):
        return None  # fields absent ≠ a zero-line PR
    return additions - deletions


def is_large_pr(pr_info: dict[str, Any]) -> bool:
    net = pr_net_loc(pr_info)
    return net is not None and net > LARGE_PR_NET_LOC_THRESHOLD


def derive_github_status_labels(pr_info: dict[str, Any]) -> set[str]:
    """GitHub-এর লাইভ PR স্টেট থেকে স্বয়ংক্রিয়ভাবে সমস্যা/আপডেট লেবেল নির্ণয় করে।"""
    labels: set[str] = set()
    mergeable = str(pr_info.get("mergeable") or "").upper()
    merge_state = str(pr_info.get("mergeStateStatus") or "").upper()
    review_decision = str(pr_info.get("reviewDecision") or "").upper()
    checks = gating_checks(pr_info.get("statusCheckRollup"))

    if mergeable == "CONFLICTING" or merge_state == "DIRTY":
        labels.add(STATUS_LABELS_EXTRA["merge-conflict"])
    if merge_state == "BEHIND":
        labels.add(STATUS_LABELS_EXTRA["needs-update"])
    if review_decision in {"REVIEW_REQUIRED", "CHANGES_REQUESTED"}:
        labels.add(NEEDS_OWNER_REVIEW_LABEL)
    # Size policy: a large PR is not blocked, it is *routed to the owner* —
    # the same label that already means "a human must look", so the queue does
    # not silently wave through a 2,000-line diff. Net, not gross (see above).
    if is_large_pr(pr_info):
        labels.add(NEEDS_OWNER_REVIEW_LABEL)
    if any(
        (str(c.get("status") or "").upper() == "COMPLETED"
         and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS)
        or str(c.get("state") or "").upper() in {"FAILURE", "ERROR"}
        for c in checks
    ):
        labels.add(STATUS_LABELS_EXTRA["ci-failed"])
    return labels
