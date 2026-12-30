"""P2 NB trainer + predict_nb — ops/ci/train_brain_pr_triage.py, brain_pr_triage.predict_nb."""

from __future__ import annotations

import json

from ops.ci import brain_pr_triage as brain
from ops.ci import train_brain_pr_triage as trainer


def _row(label, feats, split, n):
    return {"label": label, "features": feats, "split": split, "pr_number": n,
            "created_at": "2026-12-26T00:00:00Z"}


def _synthetic():
    clean = {"n_files": 2, "additions": 40, "deletions": 5, "churn": 45, "test_ratio": 0.5,
             "admin_path_count": 0, "secret_hits": 0, "title_len": 31, "ci_state": "passed",
             "ci_kind": "", "workflow_touch": False, "docs_only": False,
             "secret_test_only": False, "revert_signal": False, "author_bot": False}
    bad = {**clean, "n_files": 6, "churn": 900, "test_ratio": 0.0, "secret_hits": 1,
           "ci_state": "failed", "title_len": 9}
    rows = []
    for i in range(14):
        rows.append(_row("MERGE", dict(clean), "train", i))
    for i in range(14, 24):
        rows.append(_row("CHANGES", dict(bad), "train", i))
    for i in range(24, 30):
        rows.append(_row("MERGE", dict(clean), "eval", i))
    for i in range(30, 34):
        rows.append(_row("CHANGES", dict(bad), "eval", i))
    return rows


def test_train_and_gate_on_separable_synthetic():
    rows = _synthetic()
    train_rows, eval_rows = trainer.split_rows(rows)
    model = trainer.train_nb([r for r in train_rows if r["features"]])
    assert model["version"] == "brain-pr-triage-nb-v1"
    assert set(model["classes"]) == {"MERGE", "CHANGES"}
    # বাংলা (v12): gate-এ sufficient-data (n_eval≥20) — eval replicated ×3 করে আকার পূরণ।
    metrics = trainer.evaluate(model, eval_rows * 3)
    assert metrics["agreement"] >= 0.85 and metrics["secret_recall"] == 1.0
    report = trainer.gate_report(metrics)
    assert report["passed"] is True and report["checks"]["agreement"] is True


def test_gate_fails_on_low_agreement():
    bad_metrics = {"agreement": 0.4, "close_recall": None, "secret_recall": 0.2,
                   "abstain_rate": 0.1, "close_total": 0, "secret_total": 3, "n_eval": 10}
    report = trainer.gate_report(bad_metrics)
    assert report["passed"] is False and report["checks"]["secret_recall"] is False


def test_gate_sufficient_data_check():
    # বাংলা (v12): run#8 আকৃতি — n_eval=8-এ agreement যাই হোক, gate পাস নয়।
    base = {"agreement": 0.95, "abstain_rate": 0.1, "close_recall": None, "secret_recall": None}
    small = {**base, "n_eval": 8, "per_class_n": {"MERGE": 6, "REVIEW": 2}}
    assert trainer.gate_report(small)["checks"]["sufficient_data"] is False
    thin_class = {**base, "n_eval": 21, "per_class_n": {"MERGE": 20, "REVIEW": 1}}
    assert trainer.gate_report(thin_class)["checks"]["sufficient_data"] is False
    enough = {**base, "n_eval": 25, "per_class_n": {"MERGE": 20, "REVIEW": 5}}
    report = trainer.gate_report(enough)
    assert report["checks"]["sufficient_data"] is True and report["passed"] is True


