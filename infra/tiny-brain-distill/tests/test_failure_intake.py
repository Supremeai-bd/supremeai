"""Failure-trace intake tests — feedback-loop fail-closed contract (issue #2373)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DISTILL_DIR = Path(__file__).resolve().parents[1]
if str(DISTILL_DIR) not in sys.path:
    sys.path.insert(0, str(DISTILL_DIR))

import build_trace_dataset as btd
import ingest_failure_trace as intake


def _record(**overrides) -> dict:
    trace = {
        "trace_id": "failure:live-chat-001",
        "goal": "সার্ভার ডাউন চেক করো",
        "strategy": {"key": "banglish:intent", "steps": ["use_web_search", "use_reasoning"]},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "export",
        "provenance": "failure_loop:live-chat-2026-12-23",
        "verification": {
            "kind": "test",
            "reference": "infra/tiny-brain-distill/tests/test_failure_intake.py",
        },
    }
    trace.update(overrides)
    return trace


def test_missing_or_empty_intake_is_noop(tmp_path) -> None:
    assert intake.load_failure_traces(tmp_path / "nope.jsonl") == []
    empty = tmp_path / "failure_traces.jsonl"
    empty.write_text("", encoding="utf-8")
    assert intake.load_failure_traces(empty) == []


def test_committed_intake_parses() -> None:
    # Committed intake starts empty; it must always parse fail-closed.
    assert intake.load_failure_traces() == []


def test_valid_failure_record_roundtrip(tmp_path) -> None:
    path = tmp_path / "failure_traces.jsonl"
    intake.ingest(_record(), path)
    traces = intake.load_failure_traces(path)
    assert [t["trace_id"] for t in traces] == ["failure:live-chat-001"]
    btd.validate_trace(traces[0], "intake")  # full F2 schema still holds


def test_consentless_record_rejected(tmp_path) -> None:
    path = tmp_path / "failure_traces.jsonl"
    with pytest.raises(btd.DatasetError, match="consent_to_learn"):
        intake.ingest(_record(consent_to_learn=False), path)
    assert not path.exists()  # nothing written


def test_wrong_prefix_rejected(tmp_path) -> None:
    path = tmp_path / "failure_traces.jsonl"
    with pytest.raises(btd.DatasetError, match="trace_id prefix"):
        intake.ingest(_record(trace_id="golden:not-a-failure"), path)
    with pytest.raises(btd.DatasetError, match="provenance"):
        intake.ingest(_record(provenance="some_other_source:x"), path)


def test_duplicate_rejected(tmp_path) -> None:
    path = tmp_path / "failure_traces.jsonl"
    intake.ingest(_record(), path)
    with pytest.raises(btd.DatasetError, match="duplicate"):
        intake.ingest(_record(), path)


def test_retrain_readiness_counts(tmp_path) -> None:
    path = tmp_path / "failure_traces.jsonl"
    path.write_text("", encoding="utf-8")
    status = intake.retrain_readiness(path)
    assert status["ready"] is False and status["traces"] == 0
    assert status["min_threshold"] == intake.MIN_TRACES_TO_RETRAIN
    # Threshold semantics: 50 corrected traces = ready for the Colab retrain.
    with path.open("a", encoding="utf-8") as handle:
        for i in range(intake.MIN_TRACES_TO_RETRAIN):
            handle.write(
                json.dumps(_record(trace_id=f"failure:bulk-{i:03d}"), ensure_ascii=False) + "\n"
            )
    status = intake.retrain_readiness(path)
    assert status["ready"] is True and status["traces"] == intake.MIN_TRACES_TO_RETRAIN
