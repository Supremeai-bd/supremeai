"""AI review is about benefit + security; CI infra noise and main merges don't move it (owner, 2026-12-11).

বাংলা: #2134 — কোড একই, শুধু gate-job লাল (upstream skip) → MERGE 96% → CHANGES 47% → MERGE 99%, প্রতিবার নতুন
LLM call। এখন: infra-লাল রায় বদলায় না; একই PR-diff-এ আগের রায় পুনর্ব্যবহার (LLM নয়); consolidation AI-রায় মানে।
"""

from __future__ import annotations

import sys
from pathlib import Path

from ops.ci import ai_pr_review as review
from ops.ci import pr_title_tag

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops" / "ci"))
import pr_queue_consolidation as pqc  # noqa: E402

GOOD = {"recommendation": "MERGE", "value": 96, "security_risk": 2, "summary_bn": "s", "ci_advice_bn": "পুরোনো"}


def _ci(monkeypatch, failed, verdict=None):
    jobs = {"jobs": [{"id": i, "name": n, "conclusion": "failure"} for i, n in enumerate(failed)]}
    monkeypatch.setattr(review, "_gh_json", lambda args, run: jobs if "/jobs" in args[0] else [])
    # বাংলা: verdict আলাদা দিলে failed-জব না-থাকা "aggregator-লাল" নকল করা যায় (#3169 চুক্তি)।
    return review.ci_status("o/r", "123", verdict or ("failure" if failed else "success"))


def test_gate_only_red_is_infra_and_does_not_change_the_verdict(monkeypatch):
    # বাংলা (#3169 Phase-1 চুক্তি): GATE_JOBS-এর নামগুলো (PR Verification/PR Landing
    # Decision) অবসরপ্রাপ্ত লেনের ছিল। infra-শ্রেণি এখন সৎ-সরল: run-verdict লাল কিন্তু
    # কোনো নাম-নেই (aggregator/upstream প্রতিধ্বনি) — নাম-থাকা যেকোনো লাল জব = কোড।
    infra = _ci(monkeypatch, [], verdict="failure")
    assert infra["state"] == "failed" and infra["kind"] == "infra"
    assert review.combine(GOOD, {}, [], set(), infra)["recommendation"] == "MERGE"
    body = review.render(GOOD, review.combine(GOOD, {}, [], set(), infra), {}, {}, "g/a", "fp", infra)
    assert "কোডের ব্যর্থতা নয়" in body
    code = _ci(monkeypatch, ["PR Checks (Tier 1: syntax + guards + fast suite + readiness)"])
    assert code["kind"] == "code" and review.combine(GOOD, {}, [], set(), code)["recommendation"] == "CHANGES"
    assert _ci(monkeypatch, [])["kind"] == ""
    # বাংলা: kind ছাড়া পুরোনো ci-dict = কোড-ব্যর্থতা ধরা (রক্ষণশীল)
    assert review.combine(GOOD, {}, [], set(), {"state": "failed"})["recommendation"] == "CHANGES"


def test_main_merge_hunk_shifts_keep_the_same_diff_fingerprint():
    a = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -10,3 +10,4 @@ def f():\n ctx\n+new\n-old\n"
    b = a.replace("@@ -10,3 +10,4 @@", "@@ -42,3 +42,4 @@").replace(" ctx", " other ctx")
    assert review.diff_fingerprint(a, []) == review.diff_fingerprint(b, [])
    assert review.diff_fingerprint(a, []) != review.diff_fingerprint(a.replace("+new", "+newer"), [])


def test_same_diff_reuses_the_stored_review_without_an_llm_call():
    passed = {"state": "passed", "kind": "", "failed_jobs": []}
    infra = {"state": "failed", "kind": "infra", "failed_jobs": ["PR Verification"]}
    code = {"state": "failed", "kind": "code", "failed_jobs": ["Tier 1"]}
    mine = [{"body": f"x\n{review.data_marker('d1', GOOD, 'g/a', infra)}\ny"}]
    assert review.stored_review(mine, "d1", infra) == (GOOD, "g/a")  # একই CI → হুবহু
    reused, model = review.stored_review(mine, "d1", passed)  # CI বদল → রায় একই, পুরোনো CI-পরামর্শ বাদ
    assert model == "g/a" and reused["value"] == 96 and reused["ci_advice_bn"] == ""
    assert review.stored_review(mine, "d1", code) is None  # নতুন কোড-ব্যর্থতা → LLM fix-পরামর্শ দিক
    assert review.stored_review(mine, "d2", infra) is None  # PR-এর কোড বদলেছে
    assert review.stored_review([{"body": f"{review.DATA_PREFIX}!!! -->"}], "d1") is None
    assert review.stored_review([], "d1") is None and review.data_marker("d1", None, "m") == ""