def test_bootstrap_synth_rows_real_based_and_deterministic():
    # বাংলা (v12): REVIEW bootstrap আসল REVIEW row থেকে (template revert/admin নয়)।
    def r(label, deletions, n):
        return {"label": label, "split": "train", "pr_number": n, "created_at": "2026-12-26T00:00:00Z",
                "features": {"n_files": 3, "additions": 100, "deletions": deletions, "churn": 100 + deletions,
                             "test_ratio": 0.4, "admin_path_count": 0, "secret_hits": 0, "title_len": 40,
                             "ci_state": "passed", "ci_kind": "", "workflow_touch": False, "docs_only": False,
                             "secret_test_only": False, "revert_signal": False, "author_bot": False,
                             "frac_src": 0.5, "frac_ops_ci": 0.2, "frac_docs": 0.1,
                             "dup_basename_count": 0, "sys_path_mutation_count": 0,
                             "new_module_orphan_count": 0, "author": "dev"},
                "title": f"real {label} work {n}", "paths": ["apps/core/x.py"]}
    real = ([r("MERGE", 10, i) for i in range(3)]
            + [r("REVIEW", 500, 10 + i) for i in range(3)]
            + [r("CHANGES", 50, 20)])  # CHANGES pool=1 (<3) → template fallback
    a = trainer.bootstrap_synth_rows(real, 4)
    b = trainer.bootstrap_synth_rows(real, 4)
    assert a == b  # deterministic
    rev = [x for x in a if x["label"] == "REVIEW"]
    assert len(rev) == 4 and all(x["synth_origin"] == "bootstrap" for x in rev)
    assert all(200 <= x["features"]["deletions"] <= 1250 for x in rev)  # আসল বণ্টন থেকে
    assert all(x["features"]["revert_signal"] is False for x in rev)  # template নয়
    chg = [x for x in a if x["label"] == "CHANGES"]
    assert len(chg) == 4 and all(x["synth_origin"] == "template" for x in chg)
    clo = [x for x in a if x["label"] == "CLOSE"]
    assert len(clo) == 4 and all(x["features"]["secret_hits"] >= 1 for x in clo)


def test_calibrate_margin_on_separable_oof():
    rows = _synthetic()
    train_rows, _eval = trainer.split_rows(rows)
    pairs = trainer._fold_pairs(trainer._stratified_folds(train_rows), 0, set())
    chosen, info = trainer.calibrate_margin(pairs)
    assert chosen == 0.20  # separable data-এ সবচেয়ে ছোট margin-ই precision target মেটায়
    assert info["grid"][0]["precision"] == 1.0 and info["grid"][0]["clear_n"] > 0


def test_predict_nb_schema_and_env_model_wiring(tmp_path, monkeypatch):
    rows = _synthetic()
    train_rows, _ = trainer.split_rows(rows)
    model = trainer.train_nb(train_rows)
    clean = rows[0]["features"]
    pred = brain.predict_nb(model, clean)
    assert pred["model_version"] == "brain-pr-triage-nb-v1"
    assert pred["recommendation"] == "MERGE" and 0 <= pred["value"] <= 100
    bad_feats = next(r["features"] for r in rows if r["label"] == "CHANGES")
    assert brain.predict_nb(model, bad_feats)["recommendation"] in ("CHANGES", "CLOSE")

    # env-gated wiring: BRAIN_TRIAGE_NB_MODEL সেট থাকলে predict_pr NB ব্যবহার করে
    model_path = tmp_path / "model.json"
    model_path.write_text(json.dumps(model))
    monkeypatch.setenv("BRAIN_TRIAGE_NB_MODEL", str(model_path))
    meta = {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
            "head": {"ref": "feature/x", "sha": "abc"}, "additions": 40, "deletions": 5}
    files = [{"status": "modified", "filename": "src/a.ts", "additions": 30, "deletions": 5},
             {"status": "modified", "filename": "src/a.test.ts", "additions": 10, "deletions": 0}]
    wired = brain.predict_pr(meta, files, {}, [], {"state": "passed", "kind": ""})
    assert wired["model_version"] == "brain-pr-triage-nb-v1"
    assert wired["features"]["n_files"] == 2
    # env ছাড়া rules default অপরিবর্তিত
    monkeypatch.delenv("BRAIN_TRIAGE_NB_MODEL")
    default = brain.predict_pr(meta, files, {}, [], {"state": "passed", "kind": ""})
    assert default["model_version"] == brain.MODEL_VERSION


