"""AI reviewer panel — benefit + security scores, escalation, PR-title tag (ops/ci/ai_review_panel.py).

বাংলা (owner সিদ্ধান্ত ২০২৬-১২-১১): title-এর % = **উপকার**-score (model-এর "আস্থা" × সম্মতি নয়); আলাদা
**নিরাপত্তা-ঝুঁকি**; regression CI-র কাজ। প্রথমে একটি model — সন্দেহ থাকলে তবেই পরেরটি (token সাশ্রয়)।
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from ops.ci import ai_pr_review as review
from ops.ci import ai_review_panel as panel

ROOT = Path(__file__).resolve().parents[2]
POL = dict(review.DEFAULT_POLICY)


def _vote(rec, value=90, risk=5, *risks):
    return {"recommendation": rec, "value": value, "security_risk": risk, "summary_bn": rec, "risks": list(risks)}


def _caller(verdicts, calls):
    def call(provider, prompt):
        calls.append(provider["model"])
        rec, value, risk = verdicts[provider["model"]]
        return json.dumps({"recommendation": rec, "value": value, "security_risk": risk})
    return call


def test_a_clear_first_verdict_costs_one_call():
    calls = []
    pool = [{"name": "g", "model": m} for m in ("a", "b", "c")]
    call = _caller({"a": ("MERGE", 88, 5), "b": ("MERGE", 90, 0), "c": ("MERGE", 70, 0)}, calls)
    out, model, _diag = review.ask_llm("p", POL, providers=pool, call=call)
    assert calls == ["a"] and model == "g/a" and out["value"] == 88 and out["security_risk"] == 5


def test_doubt_escalates_to_distinct_models_within_size_and_budget():
    calls = []
    # বাংলা: একই model-এর দ্বিতীয় key (a আবার) panel-এ আলাদা ভোট নয়।
    pool = [{"name": "g", "model": m} for m in ("a", "a", "b", "c", "d")]
    call = _caller({"a": ("MERGE", 88, 55), "b": ("MERGE", 80, 10), "c": ("REVIEW", 60, 20), "d": ("CLOSE", 0, 0)},
                   calls)
    _, model, _diag = review.ask_llm("p", POL, providers=pool, call=call)
    assert calls == ["a", "b", "c"] and model == "g/a, g/b, g/c"
    calls.clear()
    votes = panel.ask_panel("p", dict(POL, max_llm_attempts=2), pool, set(), call, review.verifier.parse_llm_verdict)
    assert len(votes) == 2 and calls == ["a", "b"]
    calls.clear()
    panel.ask_panel("p", dict(POL, panel_escalate=False), pool[2:], set(),
                    _caller({"b": ("MERGE", 90, 0), "c": ("MERGE", 90, 0), "d": ("MERGE", 90, 0)}, calls),
                    review.verifier.parse_llm_verdict)
    assert calls == ["b", "c", "d"]  # বাংলা: escalation বন্ধ → পুরোনো পূর্ণ panel


def test_clear_requires_merge_enough_value_and_low_security_risk():
    assert panel.clear(_vote("MERGE", 50, 39))
    assert not panel.clear(_vote("MERGE", 49, 0)) and not panel.clear(_vote("MERGE", 90, 40))
    assert not panel.clear(_vote("REVIEW", 90, 0)) and not panel.clear({"recommendation": "MERGE"})


def test_failed_reviewer_retries_the_next_key_and_scores_are_normalised():
    answers = iter([None, json.dumps({"recommendation": "merge", "value": 0.87, "security_risk": 3})])
    pool = [{"name": "g", "model": "a"}, {"name": "g", "model": "a"}]
    votes = panel.ask_panel("p", POL, pool, set(), lambda p, _: next(answers), review.verifier.parse_llm_verdict)
    assert [(v["recommendation"], m) for v, m in votes] == [("MERGE", "g/a")]
    out = panel.aggregate(votes)
    assert out["value"] == 87 and out["security_risk"] == 3 and "confidence" not in out
    assert panel.score({"value": 140}, "value") == 100 and panel.score({"value": "x"}, "value") is None


def test_split_panel_no_longer_halves_the_score():
    """বাংলা: #2134-এর 47% — ভাগ-রায়ে আগে আস্থা×½; এখন উপকার = median, ঝুঁকি = সর্বোচ্চ।"""
    out = panel.aggregate([(_vote("MERGE", 94, 5), "x"), (_vote("CHANGES", 90, 30), "y")])
    assert out["recommendation"] == "CHANGES" and out["agreement"] == "1/2"  # সমান ভোটে কঠোরতর
    assert out["value"] == 90 and out["security_risk"] == 30
    out = panel.aggregate([(_vote("REVIEW", 80), "x"), (_vote("REVIEW", 60), "y"), (_vote("MERGE", 95), "z")])
    assert out["recommendation"] == "REVIEW" and out["value"] == 80 and out["dissent"] is False
    assert [p["model"] for p in out["panel"]] == ["x", "y", "z"]


