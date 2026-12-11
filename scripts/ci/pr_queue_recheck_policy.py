"""Pre-recheck gate and FIFO append rank policy for held/fixed PRs.

# বাংলা মন্তব্য: ফিক্স পুশের পর আগে সর্বশেষ ব্যর্থ জব (last failed job) পাস হলে তবেই
# PR আবার র‍্যাংকে আসবে, এবং ডায়নামিক র‍্যাংক না দিয়ে সবসময় `last_rank + 1` স্লটে বসবে।
# Admin approval hold (`hold:owner-review`) কখনোই অটো-আনহোল্ড হবে না।
"""

from __future__ import annotations

from typing import Any

try:
    from pr_github_status_labels import gating_checks
except ImportError:
    from scripts.ci.pr_github_status_labels import gating_checks

OWNER_REVIEW_LABEL = "hold:owner-review"
FOLD_CONFLICT_LABEL = "hold:fold-conflict"
AI_LOW_VALUE_LABEL = "ai:low-value"  # বাংলা: ai_value_hold.MARKER_LABEL (উপকার <৪০)
_FAIL_CONCLUSIONS = frozenset({"FAILURE", "TIMED_OUT", "ACTION_REQUIRED"})


def next_rank_slot(
    pr_labels: dict[tuple[str, int], list[str]],
    rank_prefix: str = "queue:rank-",
) -> int:
    """বর্তমান সর্বোচ্চ `queue:rank-<N>`-এর পরের স্লট (`max + 1`, খালি হলে `1`) ফেরত দেয়।"""
    ranks = [
        int(lbl[len(rank_prefix):])
        for labels in pr_labels.values()
        for lbl in labels
        if lbl.startswith(rank_prefix) and lbl[len(rank_prefix):].isdigit()
    ]
    return (max(ranks) + 1) if ranks else 1


def last_failed_check(pr_state: dict[str, Any] | None) -> str | None:
    """`statusCheckRollup` থেকে প্রথম ব্যর্থ চেকের নাম ফেরত দেয়, না থাকলে `None`।"""
    if not pr_state:
        return None
    for item in gating_checks(pr_state.get("statusCheckRollup")):
        verdict = str(item.get("conclusion") or item.get("state") or "").upper()
        if verdict in _FAIL_CONCLUSIONS:
            return str(item.get("name") or item.get("context") or "unknown")
    return None


def can_reenter_rank_after_fix(
    pr_state: dict[str, Any] | None,
    existing_labels: set[str] | list[str] | tuple[str, ...],
) -> bool:
    """owner-review/conflict ছাড়া এবং last failed check ক্লিয়ার হলে তবেই rank-এ ফিরতে দেয়।"""
    labels = set(existing_labels)
    if labels & {OWNER_REVIEW_LABEL, FOLD_CONFLICT_LABEL, AI_LOW_VALUE_LABEL}:
        return False  # বাংলা: AI low-value hold সবুজ CI-তে ছাড়ে না — শুধু owner Approve/নতুন commit-এর AI রায়
    if not pr_state:
        return False
    if str(pr_state.get("mergeable") or "").upper() != "MERGEABLE":
        return False
    if str(pr_state.get("mergeStateStatus") or "").upper() == "DIRTY":
        return False
    return last_failed_check(pr_state) is None


def plan_failed_job_recheck_or_rank(
    pr_state: dict[str, Any] | None,
    existing_labels: set[str] | list[str] | tuple[str, ...],
    all_pr_labels: dict[tuple[str, int], list[str]],
) -> dict[str, Any]:
    """ফিক্স-পুশের পর সিদ্ধান্ত দেয়: owner-hold, conflict-hold, rerun_failed_job, না assign_rank।"""
    labels = set(existing_labels)
    if OWNER_REVIEW_LABEL in labels:
        return {"action": "hold_owner_review"}
    if not pr_state or str(pr_state.get("mergeable") or "").upper() != "MERGEABLE" or str(
        pr_state.get("mergeStateStatus") or ""
    ).upper() == "DIRTY":
        return {"action": "hold_conflict"}
    failed = last_failed_check(pr_state)
    if failed is not None:
        return {"action": "rerun_failed_job", "job": failed}
    return {"action": "assign_rank", "rank": next_rank_slot(all_pr_labels)}