def test_review_pr_skips_the_llm_when_only_ci_changed(monkeypatch):
    infra = {"state": "failed", "kind": "infra", "failed_jobs": ["PR Verification"], "annotations": []}
    diff = "diff --git a/x.py b/x.py\n+new\n"
    stored = review.data_marker(review.diff_fingerprint(diff, []), GOOD, "g/a",
                                {"state": "passed", "kind": "", "failed_jobs": []})
    monkeypatch.setattr(review, "fetch_pr", lambda repo, pr: ({"title": "fix: x [AI MERGE 96%]", "head": {}}, []))
    monkeypatch.setattr(review.verifier, "get_diff_text", lambda names, pr_number: diff)
    monkeypatch.setattr(review, "ci_status", lambda *a: infra)
    monkeypatch.setattr(review, "bot_comments", lambda repo, pr: [{"id": 1, "body": f"{review.MARKER}\n{stored}"}])
    monkeypatch.setattr(review, "revert_signals", lambda *a: {})
    monkeypatch.setattr(review, "ask_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM called")))
    sent = []
    monkeypatch.setattr(review, "upsert_comment", lambda repo, pr, body, mine: sent.append(body) or "updated")
    monkeypatch.setattr(review, "update_title", lambda *a: None)
    assert review.review_pr("o/r", 7, False, dict(review.DEFAULT_POLICY), Path(".")) == "updated"
    assert "✅ Merge-যোগ্য" in sent[0] and "**উপকার:** 96/100" in sent[0]


def test_prompt_asks_for_benefit_and_security_not_regression():
    text = review.build_prompt({"title": "t"}, [], "diff", {}, dict(review.DEFAULT_POLICY), None)
    assert '"value":0,"security_risk":0' in text and '"confidence"' not in text
    assert "Do NOT score regression" in text and "kind=n/a" in text


def test_parse_tag_reads_the_verdict_even_after_consolidation_suffixes():
    assert pr_title_tag.parse_tag("fix: x [AI MERGE 87%]") == ("MERGE", 87)
    assert pr_title_tag.parse_tag("fix: x [AI REVIEW 40%] [+#12, +#13]") == ("REVIEW", 40)
    assert pr_title_tag.parse_tag("fix: x [AI CLOSE]") == ("CLOSE", None)
    assert pr_title_tag.parse_tag("fix: [AI MERGE 90%] mid") is None and pr_title_tag.parse_tag(None) is None


def _meta(**extra) -> dict:
    return {"head": "feat/x", "fork": False, "draft": False, "author": "agent", "labels": [], "size": 1000,
            "mergeable": "MERGEABLE", "ci": "ok", "state": "OPEN", "base": "main", "admin": "routine", **extra}


def test_consolidation_keeps_non_merge_ai_verdicts_out_unless_the_admin_approved():
    meta = {1: _meta(), 2: _meta(ai="MERGE"), 3: _meta(ai="REVIEW"), 4: _meta(ai="CHANGES"),
            5: _meta(ai="REVIEW", admin="approved"), 6: _meta(ai=None), 7: _meta(ai="CLOSE")}
    skipped: dict[int, str] = {}
    entries = [{"pr": pr, "repo": "supremeai", "status": "open"} for pr in range(1, 8)]
    assert pqc.plan_consolidation(entries, "supremeai", meta, skipped=skipped) == [(2, 5), (2, 6)]
    assert skipped == {3: "ai=REVIEW", 4: "ai=CHANGES", 7: "ai=CLOSE"}


def test_collect_meta_reads_the_ai_verdict_after_the_admin_lane(monkeypatch):
    monkeypatch.setattr(pqc, "main_commit_time", lambda _: None)
    monkeypatch.setattr(pqc, "_gh_json", lambda args: {
        "headRefName": "feat/a", "headRefOid": "a" * 40, "mergeable": "MERGEABLE", "state": "OPEN",
        "baseRefName": "main", "title": "fix: x [AI REVIEW 61%]",
        "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}]})
    monkeypatch.setattr(pqc.subprocess, "check_output", lambda *a, **k: "diff")
    asked = []
    meta = pqc.collect_meta("supremeai", [2], lane=lambda repo, pr, sha: asked.append(pr) or "approved")
    assert asked == [2] and meta[2]["ai"] == "REVIEW" and not pqc.is_excluded(meta[2])
    meta = pqc.collect_meta("supremeai", [2], lane=lambda repo, pr, sha: "routine")
    assert pqc.exclusion_reason(meta[2]) == "ai=REVIEW"