def test_a_single_objection_blocks_a_merge_majority():
    out = panel.aggregate([(_vote("MERGE"), "x"), (_vote("MERGE"), "y"), (_vote("CLOSE", 10), "z")])
    assert out["recommendation"] == "REVIEW" and out["dissent"] is True
    assert any("আপত্তি" in line for line in panel.panel_lines(out, review.sanitize))


def test_risks_are_unioned_and_deduped_and_no_votes_means_no_review():
    r = {"severity": "high", "file": "a.py", "issue_bn": "bug"}
    out = panel.aggregate([(_vote("CHANGES", 50, 5, r), "x"), (_vote("CHANGES", 50, 5, dict(r), {"file": "b.py"}), "y")])
    assert [x["file"] for x in out["risks"]] == ["a.py", "b.py"]
    assert panel.aggregate([]) is None and panel.panel_lines(None, review.sanitize) == []


def test_scores_only_tighten_the_verdict():
    assert panel.score_overrides(_vote("MERGE", 90, 10)) == ("MERGE", [])
    floor, why = panel.score_overrides(_vote("MERGE", 90, 45))
    assert floor == "REVIEW" and "45/100" in why[0]
    assert panel.score_overrides(_vote("MERGE", 90, 70))[0] == "CHANGES"
    floor, why = panel.score_overrides(_vote("MERGE", 20, 0))
    assert floor == "REVIEW" and "20/100" in why[0]
    assert review.combine(_vote("CLOSE", 5, 80), {}, [], set())["recommendation"] == "CLOSE"
    assert review.combine(_vote("MERGE", 90, 75), {}, [], set())["recommendation"] == "CHANGES"


def test_title_tag_shows_the_benefit_score_and_is_removed_without_one():
    final = {"recommendation": "MERGE"}
    assert review.titled("fix(ci): x", final, {"value": 87}) == "fix(ci): x [AI MERGE 87%]"
    assert review.titled("fix(ci): x [AI CHANGES 47%]", final, {"value": 0.9}) == "fix(ci): x [AI MERGE 90%]"
    assert review.titled("fix(ci): x [AI REVIEW 55%]", final, None) == "fix(ci): x"
    assert review.titled("fix(ci): x [AI REVIEW 55%]", final, {"confidence": 0.9}) == "fix(ci): x"  # পুরোনো আকার
    assert review.titled("feat: [AI] tooling", final, None) == "feat: [AI] tooling"  # শুধু আমাদের tag


def test_render_shows_scores_and_the_panel_only_for_two_or_more_reviewers():
    out = panel.aggregate([(_vote("MERGE", 90, 5), "g/a"), (_vote("MERGE", 70, 0), "g/b")])
    body = review.render(out, review.combine(out, {}, [], set()), {}, {"head": {"sha": "1" * 40}}, "g/a, g/b", "fp")
    assert "AI panel (2/2 সম্মত)" in body and "`g/a` MERGE উপকার 90 / ঝুঁকি 5" in body
    assert "**উপকার:** 70/100" in body and "**নিরাপত্তা-ঝুঁকি:** 5/100" in body and "আস্থা" not in body
    single = panel.aggregate([(_vote("MERGE"), "g/a")])
    assert "AI panel" not in review.render(single, review.combine(single, {}, [], set()), {}, {}, "g/a", "fp")


def test_policy_and_merge_subject_strip_the_tag():
    pol = yaml.safe_load((ROOT / ".github/constitution/rules.yml").read_text(encoding="utf-8"))["ai_pr_review_policy"]
    assert pol["panel_size"] == 3 and pol["title_confidence"] is True
    assert review.load_policy()["panel_size"] == 3 and review.load_policy()["panel_escalate"] is True
    # Bangla (queue retired): the unified ai-pr-review job retired with the PR lane;
    # the subject-tag shell lives on inside ops/ci/ai_pr_review.py (own unit tests).