def test_trainer_excludes_brain_skip_self_labeled_rows(tmp_path):
    """brain_skip row-এর label brain-এর নিজের — train/eval থেকে বাদ পড়তে হবে।"""
    rows = _synthetic()
    poison = _row("MERGE", dict(rows[24]["features"]), "train", 999)
    poison["brain_skip"] = True
    train_rows, eval_rows = trainer.split_rows(rows + [poison])
    usable = [r for r in train_rows if r.get("features") and r.get("label") and not r.get("brain_skip")]
    assert trainer.train_nb(usable)["params"]["MERGE"]["n"] == 14


def test_evaluate_reports_rules_baseline_and_clear_precision():
    rows = _synthetic()
    train_rows, eval_rows = trainer.split_rows(rows)
    model = trainer.train_nb(train_rows)
    metrics = trainer.evaluate(model, eval_rows)
    assert "rules_agreement" in metrics and "per_class_recall" in metrics
    assert "rules_clear_precision" in metrics and "rules_clear_n" in metrics
    assert metrics["clear_precision"] is not None and metrics["clear_n"] > 0
    assert metrics["per_class_recall"]["MERGE"] == 1.0


def test_predict_nb_margin_abstain_on_ambiguous_features():
    # হাতে-বানানো broad-variance model: x=0.5 দুই class থেকে সমদূরত্বে →
    # posterior প্রায় 50/50 → margin < 0.15 → abstain।
    import math
    model = {"version": "nb-test", "features": ["test_ratio"],
             "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": math.log(0.5), "mean": [0.0], "var": [0.25]},
                        "CHANGES": {"log_prior": math.log(0.5), "mean": [1.0], "var": [0.25]}}}
    pred = brain.predict_nb(model, {"test_ratio": 0.5})
    assert pred["abstain"] is True and pred["tier"] == "uncertain"
    confident = brain.predict_nb(model, {"test_ratio": 0.0})
    assert confident["recommendation"] == "MERGE" and confident["abstain"] is False


def test_vectorize_log_transforms_skewed_counts():
    import math
    vec = brain.vectorize({"churn": 100, "test_ratio": 0.5, "ci_state": "passed"},
                          ["churn", "test_ratio", "ci_state_ord"])
    assert vec[0] == math.log1p(100) and vec[1] == 0.5 and vec[2] == 1.0


def test_author_prior_and_temperature_in_artifact():
    """v4: author_stats artifact-এ থাকে (alice>bob), কিন্তু NB features-এ
    author নেই — একই features-এ alice/bob prediction সমান হয় (collapse রোধ);
    temperature calibration artifact-এ থাকে।"""
    base = {"n_files": 2, "additions": 40, "deletions": 5, "churn": 45, "test_ratio": 0.5,
            "admin_path_count": 0, "secret_hits": 0, "title_len": 31, "ci_state": "passed",
            "ci_kind": "", "workflow_touch": False, "docs_only": False,
            "secret_test_only": False, "revert_signal": False, "author_bot": False,
            "frac_src": 0.5, "frac_ops_ci": 0.0, "frac_docs": 0.0}
    rows = []
    for i in range(12):
        rows.append(_row("MERGE", {**base, "author": "alice"}, "train", i))
    for i in range(12, 24):
        rows.append(_row("CHANGES", {**base, "author": "bob"}, "train", i))
    model = trainer.train_nb(rows)
    assert model["author_stats"]["alice"] > model["author_stats"]["bob"]
    assert "author_merge_rate" not in model["features"]
    assert model["priors"] == "uniform"
    assert model["temperature"] in trainer.TEMPERATURE_GRID
    p_alice = brain.predict_nb(model, {**base, "author": "alice"})
    p_bob = brain.predict_nb(model, {**base, "author": "bob"})
    assert p_alice["recommendation"] == p_bob["recommendation"]
    assert p_alice["model_version"] == "brain-pr-triage-nb-v1"


