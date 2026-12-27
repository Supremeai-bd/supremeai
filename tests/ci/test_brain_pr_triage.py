"""Tiny Brain PR triage (shadow P0) — ops/ci/brain_pr_triage.py.

বাংলা: prediction শুধু shadow পরিমাপের জন্য — panel verdict-এর সাথে agreement-ই
brain improvement-এর মাপ। Raw diff কখনো input নয়, bounded features মাত্র।
"""

from __future__ import annotations

import json

from ops.ci import brain_pr_triage as brain


def _meta(**kw):
    meta = {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
            "head": {"ref": "feature/x", "sha": "abc"}, "additions": 40, "deletions": 5}
    meta.update(kw)
    return meta


def _files(*entries):
    return [dict(zip(("status", "filename", "additions", "deletions"), e)) for e in entries]


def test_small_clean_pr_with_tests_can_be_clear():
    files = _files(("modified", "src/a.ts", 30, 5), ("modified", "src/a.test.ts", 10, 0))
    pred = brain.predict_pr(_meta(), files, {}, [], {"state": "passed", "kind": ""})
    assert pred["recommendation"] == "MERGE" and pred["abstain"] is False
    assert pred["tier"] == "clear" and pred["model_version"] == brain.MODEL_VERSION
    assert "tests_present" in pred["reasons"] and "ci_passed" in pred["reasons"]
    assert pred["features"]["n_files"] == 2 and pred["features"]["secret_hits"] == 0


def test_secret_hit_forces_changes_and_risky_tier():
    files = _files(("modified", "ops/x.py", 20, 0))
    pred = brain.predict_pr(_meta(), files, {}, ["ops/x.py"], {"state": "passed", "kind": ""})
    assert pred["recommendation"] == "CHANGES" and pred["tier"] == "risky"
    assert pred["security_risk"] >= 60 and "secret_hit" in pred["reasons"]


def test_secret_only_in_tests_does_not_force_changes():
    files = _files(("modified", "tests/test_x.py", 20, 0))
    pred = brain.predict_pr(_meta(), files, {}, ["tests/test_x.py"], None)
    assert pred["recommendation"] != "CHANGES" and "secret_hit_test_only" in pred["reasons"]


def test_ci_code_failure_floors_changes():
    files = _files(("modified", "src/a.ts", 10, 2))
    pred = brain.predict_pr(_meta(), files, {}, [], {"state": "failed", "kind": "code"})
    assert pred["recommendation"] == "CHANGES" and "ci_failed_code" in pred["reasons"]


def test_revert_signal_at_least_review_with_confidence_boost():
    files = _files(("modified", "src/a.ts", 10, 2))
    pred = brain.predict_pr(_meta(), files, {"restores_older_version": ["src/a.ts"]}, [],
                            {"state": "passed", "kind": ""})
    assert pred["recommendation"] in ("REVIEW", "CHANGES") and "revert_signal" in pred["reasons"]
    assert pred["confidence"] >= 55


def test_big_diff_unknown_ci_abstains():
    files = _files(("modified", "src/a.ts", 3000, 900))
    pred = brain.predict_pr(_meta(additions=3000, deletions=900), files, {}, [], None)
    assert pred["abstain"] is True and pred["tier"] == "uncertain"


def test_record_shadow_without_env_is_silent_false(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    assert brain.record_shadow(brain.predict({}), repo="o/r", pr_number=1, head_sha="s",
                               diff_fp="fp", panel_recommendation="MERGE", panel_value=80) is False


def test_record_shadow_posts_bounded_row(monkeypatch):
    import urllib.request
    seen = {}

    class Resp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["row"] = json.loads(req.data.decode())
        return Resp()

    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role-key")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    pred = brain.predict(brain.extract_features(_meta(), _files(("modified", "src/a.ts", 5, 1)), {}, [], None))
    assert brain.record_shadow(pred, repo="o/r", pr_number=7, head_sha="deadbeef",
                               diff_fp="fp16", panel_recommendation="MERGE", panel_value=77) is True
    assert seen["url"].endswith("/rest/v1/pr_review_shadow")
    row = seen["row"]
    assert row["agree"] is True and row["brain_recommendation"] == pred["recommendation"]
    assert row["model_version"] == brain.MODEL_VERSION and "features" not in row


def test_extract_features_file_mix_and_author():
    files = _files(("modified", "src/a.ts", 30, 5), ("modified", "ops/ci/x.py", 10, 0),
                   ("modified", "README.md", 5, 1))
    feats = brain.extract_features(_meta(), files, {}, [], {"state": "passed", "kind": ""})
    assert feats["author"] == "dev"
    assert feats["frac_src"] == round(1 / 3, 3)
    assert feats["frac_ops_ci"] == round(1 / 3, 3)
    assert feats["frac_docs"] == round(1 / 3, 3)


def test_tokenize_english_and_bangla():
    assert brain.tokenize("Fix quota banner!") == ["fix", "quota", "banner"]
    assert brain.tokenize("বাংলা শিরোনাম ঠিক করো") == ["বাংলা", "শিরোনাম", "ঠিক", "করো"]
    toks = brain.text_tokens("fix quota", ["src/quota_banner.ts", "ops/ci/x.py"])
    assert "quota" in toks and "banner" in toks and "src" in toks


def test_predict_nb_hybrid_text_steers_posterior():
    model = {"version": "nb-test", "features": ["test_ratio"], "temperature": 1.0,
             "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": -0.69, "mean": [0.5], "var": [0.25]},
                        "CHANGES": {"log_prior": -0.69, "mean": [0.5], "var": [0.25]}},
             "text_nb": {"alpha": 1.0, "classes": ["CHANGES", "MERGE"], "totals": [5, 5],
                         "vocab": {"quota": [0, 5], "revert": [5, 0], "banner": [0, 3]}}}
    base = {"test_ratio": 0.5}
    assert brain.predict_nb(model, {**base, "title": "fix quota banner", "paths": []})["recommendation"] == "MERGE"
    assert brain.predict_nb(model, {**base, "title": "revert quota change", "paths": []})["recommendation"] == "CHANGES"
    # text ছাড়া structured tie → দুটোতেই একই ফল (text model থাকলেও ক্ষতি নেই)
    plain = brain.predict_nb(model, base)
    assert plain["model_version"] == "nb-test" and "recommendation" in plain


def test_predict_nb_damped_text_cannot_override_strong_gaussian():
    # Gaussian strongly CHANGES; text weakly MERGE — damped (0.5) হলে CHANGES-ই থাকে
    model = {"version": "nb-test", "features": ["test_ratio"], "temperature": 1.0,
             "text_weight": 0.5,
             "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": -0.69, "mean": [0.9], "var": [0.04]},
                        "CHANGES": {"log_prior": -0.69, "mean": [0.1], "var": [0.04]}},
             "text_nb": {"alpha": 1.0, "classes": ["CHANGES", "MERGE"], "totals": [5, 5],
                         "vocab": {"quota": [0, 5], "banner": [0, 3]}}}
    pred = brain.predict_nb(model, {"test_ratio": 0.1, "title": "fix quota banner", "paths": []})
    assert pred["recommendation"] == "CHANGES"
