"""P1 dataset miner — ops/ci/mine_pr_review_dataset.py (offline pure-function tests)."""

from __future__ import annotations

import base64
import json

from ops.ci import mine_pr_review_dataset as miner


def _comment(payload: dict) -> str:
    enc = base64.b64encode(json.dumps(payload).encode()).decode()
    return f"review text\n<!-- ai-pr-review-data:{enc} -->\nmore"


def _payload(rec="MERGE", brain=None, head="abc"):
    return {"diff": "fp123", "ci": "passed", "model": "m1", "head": head,
            "review": {"recommendation": rec, "value": 80, "security_risk": 5},
            "final": {"recommendation": rec, "value": 82, "security_risk": 4},
            "brain": brain}


def test_extract_payload_roundtrip_and_garbage():
    assert miner.extract_payload(_comment(_payload()))["head"] == "abc"
    assert miner.extract_payload("no marker here") is None
    assert miner.extract_payload("<!-- ai-pr-review-data:not-json -->") is None


def test_row_from_payload_label_prefers_final_and_keeps_brain_features():
    brain = {"tier": "clear", "recommendation": "MERGE", "value": 70, "security_risk": 10,
             "confidence": 70, "abstain": False, "reasons": ["ci_passed"],
             "model_version": "brain-pr-triage-rules-v1",
             "features": {"n_files": 2, "churn": 45, "secret_hits": 0}}
    row = miner.row_from_payload("o/r", 7, "2026-12-26T00:00:00Z", _payload("CHANGES", brain))
    assert row["label"] == "CHANGES" and row["panel_value"] == 82
    assert row["features"]["churn"] == 45 and row["brain"]["tier"] == "clear"
    assert miner.row_from_payload("o/r", 7, "t", {"final": {}, "review": {}}) is None


def test_build_dataset_time_split_dedupe_and_agreement():
    brain_ok = {"recommendation": "MERGE", "tier": "clear"}
    brain_bad = {"recommendation": "REVIEW", "tier": "uncertain"}
    rows = []
    for i in range(10):
        rec = "MERGE" if i < 7 else "CHANGES"
        brain = brain_ok if i == 0 else (brain_bad if i == 8 else None)
        rows.append(miner.row_from_payload("o/r", i + 1, f"2026-12-{i + 1:02d}T00:00:00Z",
                                           _payload(rec, brain, head=f"h{i}")))
    rows.append(miner.row_from_payload("o/r", 1, "2026-12-11T00:00:00Z",
                                       _payload("MERGE", brain_ok, head="h0")))  # dup head, later wins
    ds = miner.build_dataset(rows, eval_fraction=0.2)
    s = ds["summary"]
    assert s["total"] == 10 and s["train"] == 8 and s["eval"] == 2
    assert s["label_counts"] == {"MERGE": 7, "CHANGES": 3}
    assert s["with_brain_prediction"] == 2 and s["brain_agree"] == 1
    assert s["brain_agree_rate"] == 0.5
    # time-split: eval-এর created_at train-এর চেয়ে পরে
    assert min(r["created_at"] for r in ds["eval"]) >= max(r["created_at"] for r in ds["train"])


def test_fetch_rows_with_fake_transport():
    cm_body = _comment(_payload("REVIEW"))
    calls = []

    def fake_get(url, token):
        calls.append(url)
        if "/pulls?" in url:
            return [{"number": 11}, {"number": 12}] if url.endswith("page=1") else []
        if "/issues/11/comments" in url:
            return [{"body": cm_body, "created_at": "2026-12-26T01:00:00Z"}, {"body": "plain"}]
        return []

    rows = miner.fetch_rows("o/r", "tok", max_prs=10, get_json=fake_get, get_text=lambda u, t: "")
    assert len(rows) == 1 and rows[0]["pr_number"] == 11 and rows[0]["label"] == "REVIEW"
    assert all("api.github.com" in u for u in calls)


def test_fetch_rows_enriches_historical_row_with_real_features():
    """প্রাক-P0 payload-এ brain.features নেই → meta+files fetch করে features বসে।"""
    cm_body = _comment(_payload("MERGE", brain=None))

    def fake_get(url, token):
        if "/pulls?" in url:
            return [{"number": 21}] if url.endswith("page=1") else []
        if "/pulls/21/files" in url:
            return [{"filename": "src/a.ts", "status": "modified", "additions": 30, "deletions": 5},
                    {"filename": "src/a.test.ts", "status": "modified", "additions": 10, "deletions": 0}]
        if url.endswith("/pulls/21"):
            return {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
                    "additions": 40, "deletions": 5, "head": {"sha": "abc"}}
        if "/issues/21/comments" in url:
            return [{"body": cm_body, "created_at": "2026-12-20T01:00:00Z"}]
        return []

    rows = miner.fetch_rows("o/r", "tok", max_prs=5, get_json=fake_get, get_text=lambda u, t: "")
    assert len(rows) == 1 and rows[0]["enriched"] is True
    feats = rows[0]["features"]
    assert feats["n_files"] == 2 and feats["churn"] == 45 and feats["test_ratio"] == 0.5
    assert feats["ci_state"] == "passed"  # payload ci string থেকে