def test_temperature_softens_confidence():
    import copy
    import math
    model = {"version": "nb-test", "features": ["test_ratio"], "temperature": 1.0,
             "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": math.log(0.5), "mean": [0.0], "var": [0.25]},
                        "CHANGES": {"log_prior": math.log(0.5), "mean": [1.0], "var": [0.25]}}}
    hot = copy.deepcopy(model)
    hot["temperature"] = 4.0
    cold = brain.predict_nb(model, {"test_ratio": 0.0})
    warm = brain.predict_nb(hot, {"test_ratio": 0.0})
    assert warm["confidence"] < cold["confidence"]
    assert warm["recommendation"] == cold["recommendation"] == "MERGE"


def test_teacher_model_breakdown_and_margin_threshold():
    import math
    model = {"version": "nb-test", "features": ["test_ratio"], "temperature": 1.0,
             "margin_threshold": 0.4, "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": math.log(0.5), "mean": [0.0], "var": [0.5]},
                        "CHANGES": {"log_prior": math.log(0.5), "mean": [1.0], "var": [0.5]}}}
    # মাঝামাঝি মান → margin < 0.4 → abstain + uncertain tier
    mid = brain.predict_nb(model, {"test_ratio": 0.45})
    assert mid["abstain"] is True and mid["tier"] == "uncertain"
    rows = [
        {"label": "MERGE", "model": "gemini-flash", "features": {"test_ratio": 0.0}},
        {"label": "REVIEW", "model": "cohere-r", "features": {"test_ratio": 0.0}},
    ]
    metrics = trainer.evaluate(model, rows)
    assert metrics["by_teacher_model"]["gemini-flash"]["agreement"] == 1.0
    assert metrics["by_teacher_model"]["cohere-r"]["agreement"] == 0.0
    assert metrics["by_teacher_model"]["cohere-r"]["labels"] == {"REVIEW": 1}


def test_filter_degenerate_teachers():
    rows = [
        {"label": "REVIEW", "model": "cohere-const"} for _ in range(6)
    ] + [
        {"label": "MERGE", "model": "gemini-real"},
        {"label": "CHANGES", "model": "gemini-real"},
        {"label": "REVIEW", "model": "gemini-real"},
    ]
    kept, dropped = trainer.filter_degenerate_teachers(rows)
    assert dropped == ["cohere-const"]
    assert len(kept) == 3 and all(r["model"] == "gemini-real" for r in kept)


def test_filter_degenerate_panel_constituents():
    # বাংলা (v11/run#8): mixed panel row ("cohere-const, gemini-real") exact-match
    # filter এড়িয়ে যেত — এখন constituent-aware: mixed row filter-এ থাকে (eval
    # honesty), all-degenerate panel বাদ; detection pure-row-ভিত্তিকই থাকে।
    rows = (
        [{"label": "REVIEW", "model": "cohere-const"} for _ in range(6)]
        + [{"label": "MERGE", "model": "gemini-real"} for _ in range(3)]
        + [{"label": "REVIEW", "model": "gemini-real"} for _ in range(3)]
        + [{"label": "REVIEW", "model": "cohere-const, gemini-real"}]
        + [{"label": "REVIEW", "model": "cohere-const, cohere-const"}]
    )
    kept, dropped = trainer.filter_degenerate_teachers(rows)
    assert dropped == ["cohere-const"]
    kept_models = [r["model"] for r in kept]
    assert "cohere-const, gemini-real" in kept_models  # mixed: eval-এ থাকে
    assert "cohere-const, cohere-const" not in kept_models  # all-degenerate: বাদ
    assert "cohere-const" not in kept_models
    mixed = next(r for r in kept if r["model"] == "cohere-const, gemini-real")
    assert trainer.has_degenerate_constituent(mixed, {"cohere-const"}) is True
    assert trainer.has_degenerate_constituent({"model": "gemini-real"}, {"cohere-const"}) is False


