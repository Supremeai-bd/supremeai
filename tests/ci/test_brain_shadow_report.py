"""Shadow report aggregation — ops/ci/brain_shadow_report.py (pure-function tests)."""

from ops.ci import brain_shadow_report as report


def _row(pr, brain_rec, panel_rec, agree, tier="uncertain", abstain=False, version="rules-v1"):
    return {"repo": "o/r", "pr_number": pr, "brain_recommendation": brain_rec,
            "panel_recommendation": panel_rec, "agree": agree, "brain_tier": tier,
            "brain_abstain": abstain, "model_version": version}


def test_summarize_agreement_and_buckets():
    rows = [_row(1, "MERGE", "MERGE", True),
            _row(2, "MERGE", "CHANGES", False, tier="clear"),
            _row(3, "REVIEW", None, None, abstain=True),
            _row(4, "CHANGES", "CHANGES", True, tier="risky", version="nb-v1")]
    s = report.summarize(rows)
    assert s["total_rows"] == 4 and s["labeled_rows"] == 3
    assert s["overall_agreement_rate"] == round(2 / 3, 4)
    rules = s["by_model"]["rules-v1"]
    assert rules["n"] == 3 and rules["labeled"] == 2 and rules["agree"] == 1
    assert rules["agreement_rate"] == 0.5 and rules["abstain_rate"] == round(1 / 3, 4)
    assert rules["tier_counts"] == {"uncertain": 2, "clear": 1}
    assert s["by_model"]["nb-v1"]["agreement_rate"] == 1.0
    assert s["disagreements_sample"][0]["pr_number"] == 2


def test_summarize_empty_and_unlabeled():
    s = report.summarize([_row(9, "MERGE", None, None)])
    assert s["labeled_rows"] == 0 and s["overall_agreement_rate"] is None
    assert report.summarize([])["total_rows"] == 0