def test_dead_aggregator_key_does_not_burn_attempt_budget():
    """বাংলা (#2835/#2836/#2837-এ আসল ঘটনা): এক মৃত OpenRouter key (401) বিভিন্ন
    vendor-এর model হয়ে ৫/৮ attempt পুড়িয়ে দিচ্ছিল। এখন প্রথম 401-এই
    (provider,key) dead — বাকি entry গুলো budget না গুনেই skip।"""
    calls = []

    def call(provider, _prompt):
        calls.append(provider["model"])
        if provider["name"] == "openrouter":
            return None, "http_401"
        return json.dumps({"recommendation": "MERGE", "value": 90, "security_risk": 5})

    pool = [{"name": "openrouter", "key": "DEAD", "model": m} for m in ("or-m1", "or-m2", "or-m3")]
    pool.append({"name": "groq", "key": "OK", "model": "groq-m"})
    report: dict = {}
    votes = panel.ask_panel("p", dict(POL, max_llm_attempts=2), pool, set(), call,
                            review.verifier.parse_llm_verdict, report=report)
    assert [m for _v, m in votes] == ["groq/groq-m"]
    assert calls == ["or-m1", "groq-m"]  # or-m2/or-m3 dead-key skip — budget-এ গণা হয়নি
    assert report["attempts"] == 2 and report["skipped_dead"] == 2
    assert report["failures"] == {"openrouter http_401": 1} and report["dead_keys"] == ["openrouter key"]


def test_repeated_timeouts_mark_key_dead_and_diag_reaches_comment_reason():
    """বাংলা: kilo/cohere-এর মতো ৩০সে timeout পরপর এলে একই key-এ দ্বিতীয়বারের পর
    আর চেষ্টা নয়; আর diagnostics comment-এর override কারণে যায় — শুধু CI log-এ নয়।"""
    calls = []

    def call(provider, _prompt):
        calls.append(provider["model"])
        if provider["name"] == "kilo":
            return None, "timeout"
        return json.dumps({"recommendation": "REVIEW", "value": 60, "security_risk": 10,
                           "summary_bn": "দেখুন", "risks": []})

    pool = [{"name": "kilo", "key": "SLOW", "model": m} for m in ("k-m1", "k-m2", "k-m3")]
    pool.append({"name": "groq", "key": "OK", "model": "groq-m"})
    out, model, diag = review.ask_llm("p", POL, providers=pool, call=call)
    assert out is not None and model == "groq/groq-m"
    assert calls.count("k-m1") == 1 and calls.count("k-m2") == 1 and "k-m3" not in calls
    assert "kilo timeout x2" in diag and "dead keys: kilo key" in diag
    final = review.combine(None, {}, [], set(), llm_diag=diag)
    assert any("dead keys: kilo key" in reason for reason in final["overrides"])


def test_suspended_provider_lane_stops_immediately():
    """বাংলা (2026-12-26): 403 CONSUMER_SUSPENDED দেখলেই ওই provider lane বন্ধ —
    একই project-এর দ্বিতীয় key-ও আর hit নয়, budget-এও গণা হয় না।"""
    calls = []

    def call(provider, _prompt):
        calls.append((provider["name"], provider["model"]))
        if provider["name"] == "gemini":
            return None, "suspended"
        return json.dumps({"recommendation": "MERGE", "value": 90, "security_risk": 5})

    pool = [{"name": "gemini", "key": "k1", "model": "g1"},
            {"name": "gemini", "key": "k2", "model": "g2"},
            {"name": "groq", "key": "k3", "model": "groq-m"}]
    report: dict = {}
    votes = panel.ask_panel("p", POL, pool, set(), call, review.verifier.parse_llm_verdict, report=report)
    assert [m for _v, m in votes] == ["groq/groq-m"]
    assert calls == [("gemini", "g1"), ("groq", "groq-m")]
    assert report["suspended_providers"] == ["gemini"] and report["skipped_dead"] == 1
    assert report["failures"] == {"gemini suspended": 1}


def test_panel_deadline_stops_further_attempts():
    """Audit §12: মোট সময়সীমা পেরোলে নতুন provider attempt বন্ধ (timeout spiral রোধ)।"""
    import time as _time

    providers = [{"name": f"p{i}", "model": "m", "key": f"k{i}"} for i in range(3)]

    def slow_call(provider, prompt):
        _time.sleep(0.05)
        return ("junk", "timeout")

    report: dict = {}
    pol = dict(POL, panel_size=3, panel_escalate=False, panel_deadline_s=0.01)
    votes = panel.ask_panel("prompt", pol, providers, set(), slow_call,
                            lambda text: None, report=report)
    assert votes == []
    assert report["attempts"] == 1
    assert report["deadline_hit"] is True