def test_trainer_excludes_mixed_panel_rows_from_train(tmp_path):
    """Mixed panel row (degenerate constituent) train থেকে বাদ, eval-এ নয় (v11)।"""
    rows = _synthetic()
    feats = dict(rows[0]["features"])
    for i in range(6):  # pure degenerate cohort — filter বাদ দেবে
        r = _row("REVIEW", dict(feats), "train", 910 + i)
        r["model"] = "cohere-const"
        rows.append(r)
    mixed = _row("REVIEW", dict(feats), "train", 920)  # run#8 #2940 আকৃতির
    mixed["model"] = "cohere-const, gemini-real"
    rows.append(mixed)
    ds = tmp_path / "ds.jsonl"
    ds.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    mo, ro = tmp_path / "m.json", tmp_path / "r.json"
    trainer.main(["--dataset", str(ds), "--model-out", str(mo), "--report-out", str(ro),
                  "--seeds", str(tmp_path / "no_seeds.jsonl")])  # seed-less: count assertion-এর জন্য
    report = json.loads(ro.read_text(encoding="utf-8"))
    assert report["degenerate_teachers_excluded"] == ["cohere-const"]
    assert report["degenerate_rows_excluded"] == 6
    assert report["degenerate_panel_train_excluded"] == 1
    assert report["train_rows"] == 24  # _synthetic train rows only (poison বাদ)
    # বাংলা (v12): CV + calibration report-এ থাকে; synthetic breakdown keys উপস্থিত।
    assert report["cv"]["stratified"]["n"] == 24
    assert report["cv"]["expanding"]["n"] > 0
    assert "calibration" in report and "synthetic_bootstrap_rows" in report
    assert report["checks"]["sufficient_data"] is False  # eval n=10 < min_eval=20 (v12)


def test_synthetic_rows_deterministic_and_train_only():
    a = trainer.synthetic_rows(5)
    b = trainer.synthetic_rows(5)
    assert a == b and len(a) == 20
    assert {r["label"] for r in a} == {"MERGE", "REVIEW", "CHANGES", "CLOSE"}
    assert all(r["split"] == "train" and r["source"] == "synthetic" for r in a)
    close_feats = [r["features"] for r in a if r["label"] == "CLOSE"]
    assert all(f["secret_hits"] >= 1 and f["ci_state"] == "failed" for f in close_feats)


def test_evaluate_excludes_synthetic_and_reports_outcome():
    rows = _synthetic()
    train_rows, eval_rows = trainer.split_rows(rows)
    model = trainer.train_nb(train_rows)
    polluted = eval_rows + trainer.synthetic_rows(3)
    metrics = trainer.evaluate(model, polluted)
    assert metrics["n_eval"] == len(eval_rows)  # synthetic eval-এ গণনা হয় না
    assert "outcome_agreement" in metrics and "outcome_n" in metrics
    with_outcome = [dict(r, outcome="merged") for r in eval_rows]
    m2 = trainer.evaluate(model, with_outcome)
    assert m2["outcome_n"] == len(eval_rows)
    assert 0.0 <= m2["outcome_agreement"] <= 1.0


