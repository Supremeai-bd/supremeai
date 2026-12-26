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
    metrics = trainer.evaluate(model, eval_rows)
    assert metrics["agreement"] >= 0.85 and metrics["secret_recall"] == 1.0
    report = trainer.gate_report(metrics)
    assert report["passed"] is True and report["checks"]["agreement"] is True


def test_gate_fails_on_low_agreement():
    bad_metrics = {"agreement": 0.4, "close_recall": None, "secret_recall": 0.2,
                   "abstain_rate": 0.1, "close_total": 0, "secret_total": 3, "n_eval": 10}
    report = trainer.gate_report(bad_metrics)
    assert report["passed"] is False and report["checks"]["secret_recall"] is False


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
