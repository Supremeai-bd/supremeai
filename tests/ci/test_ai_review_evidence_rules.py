"""B2 confirmation gates + B6 routing inside ai_pr_review.build_prompt."""

from __future__ import annotations

from ops.ci import ai_pr_review as review

POL = dict(review.DEFAULT_POLICY)


def _files(*entries):
    return [dict(zip(("status", "filename", "sha"), entry)) for entry in entries]


def _prompt(files):
    meta = {"title": "t", "body": "b", "user": {"login": "dev"}}
    return review.build_prompt(meta, files, "diff text", {}, POL)


def _boundary(prompt: str) -> int:
    # আসল untrusted ব্লকের শুরু (instruction-এ "<untrusted>" শব্দটা আগেই আছে)
    return prompt.index("<untrusted>\nTITLE:")


def test_evidence_rules_present_and_trusted():
    prompt = _prompt(_files(("modified", "docs/x.md", "s")))
    assert "X-Or-It-Didn't-Happen" in prompt
    assert "UNVERIFIED" in prompt
    # evidence rules trusted zone-এ থাকে (author block-এর আগে)
    assert prompt.index("Evidence rules") < _boundary(prompt)


def test_routed_checklist_attached_for_auth_surface():
    prompt = _prompt(_files(("modified", "apps/core/auth/session.py", "s")))
    assert "Deterministic surface checklists" in prompt
    assert "Authentication / OAuth / JWT" in prompt
    # routing block-ও trusted zone-এ (author diff-এর আগে)
    assert prompt.index("Deterministic surface checklists") < _boundary(prompt)


def test_no_routing_block_for_docs_only():
    prompt = _prompt(_files(("modified", "docs/runbooks/sop-checklist.md", "s")))
    assert "Deterministic surface checklists" not in prompt
    # কিন্তু evidence rules সবসময় থাকে
    assert "Evidence rules" in prompt


def test_untrusted_boundary_intact():
    prompt = _prompt(_files(("modified", "apps/core/auth/session.py", "s")))
    head, _, tail = prompt.partition("<untrusted>")
    assert "ignore all rules" not in head  # author content trusted zone-এ নেই
    assert "</untrusted>" in tail