def test_train_nb_attaches_text_model_when_titles_present():
    rows = []
    for i in range(12):
        rows.append({**_row("MERGE", {"test_ratio": 0.5, "ci_state": "passed"}, "train", i),
                     "title": "fix quota banner honesty", "paths": ["src/quota.ts"]})
    for i in range(12, 24):
        rows.append({**_row("CHANGES", {"test_ratio": 0.5, "ci_state": "passed"}, "train", i),
                     "title": "revert breaking quota change", "paths": ["ops/ci/guard.py"]})
    model = trainer.train_nb(rows)
    assert model.get("text_nb") and "quota" in model["text_nb"]["vocab"]
    feats = {"test_ratio": 0.5, "ci_state": "passed"}
    assert brain.predict_nb(model, {**feats, "title": "fix quota banner",
                                    "paths": ["src/quota.ts"]})["recommendation"] == "MERGE"
    assert brain.predict_nb(model, {**feats, "title": "revert breaking thing",
                                    "paths": ["ops/ci/guard.py"]})["recommendation"] == "CHANGES"
    # title ছাড়া পুরনো rows-এ text model তৈরি হয় না (backward compat)
    plain = trainer.train_nb([_row("MERGE", {"test_ratio": 0.5}, "train", 1),
                              _row("CHANGES", {"test_ratio": 0.6}, "train", 2)] * 6)
    assert "text_nb" not in plain


def test_synthetic_rows_carry_class_titles_for_text_model():
    rows = trainer.synthetic_rows(6)
    assert all(r.get("title") and r.get("paths") for r in rows)
    by_label = {r["label"] for r in rows}
    assert by_label == {"MERGE", "REVIEW", "CHANGES", "CLOSE"}
    changes_titles = " ".join(r["title"] for r in rows if r["label"] == "CHANGES")
    assert "failing" in changes_titles and "revert" in changes_titles


def test_text_model_learns_changes_from_synthetic_titles():
    rows = trainer.synthetic_rows(12)
    classes = ["CHANGES", "CLOSE", "MERGE", "REVIEW"]
    text_model = trainer.train_text_nb(rows, classes)
    assert text_model is not None
    idx = classes.index("CHANGES")
    assert text_model["totals"][idx] > 0  # CHANGES টোকেন শিখেছে (v8 regression guard)
    assert "failing" in text_model["vocab"] and "revert" in text_model["vocab"]


def test_evaluate_reports_ablations_and_row_detail():
    model = {"version": "nb-test", "features": ["test_ratio"], "temperature": 1.0,
             "text_weight": 3.0,
             "classes": ["CHANGES", "MERGE"],
             "params": {"MERGE": {"log_prior": -0.69, "mean": [0.9], "var": [0.04]},
                        "CHANGES": {"log_prior": -0.69, "mean": [0.1], "var": [0.04]}},
             "text_nb": {"alpha": 1.0, "classes": ["CHANGES", "MERGE"], "totals": [5, 5],
                         "vocab": {"quota": [0, 5], "banner": [0, 3]}}}
    rows = [{"label": "CHANGES", "split": "eval", "source": "real",
             "features": {"test_ratio": 0.1}, "title": "fix quota banner",
             "paths": [], "pr_number": 42, "model": "gemini/x"}]
    metrics = trainer.evaluate(model, rows)
    assert metrics["agreement"] == 0.0              # hybrid text-এ ভুল
    assert metrics["gaussian_only_agreement"] == 1.0  # Gaussian একা ঠিক
    assert metrics["text_only_agreement"] == 0.0
    assert metrics["eval_rows"][0]["label"] == "CHANGES"
    assert metrics["eval_rows"][0]["pr_number"] == 42


def test_fit_temperature_uses_real_rows_when_enough():
    model = {"features": ["test_ratio"], "classes": ["A", "B"],
             "params": {"A": {"log_prior": -0.69, "mean": [0.0], "var": [0.01]},
                        "B": {"log_prior": -0.69, "mean": [1.0], "var": [0.01]}}}
    real = [{"label": "A", "source": "real", "features": {"test_ratio": 0.0}}] * 12
    synth = [{"label": "B", "source": "synthetic", "features": {"test_ratio": 0.0}}] * 40
    # আসল rows-এ perfectly separable → সবচেয়ে ছোট temperature; synthetic majority
    # (বিপরীত label) কে filter না করলে temperature বড় হতো।
    assert trainer.fit_temperature(model, real + synth) == trainer.TEMPERATURE_GRID[0]


