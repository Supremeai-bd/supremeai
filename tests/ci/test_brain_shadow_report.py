"""Shadow report aggregation — ops/ci/brain_shadow_report.py (pure-function tests)."""

from ops.ci import brain_shadow_report as report


def _row(pr, brain_rec, panel_rec, agree, tier="uncertain", abstain=False, version="rules-v1",
         confidence=60):
    return {"repo": "o/r", "pr_number": pr, "brain_recommendation": brain_rec,
            "panel_recommendation": panel_rec, "agree": agree, "brain_tier": tier,
            "brain_abstain": abstain, "model_version": version, "brain_confidence": confidence}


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


def test_summarize_clear_precision_and_calibration_bins():
    # বাংলা (v13): clear-precision = tier=clear-দের মধ্যে panel সত্যিই MERGE বলেছে কিনা;
    # calibration bins = confidence band অনুযায়ী agree rate (confidence বিশ্বাসযোগ্য কিনা)।
    rows = [_row(1, "MERGE", "MERGE", True, tier="clear", confidence=95),
            _row(2, "MERGE", "MERGE", True, tier="clear", confidence=90),
            _row(3, "MERGE", "REVIEW", False, tier="clear", confidence=88),
            _row(4, "REVIEW", "REVIEW", True, tier="uncertain", confidence=60),
            _row(5, "CHANGES", "MERGE", False, tier="risky", confidence=50)]
    b = report.summarize(rows)["by_model"]["rules-v1"]
    assert b["clear_labeled"] == 3 and b["clear_agree"] == 2
    assert b["clear_precision"] == round(2 / 3, 4)
    bins = {x["range"]: x for x in b["calibration_bins"]}
    assert bins["85-100"] == {"range": "85-100", "n_labeled": 3, "agree_rate": round(2 / 3, 4)}
    assert bins["55-69"] == {"range": "55-69", "n_labeled": 1, "agree_rate": 1.0}
    assert bins["0-54"] == {"range": "0-54", "n_labeled": 1, "agree_rate": 0.0}
    assert bins["70-84"]["n_labeled"] == 0 and bins["70-84"]["agree_rate"] is None
