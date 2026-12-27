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
# বাংলা (#2220): semantic verdict cache লেখা `continue-on-error` — cache ব্যর্থতা কখনো PR hold নয়
# 2026-12-16 (queue retired, continuation of #2336): queue cache job gone. SLE Receipt, warning reporter,
# আর দুটি non-blocking cache-cleanup job-এর names এখানে pin (কোনোটিই merge gate নয়)।
ADVISORY_CHECK_NAMES = frozenset({
    "Summarize Workflow Warnings",
    "SLE Receipt (measurement)",
    "Cache pressure cleanup (storage-aware)",
    "Nightly · Cache pressure cleanup (fallback)",
    "🔀 Active Backend Slot Status (Slot A vs Slot B)",
    "🧹 Auto-Prune Actions Caches (>= 8GB)",
})

# বাংলা (#2089 deadlock): এই check-গুলো **queue-ই** তৈরি করে, কাজের ফলাফল নয়।
# `sync_pr_queue_labels.py` নিজের PR-কে rank পেতে হলে statusCheckRollup-এ কোনো
# লাল check দেখতে পায় না — কিন্তু "Tier 1 — Live PR rank check" (rank ঠিক করে)
# আর "PR Verification" (পুরো run-এর verdict) এই দুইটাই সেই rank-এর ফল।
# ফলে needs-fix/ci_failed ধরা পড়ে PR নিজেই নিজেকে হোল্ডে রাখে: queue খালি,
# তাই সে rank-1 হতে পারে না, তাই প্রিফ্লাইট exit 1, তাই চিরকাল লাল। সব
# স্বাস্থ্যকর PR-এ একই বৃত্ত — #2089-এ প্রমাণিত।
# বাংলা: এরা merge আটকায় ঠিকই (gate থাকবে), শুধু "CI লাল ⇒ needs-fix" হিসাবের
# বাইরে — নাহলে ইঞ্জিন নিজের আউটপুট খেয়ে ফেলে।
# বাংলা (২০২৬-১২-১২, প্রমাণিত deadlock): PR CI এখন PR branch-এ `workflow_dispatch`,
# তাই ঠিক এই তিনটি required check-এর ফল `required-checks-bridge` job commit status
# হিসেবে PR head-এ লেখে। `PR Verification` আগে থেকেই এখানে ছিল, কিন্তু bridge-এর
# `PR Landing Decision` আর `Tier 1: Cheap fatal syntax & workflow checks` ছিল না।
# ফলে bridge নিজের verdict (`cancelled` ⇒ state=error) লিখতেই queue সেটাকে "আসল
# লাল CI" ভাবত → auto-hold → rank-1 নয় → verify-pr/landing আবার skipped →
# চিরকাল needs-fix। #2235-এ ঠিক এটাই ঘটেছে (লাল row-গুলো সবই bridge-এর নিজের লেখা)।
QUEUE_META_CHECK_NAMES = frozenset({
    "Tier 1: 4-Level Runner Hierarchy Preflight (<10s)",
    "PR Verification",
    # বাংলা (২০২৬-১২-১২, #2235 deadlock): bridge-এর এই third required status-ও
    # queue নিজেই লেখে। ওটা না-থাকায় queue নিজের verdict খেয়ে চিরকাল needs-fix-এ
    # থাকত। (fatal-gate ইচ্ছাকৃতভাবে এখানে নেই — ওটা আসল যাচাইয়ের ফল।)
    "PR Landing Decision",
    # বাংলা (২০২৬-১২-২০): rank-gate "waiting/not-rank-1" হলে নিজের সিদ্ধান্তের
    # প্রতিধ্বনি হিসেবে exit 1 দেয় — কোড-ব্যর্থতা নয়। এটা লাল ধরে নিলে
    # (derive/quarantine পথ) স্বাস্থ্যকর PR নিজেকেই hold:ci-failed-এ আটকিয়ে
    # #2089-এর মতো চিরকালীন বৃত্ত তৈরি হয় — "Dynamic Rank-1 Gate" নিজেও queue-র
    # নিজের আউটপুট (ci-pr.yml rank-gate job)।
    "Dynamic Rank-1 Gate",
})


def ci_failure_state(checks: Any) -> tuple[bool, bool]:
    """Return (any_failure, real_failure) over gating checks.

    `real_failure` is False when the only completed red rows are queue-meta
    checks (rank preflight / run verification): those merely restate the
    queue's own decision and must not be read back as a code failure.
    """
    any_failed = False
    real_failed = False
    for c in gating_checks(checks):
        if not isinstance(c, dict):
            continue
        red = (str(c.get("status") or "") == "COMPLETED"
               and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS) \
            or str(c.get("state") or "").upper() in {"FAILURE", "ERROR"}
        if not red:
            continue
        any_failed = True
        name = str(c.get("name") or c.get("context") or "")
        if name not in QUEUE_META_CHECK_NAMES:
            real_failed = True
    return any_failed, real_failed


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
    # বাংলা (২০২৬-১২-২০): queue-meta check (এখন rank-gate-সহ) কখনো "কোড লাল" নয় —
    # derive-ও #2089 ডকট্রিন মানে: শুধু আসল কাজের check লাল হলে hold:ci-failed।
    if any(
        (str(c.get("status") or "").upper() == "COMPLETED"
         and str(c.get("conclusion") or "").upper() in FAIL_CONCLUSIONS)
        or str(c.get("state") or "").upper() in {"FAILURE", "ERROR"}
        for c in checks
        if str(c.get("name") or c.get("context") or "") not in QUEUE_META_CHECK_NAMES
    ):
        labels.add(STATUS_LABELS_EXTRA["ci-failed"])
    return labels