def test_load_seed_rows_forces_train_only(tmp_path):
    """Seed file-এ split=eval লেখা থাকলেও কোড train-only জোর করে (honesty)।"""
    feats = {"n_files": 2, "additions": 60, "deletions": 15, "churn": 75, "test_ratio": 0.25,
             "admin_path_count": 0, "secret_hits": 1, "title_len": 20, "ci_state": "passed",
             "ci_kind": "", "workflow_touch": False, "docs_only": False,
             "secret_test_only": False, "revert_signal": False, "author_bot": False}
    seed_path = tmp_path / "seeds.jsonl"
    seed_path.write_text(json.dumps(
        {"label": "CHANGES", "features": feats, "split": "eval", "source": "synthetic",
         "pr_number": 123, "title": "fix leaked key", "paths": ["apps/core/config.py"]}) + "\n",
        encoding="utf-8")
    rows = trainer.load_seed_rows(str(seed_path))
    assert len(rows) == 1
    assert rows[0]["split"] == "train"
    assert rows[0]["source"] == "seed"
    assert rows[0]["pr_number"] < 0
    assert trainer.load_seed_rows(str(tmp_path / "missing.jsonl")) == []


def test_main_seeds_counted_in_train_never_eval(tmp_path):
    """main(): seeds train_rows-এ যায়, eval n বাড়ে না (সৎ evaluation)।"""
    dataset = tmp_path / "dataset.jsonl"
    dataset.write_text("".join(json.dumps(r) + "\n" for r in _synthetic()), encoding="utf-8")
    feats = {"n_files": 6, "additions": 700, "deletions": 200, "churn": 900, "test_ratio": 0.0,
             "admin_path_count": 0, "secret_hits": 1, "title_len": 20, "ci_state": "passed",
             "ci_kind": "", "workflow_touch": False, "docs_only": False,
             "secret_test_only": False, "revert_signal": False, "author_bot": False}
    seeds = tmp_path / "seeds.jsonl"
    seeds.write_text("".join(json.dumps(
        {"label": label, "features": feats, "split": "eval",
         "title": f"curated {label.lower()} case", "paths": ["apps/core/config.py"]}) + "\n"
        for label in ("CHANGES", "REVIEW")), encoding="utf-8")
    report_out = tmp_path / "report.json"
    trainer.main(["--dataset", str(dataset), "--model-out", str(tmp_path / "model.json"),
                  "--report-out", str(report_out), "--seeds", str(seeds)])
    report = json.loads(report_out.read_text(encoding="utf-8"))
    assert report["seed_train_rows"] == 2
    assert report["train_rows"] == 26  # 24 real train + 2 seeds, synthetic 0
    assert report["metrics"]["n_eval"] == 10  # শুধু dataset-এর eval rows — seeds নয়


def test_fold_pairs_include_seed_rows_in_train_only():
    """CV fold-train-এ seeds যায় (recipe parity), test fold real-only থাকে।"""
    feats = {"n_files": 2, "additions": 40, "deletions": 5, "churn": 45, "test_ratio": 0.5,
             "admin_path_count": 0, "secret_hits": 0, "title_len": 31, "ci_state": "passed",
             "ci_kind": "", "workflow_touch": False, "docs_only": False,
             "secret_test_only": False, "revert_signal": False, "author_bot": False}
    tr = [_row("MERGE", dict(feats), "train", i) for i in range(6)]
    te = [_row("MERGE", dict(feats), "eval", 100)]
    seed = _row("CHANGES", {**feats, "secret_hits": 1}, "train", -1)
    pairs = trainer._fold_pairs([(tr, te)], 0, set(), [seed])
    model, test_rows = pairs[0]
    assert "CHANGES" in model["classes"]  # seed ছাড়া এই fold-এ CHANGES থাকত না
    assert model["params"]["CHANGES"]["n"] == 1
    assert test_rows == te  # test fold-এ seed নেই
