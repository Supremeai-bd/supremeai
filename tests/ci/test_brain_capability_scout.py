"""Brain capability scout — ops/ci/brain_capability_scout.py।"""

from __future__ import annotations

import json
from pathlib import Path

from ops.ci import brain_capability_scout as scout

REPO_ROOT = Path(__file__).resolve().parents[2]


def _weak_report():
    return {"metrics": {"n_eval": 15, "agreement": 0.5333,
                        "per_class_recall": {"CHANGES": 0.0, "MERGE": 1.0, "REVIEW": 0.0},
                        "secret_recall": 0.5, "secret_total": 4, "close_total": 0},
            "passed": False}


def test_derive_needs_from_weak_report():
    needs = {n["id"] for n in scout.derive_needs(_weak_report(), None, None)}
    assert {"weak_changes_recall", "weak_review_recall", "eval_too_small",
            "low_agreement", "secret_recall_low", "no_close_examples"} <= needs


def test_derive_needs_healthy_report_has_no_derived():
    healthy = {"metrics": {"n_eval": 40, "agreement": 0.9,
                           "per_class_recall": {"CHANGES": 0.8, "MERGE": 0.95, "REVIEW": 0.75},
                           "secret_recall": 1.0, "secret_total": 3, "close_total": 2}}
    derived = [n for n in scout.derive_needs(healthy, None, None) if n["source"] == "derived"]
    assert derived == []


def test_stage2_parse_fail_signal_from_compare():
    # শুধু দুর্বল base model: parse_fail rate 19/24 ≈ 0.79 > 0.30 → signal fire
    weak_only = {"Qwen/Qwen2.5-0.5B-Instruct": {"parse_fail": 19, "leaked_steps": 4, "planned": 1}}
    needs = {n["id"] for n in scout.derive_needs(None, None, weak_only)}
    assert "stage2_parse_fail" in needs
    # ভালো candidate থাকলে (best rate 5/19 ≈ 0.26 ≤ 0.30) → signal নেই (run#10 অবস্থা)
    with_candidate = {**weak_only,
                      "Qwen/Qwen3.5-0.8B": {"parse_fail": 5, "leaked_steps": 7, "planned": 7}}
    needs2 = {n["id"] for n in scout.derive_needs(None, None, with_candidate)}
    assert "stage2_parse_fail" not in needs2


def test_scoring_derived_beats_static_and_is_deterministic():
    catalog = [
        {"id": "static-fit", "name": "Static", "addresses_needs": ["doc_ingestion"],
         "maturity_tier": "established", "url": "https://example.com/s", "kind": "library",
         "integration": "embed-candidate", "risk": "low", "license": "verify", "repo": None, "notes": ""},
        {"id": "derived-fit", "name": "Derived", "addresses_needs": ["weak_changes_recall"],
         "maturity_tier": "trending", "url": "https://example.com/d", "kind": "library",
         "integration": "embed-candidate", "risk": "low", "license": "verify", "repo": None, "notes": ""},
    ]
    needs = scout.derive_needs(_weak_report(), None, None)
    first = scout.score_catalog(catalog, needs)
    second = scout.score_catalog(catalog, needs)
    assert first == second  # deterministic
    assert first[0]["id"] == "derived-fit"  # weight 2.0 > static 1.0


def test_real_catalog_integrity():
    catalog = json.loads((REPO_ROOT / "config" / "brain_capability_catalog.json")
                         .read_text(encoding="utf-8"))
    ids = [e["id"] for e in catalog]
    assert len(ids) == len(set(ids))  # unique
    for e in catalog:
        for field in ("id", "name", "kind", "source", "url", "categories",
                      "addresses_needs", "integration", "risk"):
            assert e.get(field), f"{e.get('id')} missing {field}"
        unknown = set(e["addresses_needs"]) - set(scout.NEEDS)
        assert not unknown, f"{e['id']} addresses unknown needs: {unknown}"


def test_build_report_advisory_and_unmatched_stage2():
    catalog = json.loads((REPO_ROOT / "config" / "brain_capability_catalog.json")
                         .read_text(encoding="utf-8"))
    compare = {"only-model": {"parse_fail": 20, "planned": 1, "leaked_steps": 4}}
    rep = scout.build_report(catalog, _weak_report(), {"agreement": 0.276}, compare)
    assert rep["advisory_only"] is True and rep["hitl_required"] is True
    assert "stage2_parse_fail" in rep["unmatched_needs"]  # catalog-এ এখনো সমাধান নেই — সৎ
    assert "shadow_disagreement" in {n["id"] for n in rep["active_needs"]}
    assert rep["recommendations"], "static needs-এ কিছু recommendation থাকা উচিত"