def test_scan_diff_leaks_finds_secret_paths_only():
    diff = ("diff --git a/src/a.ts b/src/a.ts\n+x=1\n"
            "diff --git a/ops/key.py b/ops/key.py\n+token = 'ghp_1234567890abcdefghijklmnopqrstuvwx'\n")
    assert miner.scan_diff_leaks(diff) == ["ops/key.py"]
    assert miner.scan_diff_leaks("diff --git a/src/a.ts b/src/a.ts\n+x=1\n") == []


def test_enrichment_v2_secret_scan_fills_secret_hits():
    cm_body = _comment(_payload("CHANGES", brain=None))

    def fake_get(url, token):
        if "/pulls?" in url:
            return [{"number": 31}] if url.endswith("page=1") else []
        if "/pulls/31/files" in url:
            return [{"filename": "ops/key.py", "status": "modified", "additions": 3, "deletions": 0}]
        if url.endswith("/pulls/31"):
            return {"title": "chore: config tweak v2", "user": {"login": "dev"},
                    "additions": 3, "deletions": 0, "head": {"sha": "def"}}
        if "/issues/31/comments" in url:
            return [{"body": cm_body, "created_at": "2026-12-21T01:00:00Z"}]
        return []

    fake_diff = ("diff --git a/ops/key.py b/ops/key.py\n"
                 "+token = 'ghp_1234567890abcdefghijklmnopqrstuvwx'\n")
    rows = miner.fetch_rows("o/r", "tok", max_prs=5, get_json=fake_get,
                            get_text=lambda u, t: fake_diff)
    assert rows[0]["features"]["secret_hits"] == 1
    assert rows[0]["features"]["secret_test_only"] is False


def test_outcome_label_from_pr_state():
    assert miner.outcome_of({"state": "closed", "merged_at": "2026-12-26T00:00:00Z"}) == "merged"
    assert miner.outcome_of({"state": "closed", "merged_at": None}) == "closed"
    assert miner.outcome_of({"state": "open", "merged_at": None}) == "open"


def test_fetch_rows_carries_outcome():
    cm_body = _comment(_payload("MERGE"))

    def fake_get(url, token):
        if "/pulls?" in url:
            return ([{"number": 41, "state": "closed", "merged_at": "2026-12-26T00:00:00Z"}]
                    if url.endswith("page=1") else [])
        if "/pulls/41/files" in url:
            return []
        if url.endswith("/pulls/41"):
            return {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
                    "additions": 5, "deletions": 1, "head": {"sha": "x"}}
        if "/issues/41/comments" in url:
            return [{"body": cm_body, "created_at": "2026-12-26T01:00:00Z"}]
        return []

    rows = miner.fetch_rows("o/r", "tok", max_prs=5, get_json=fake_get, get_text=lambda u, t: "")
    assert rows[0]["outcome"] == "merged"
    ds = miner.build_dataset(rows)
    assert ds["summary"]["outcome_counts"] == {"merged": 1}


def test_enrichment_fills_title_paths_and_preserves_payload_features():
    brain_payload = {"tier": "clear", "recommendation": "MERGE",
                     "features": {"n_files": 2, "churn": 45, "secret_hits": 0}}
    cm_body = _comment(_payload("MERGE", brain=brain_payload))

    def fake_get(url, token):
        if "/pulls?" in url:
            return [{"number": 51, "state": "closed", "merged_at": None}] if url.endswith("page=1") else []
        if "/pulls/51/files" in url:
            return [{"filename": "src/quota.ts", "status": "modified", "additions": 30, "deletions": 5}]
        if url.endswith("/pulls/51"):
            return {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
                    "additions": 30, "deletions": 5, "head": {"sha": "z"}}
        if "/issues/51/comments" in url:
            return [{"body": cm_body, "created_at": "2026-12-26T01:00:00Z"}]
        return []

    rows = miner.fetch_rows("o/r", "tok", max_prs=5, get_json=fake_get, get_text=lambda u, t: "")
    assert rows[0]["title"] == "fix(chat): quota banner honesty"
    assert rows[0]["paths"] == ["src/quota.ts"]
    assert rows[0]["features"]["churn"] == 45  # payload features preserved


def test_failure_rows_capture_only_brain_disagreements():
    dataset = {"train": [
        {"label": "CHANGES", "brain": {"recommendation": "MERGE"}, "pr_number": 7,
         "repo": "o/r", "model": "gemini/x", "title": "fix quota"},
        {"label": "MERGE", "brain": {"recommendation": "MERGE"}, "pr_number": 8}],
        "eval": [{"label": "MERGE", "brain": {"recommendation": "CHANGES"},
                  "pr_number": 9, "repo": "o/r", "model": "gemini/x"}]}
    rows = miner.failure_rows(dataset)
    assert [r["pr_number"] for r in rows] == [7, 9]
    assert rows[0]["failure_kind"] == "brain_disagree"
    assert rows[0]["brain_prediction"] == "MERGE" and rows[0]["label"] == "CHANGES"
    assert rows[1]["split"] == "eval"
