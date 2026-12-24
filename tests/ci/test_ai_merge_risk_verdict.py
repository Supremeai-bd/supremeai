"""Collective AI merge-risk verdict (owner decision 2026-12-21).

tiny AI + LLM panel মিলে regression/security ঝুঁকি ঠিক করে; শুধু risky বা
unavailable হলেই admin manually approve-এর option থাকে। Fail-closed: যেকোনো
সন্দেহ (stale head, corrupt payload, legacy payload, API failure) = unavailable.
"""

from __future__ import annotations

import base64
import json

from ops.ci import ai_merge_risk_verdict as verdict_mod
from ops.ci import ai_pr_review as review

HEAD = "a" * 40
OTHER_HEAD = "b" * 40
REPO = "Supremeai-bd/supremeai"


def _comment(
    head: str,
    recommendation: str = "MERGE",
    *,
    final: dict | None = None,
    author: str = "github-actions[bot]",
) -> dict:
    """Real ai_pr_review payload — verdict module reads exactly what CI writes."""
    marker = review.data_marker(
        "diff-fp-1",
        {"recommendation": recommendation, "value": 82, "security_risk": 6},
        "vendor/model-a",
        None,
        "",
        final=final if final is not None else {"recommendation": recommendation, "overrides": [], "risks": []},
        head=head,
    )
    return {"user": {"login": author}, "body": f"### 🤖 AI PR Review\n{marker}\npanel lines"}


class FakeApi:
    def __init__(self, comments, pr=None):
        self.comments = comments
        self.pr = pr or {"head": {"sha": HEAD}}

    def __call__(self, endpoint, *args, **kwargs):
        if endpoint.startswith(f"repos/{REPO}/pulls/"):
            return self.pr
        if endpoint.endswith("/comments?per_page=100"):
            return self.comments
        raise AssertionError(endpoint)


def test_fresh_merge_verdict_is_safe():
    api = FakeApi([_comment(HEAD, "MERGE")])
    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=api)
    assert out["verdict"] == "safe"
    assert out["reason"] == "panel_merge_no_risk"
    assert out["evidence"]["recommendation"] == "MERGE"


def test_review_and_changes_and_close_are_risky():
    for rec in ("REVIEW", "CHANGES", "CLOSE"):
        out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=FakeApi([_comment(HEAD, rec)]))
        assert out["verdict"] == "risky", rec
        assert out["evidence"]["recommendation"] == rec


def test_stale_head_fails_closed():
    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=FakeApi([_comment(OTHER_HEAD, "MERGE")]))
    assert out == {"verdict": "unavailable", "reason": "stale_review_for_head"}


def test_legacy_payload_without_head_fails_closed():
    legacy = review.data_marker("d", {"recommendation": "MERGE"}, "m", None, "")  # no head/final keys
    out = verdict_mod.pr_verdict(
        REPO, 1, head_sha=HEAD, api=FakeApi([{"user": {"login": "github-actions[bot]"}, "body": legacy}])
    )
    assert out["verdict"] == "unavailable"
    assert out["reason"] == "stale_review_for_head"


def test_missing_review_fails_closed():
    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=FakeApi([]))
    assert out == {"verdict": "unavailable", "reason": "no_ai_review_for_pr"}


def test_corrupt_payload_fails_closed():
    corrupt = f"x {verdict_mod.DATA_MARKER} !!!not-base64!!! --> y"
    out = verdict_mod.pr_verdict(
        REPO, 1, head_sha=HEAD, api=FakeApi([{"user": {"login": "github-actions[bot]"}, "body": corrupt}])
    )
    assert out == {"verdict": "unavailable", "reason": "corrupt_review_data"}


def test_payload_without_final_fails_closed():
    raw = json.dumps({"diff": "d", "head": HEAD, "review": {"recommendation": "MERGE"}})
    body = f"{verdict_mod.DATA_MARKER}{base64.b64encode(raw.encode()).decode()} -->"
    out = verdict_mod.pr_verdict(
        REPO, 1, head_sha=HEAD, api=FakeApi([{"user": {"login": "github-actions[bot]"}, "body": body}])
    )
    assert out == {"verdict": "unavailable", "reason": "final_missing"}


def test_forged_human_comment_is_ignored():
    """P0 security: non-bot comment forging an AI MERGE marker must be ignored."""
    api = FakeApi([_comment(HEAD, "MERGE", author="random-user")])
    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=api)
    assert out == {"verdict": "unavailable", "reason": "no_ai_review_for_pr"}


def test_api_failure_fails_closed():
    def boom(endpoint, *a, **k):
        raise RuntimeError("api down")

    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=boom)
    assert out["verdict"] == "unavailable"
    assert out["reason"].startswith("evidence_read_failed:")


def test_head_fetched_when_not_supplied():
    api = FakeApi([_comment(HEAD, "MERGE")])  # head_sha empty → pulls lookup
    out = verdict_mod.pr_verdict(REPO, 1, api=api)
    assert out["verdict"] == "safe"


def test_newest_comment_wins_when_reruns_disagree():
    older = _comment(HEAD, "CHANGES")
    newer = _comment(HEAD, "MERGE")
    out = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=FakeApi([older, newer]))
    assert out["verdict"] == "safe"
    out2 = verdict_mod.pr_verdict(REPO, 1, head_sha=HEAD, api=FakeApi([newer, older]))
    assert out2["verdict"] == "risky"
