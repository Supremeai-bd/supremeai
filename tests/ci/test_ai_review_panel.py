"""Multi-reviewer AI panel + PR-title confidence tag (scripts/ci/ai_review_panel.py).

বাংলা: আলাদা model-এর reviewer; সংখ্যাগরিষ্ঠ রায়, সমান ভোটে/ভিন্নমতে কঠোরতর; আস্থা সম্মতি-ভিত্তিক;
title tag conventional prefix ভাঙে না আর squash commit-এ যায় না।
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from scripts.ci import ai_pr_review as review
from scripts.ci import ai_review_panel as panel

ROOT = Path(__file__).resolve().parents[2]
POL = dict(review.DEFAULT_POLICY)


def _vote(rec, conf, *risks):
    return {"recommendation": rec, "confidence": conf, "summary_bn": rec, "risks": list(risks)}


def test_panel_asks_distinct_models_and_respects_size_and_budget():
    calls = []
    verdicts = {"a": "MERGE", "b": "MERGE", "c": "REVIEW", "d": "CLOSE"}

    def call(provider, prompt):
        calls.append(provider["model"])
        return json.dumps({"recommendation": verdicts[provider["model"]], "confidence": 0.9})

    # বাংলা: একই model-এর দ্বিতীয় key (a আবার) panel-এ আলাদা ভোট নয়।
    pool = [{"name": "g", "model": m} for m in ("a", "a", "b", "c", "d")]
    _, model = review.ask_llm("p", POL, providers=pool, call=call)
    assert calls == ["a", "b", "c"] and model == "g/a, g/b, g/c"
    calls.clear()
    votes = panel.ask_panel("p", dict(POL, max_llm_attempts=2), pool, set(), call, review.verifier.parse_llm_verdict)
    assert len(votes) == 2 and calls == ["a", "b"]


def test_failed_reviewer_retries_the_next_key_of_the_same_model():
    answers = iter([None, json.dumps({"recommendation": "merge", "confidence": 87})])
    pool = [{"name": "g", "model": "a"}, {"name": "g", "model": "a"}]
    votes = panel.ask_panel("p", POL, pool, set(), lambda p, _: next(answers), review.verifier.parse_llm_verdict)
    assert [(v["recommendation"], m) for v, m in votes] == [("MERGE", "g/a")]
    assert panel.aggregate(votes)["confidence"] == 0.87  # 87 → 0.87 (scale normalised)


def test_majority_wins_and_confidence_scales_with_agreement():
    out = panel.aggregate([(_vote("REVIEW", 0.8), "x"), (_vote("REVIEW", 0.6), "y"), (_vote("MERGE", 0.9), "z")])
    assert out["recommendation"] == "REVIEW" and out["agreement"] == "2/3"
    assert out["confidence"] == round(0.7 * 2 / 3, 2) and out["dissent"] is False
    assert [p["model"] for p in out["panel"]] == ["x", "y", "z"]


def test_ties_go_strict_and_a_single_objection_blocks_a_merge_majority():
    tie = panel.aggregate([(_vote("MERGE", 0.9), "x"), (_vote("CHANGES", 0.5), "y")])
    assert tie["recommendation"] == "CHANGES"
    out = panel.aggregate([(_vote("MERGE", 0.9), "x"), (_vote("MERGE", 0.9), "y"), (_vote("CLOSE", 0.4), "z")])
    assert out["recommendation"] == "REVIEW" and out["dissent"] is True
    assert any("আপত্তি" in line for line in panel.panel_lines(out, review.sanitize))


def test_risks_are_unioned_and_deduped_and_no_votes_means_no_review():
    r = {"severity": "high", "file": "a.py", "issue_bn": "bug"}
    out = panel.aggregate([(_vote("CHANGES", 0.9, r), "x"), (_vote("CHANGES", 0.8, dict(r), {"file": "b.py"}), "y")])
    assert [x["file"] for x in out["risks"]] == ["a.py", "b.py"]
    assert panel.aggregate([]) is None and panel.panel_lines(None, review.sanitize) == []


def test_title_tag_is_a_suffix_replaced_in_place_and_removed_without_a_verdict():
    final = {"recommendation": "MERGE"}
    assert review.titled("fix(ci): x", final, {"confidence": 0.873}) == "fix(ci): x [AI MERGE 87%]"
    assert review.titled("fix(ci): x [AI CHANGES 40%]", final, {"confidence": 0.9}) == "fix(ci): x [AI MERGE 90%]"
    assert review.titled("fix(ci): x [AI REVIEW 55%]", final, None) == "fix(ci): x"
    assert review.titled("feat: [AI] tooling", final, None) == "feat: [AI] tooling"  # শুধু আমাদের tag


def test_render_shows_the_panel_only_for_two_or_more_reviewers():
    out = panel.aggregate([(_vote("MERGE", 0.9), "g/a"), (_vote("MERGE", 0.7), "g/b")])
    final = review.combine(out, {}, [], set())
    body = review.render(out, final, {}, {"head": {"sha": "1" * 40}}, "g/a, g/b", "fp")
    assert "AI panel (2/2 সম্মত)" in body and "`g/a` MERGE 90%" in body
    single = panel.aggregate([(_vote("MERGE", 0.9), "g/a")])
    assert "AI panel" not in review.render(single, review.combine(single, {}, [], set()), {}, {}, "g/a", "fp")


def test_policy_and_merge_subject_strip_the_tag():
    pol = yaml.safe_load((ROOT / ".github/constitution/rules.yml").read_text(encoding="utf-8"))["ai_pr_review_policy"]
    assert pol["panel_size"] == 3 and pol["title_confidence"] is True
    assert review.load_policy()["panel_size"] == 3
    wf = (ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8")
    assert '"${subject_args[@]}"' in wf and "[AI (MERGE|REVIEW|CHANGES|CLOSE)" in wf
