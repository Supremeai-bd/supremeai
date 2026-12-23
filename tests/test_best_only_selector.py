"""Tests for the best-only knowledge selector → Tiny Brain ingestion slice (Refs #5).

# বাংলা মন্তব্য: Issue #5-এর "best selected knowledge শুধু Tiny Brain-এ যাবে"
# নীতিটা এখানে প্রমাণ করা হয় — status/confidence/schema gate, secret-scan,
# dedup, domain-diversity cap, deterministic ranking ও fail-closed candidate
# output। কোনো network বা Supabase দরকার নেই — সব stdlib।
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo-root import path, one-liner

from ops.knowledge.best_only_selector import (
    OUTPUT_RECORD_STATUS,
    build_tiny_brain_slice,
    load_rows,
    select_best,
    write_slice,
)


def _record(**overrides):
    base = {
        "status": "promoted",
        "domain": "deployment",
        "topic": "health route must exist before first deploy",
        "insight": "Platform health probe fails the whole deploy when the route is added late.",
        "reusable_pattern": "Wire platform-required routes in the bootstrap commit",
        "source": "supremeai-public PR #12",
        "confidence": 0.9,
    }
    base.update(overrides)
    return base


def test_promoted_only_selection():
    selected, rejected, summary = select_best([_record()])
    assert len(selected) == 1
    assert rejected == {}
    assert summary["considered"] == 1


def test_pending_verification_never_passes():
    # বাংলা: best-only — unverified জ্ঞান Tiny Brain-এ যাবে না।
    selected, rejected, _ = select_best([_record(status="pending_verification")])
    assert selected == []
    assert rejected == {"status_not_promoted": 1}


def test_missing_status_fails_closed():
    selected, rejected, _ = select_best([{k: v for k, v in _record().items() if k != "status"}])
    assert selected == []
    assert rejected == {"status_not_promoted": 1}


def test_secret_in_insight_rejected():
    # বাংলা: নিচের 'sk-...' মানটা deterministic dummy test fixture —
    # বাস্তব credential নয় (AI PR review ফ্ল্যাগের জবাব)।
    selected, rejected, _ = select_best([_record(insight="use token sk-abcdefghijklmnopqrs1234 for deploy")])
    assert selected == []
    assert rejected == {"secret_detected": 1}


def test_duplicate_content_rejected():
    dup = _record(source="supremeai-public PR #99")  # ভিন্ন source, একই জ্ঞান
    selected, rejected, _ = select_best([_record(), dup])
    assert len(selected) == 1
    assert rejected == {"duplicate": 1}


def test_confidence_below_threshold_rejected():
    selected, rejected, _ = select_best([_record(confidence=0.5)])
    assert selected == []
    assert rejected == {"confidence_below_threshold": 1}


def test_missing_confidence_fails_closed():
    rec = _record()
    rec.pop("confidence")
    selected, rejected, _ = select_best([rec])
    assert selected == []
    assert rejected == {"confidence_invalid": 1}


def test_confidence_out_of_range_rejected():
    selected, rejected, _ = select_best([_record(confidence=1.5)])
    assert selected == []
    assert rejected == {"confidence_invalid": 1}


def test_missing_required_text_field_rejected():
    rec = _record()
    rec.pop("reusable_pattern")
    selected, rejected, _ = select_best([rec])
    assert selected == []
    assert rejected == {"missing_fields": 1}


def test_domain_cap_keeps_diversity():
    # বাংলা: এক domain ভরে গিয়ে অন্য জ্ঞান বাদ যাবে না।
    batch = [
        _record(domain="deployment", topic=f"topic-{i}", confidence=0.95)
        for i in range(4)
    ] + [_record(domain="security", topic="sec-topic", confidence=0.8)]
    selected, rejected, _ = select_best(batch, domain_cap=3)
    domains = {rec["domain"] for rec in selected}
    assert len(selected) == 4
    assert sum(1 for rec in selected if rec["domain"] == "deployment") == 3
    assert domains == {"deployment", "security"}
    assert rejected == {"domain_cap": 1}


def test_deterministic_ranking_confidence_then_topic():
    batch = [
        _record(topic="bbb", confidence=0.8),
        _record(topic="aaa", confidence=0.8),
        _record(topic="zzz", confidence=0.95),
    ]
    selected, _, _ = select_best(batch)
    assert [rec["topic"] for rec in selected] == ["zzz", "aaa", "bbb"]


def test_max_selected_reports_honest_remainder():
    batch = [_record(topic=f"t{i}", confidence=0.9) for i in range(5)]
    selected, rejected, _ = select_best(batch, max_selected=3)
    assert len(selected) == 3
    assert rejected == {"max_selected": 1}


def test_max_selected_exact_fit_is_not_a_rejection():
    batch = [_record(topic=f"t{i}", confidence=0.9) for i in range(3)]
    selected, rejected, _ = select_best(batch, max_selected=3)
    assert len(selected) == 3
    assert rejected == {}


def test_slice_records_stay_fail_closed_candidates():
    selected, _, _ = select_best([_record()])
    slice_rows = build_tiny_brain_slice(selected)
    assert slice_rows[0]["status"] == OUTPUT_RECORD_STATUS == "candidate"
    assert slice_rows[0]["kind"] == "tiny_brain_knowledge_candidate"
    assert len(slice_rows[0]["content_sha256"]) == 64


def test_slice_rejects_trusted_status_override():
    with pytest.raises(ValueError):
        build_tiny_brain_slice([{"status": "trusted"}])


def test_write_and_load_jsonl_roundtrip(tmp_path):
    selected, _, _ = select_best([_record(), _record(domain="security", topic="other topic")])
    out = tmp_path / "slice.jsonl"
    written = write_slice(selected, out)
    assert written == 2
    loaded = load_rows(out)
    assert loaded == selected


def test_load_rows_accepts_json_array(tmp_path):
    src = tmp_path / "records.json"
    src.write_text(json.dumps([_record()]), encoding="utf-8")
    assert len(load_rows(src)) == 1


def test_summary_rejection_counts_are_honest():
    batch = [
        _record(),
        _record(status="pending_verification"),
        _record(topic="dup one"),
        _record(topic="dup one"),  # duplicate of previous
        _record(confidence=0.1),
        "not-a-mapping",
    ]
    _, rejected, summary = select_best(batch)
    assert summary["considered"] == 6
    assert summary["selected"] == 2
    assert rejected == {
        "status_not_promoted": 1,
        "duplicate": 1,
        "confidence_below_threshold": 1,
        "invalid_type": 1,
    }
    assert sorted(rejected) == sorted(summary["rejected"])


def test_load_rows_accepts_single_object_packet(tmp_path):
    """বাংলা: বাস্তব knowledge-share packet (single JSON object) CLI-তে চলা আবশ্যক।

    Regression: ops/ci/knowledge_share/tiny-brain-#4.json-এর মতো single-object
    ফাইল আগের load_rows-এ JSONDecodeError দিত — fail-closed নীতি ঠিক থাকলেও
    বাস্তব ইনপুট ফরম্যাট না চিনলে pipeline ব্যবহার-অযোগ্য হয়।
    """
    src = tmp_path / "packet.json"
    src.write_text(json.dumps(_record(), indent=2), encoding="utf-8")
    rows = load_rows(src)
    assert len(rows) == 1
    assert rows[0]["topic"] == _record()["topic"]


def test_load_rows_jsonl_still_works(tmp_path):
    """বাংলা: single-object যোগ হলেও JSONL fallback অটুট থাকা বাধ্যতামূলক।"""
    src = tmp_path / "records.jsonl"
    src.write_text(
        json.dumps(_record()) + "\n" + json.dumps(_record(topic="second")) + "\n",
        encoding="utf-8",
    )
    rows = load_rows(src)
    assert len(rows) == 2
    assert rows[1]["topic"] == "second"
