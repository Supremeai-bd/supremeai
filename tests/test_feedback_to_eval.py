"""#1936: offline categorical projection must never export durable content."""

import json
import socket

import pytest

from scripts.eval import feedback_to_eval as converter


@pytest.mark.parametrize("signal", ["thumbs_down", "correction"])
def test_strong_categorical_feedback_becomes_review_metadata(signal):
    case = converter.convert([{"event_id": 7, "feedback": signal}])[0]
    assert case["source"] == "learning_events"
    assert case["feedback"] == signal
    assert case["requires_review"] is True
    assert case["runnable"] is False
    assert case["prompt"] == case["observed"] == case["expected"] == ""


@pytest.mark.parametrize("signal", ["retry", "regenerate"])
def test_weak_feedback_requires_explicit_opt_in(signal):
    row = {"event_id": 7, "feedback": signal}
    assert converter.convert([row]) == []
    assert converter.convert([row], include_weak=True)[0]["feedback"] == signal


@pytest.mark.parametrize("signal", ["thumbs_up", "follow_up", "unknown", None, [], {}])
def test_nonnegative_or_malformed_durable_feedback_never_falls_back(signal):
    row = {"event_id": 7, "feedback": signal, "rating": "down", "correction": "secret"}
    assert converter.convert([row], include_weak=True) == []


def test_allowlist_excludes_content_identifiers_and_nested_values():
    row = {
        "event_id": "event-sensitive",
        "tenant_id": "tenant-sensitive",
        "session_id": "session-sensitive",
        "request_id": "request-sensitive",
        "feedback": "correction",
        "task_type": "person@example.com",
        "prompt": "private prompt",
        "response": "private response",
        "correction": "private correction",
        "metadata": {"secret": ["private nested"]},
        "unknown": {"api_key": "secret-key"},
    }
    case = converter.convert([row])[0]
    assert set(case) == {
        "case_id",
        "source",
        "feedback",
        "requires_review",
        "runnable",
        "prompt",
        "observed",
        "expected",
        "tags",
        "sanitized",
    }
    output = json.dumps(case)
    for secret in ["sensitive", "private", "person@example.com", "secret-key"]:
        assert secret not in output


def test_identity_is_tenant_scoped_deterministic_and_content_independent():
    a = {"event_id": 7, "tenant_id": "a", "feedback": "thumbs_down"}
    b = {**a, "tenant_id": "b"}
    out = converter.convert([a, {**a, "metadata": {"new": "content"}}, b])
    assert len(out) == 2
    assert out == converter.convert([a, b])
    assert out[0]["case_id"] != out[1]["case_id"]
    assert (
        converter.convert([a])[0]["case_id"]
        != converter.convert([{**a, "feedback": "correction"}])[0]["case_id"]
    )


@pytest.mark.parametrize("identity", [None, True, [], {}, "x" * 257])
def test_unsafe_or_missing_identity_is_not_fabricated(identity):
    assert converter.convert([{"event_id": identity, "feedback": "thumbs_down"}]) == []


def test_request_identity_fallback_and_invalid_tenant():
    assert converter.convert([{"request_id": "r1", "feedback": "thumbs_down"}])
    assert (
        converter.convert([{"event_id": 7, "tenant_id": {}, "feedback": "thumbs_down"}])
        == []
    )


def test_legacy_contract_and_malformed_inputs_remain_safe():
    row = {"feedback_id": "1", "rating": "down", "prompt": "mail a@b.com"}
    out = converter.convert([row, row, None, [], {"rating": []}])
    assert len(out) == 1
    assert out[0]["source"] == "user_feedback"
    assert "[EMAIL]" in out[0]["prompt"]
    assert "requires_review" not in out[0]


def test_projection_is_offline(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("network access forbidden")

    monkeypatch.setattr(socket, "socket", forbidden)
    assert converter.convert([{"event_id": 7, "feedback": "thumbs_down"}])


def test_cli_weak_opt_in_and_jsonl(tmp_path):
    source = tmp_path / "input.jsonl"
    target = tmp_path / "output.jsonl"
    source.write_text(json.dumps({"event_id": 7, "feedback": "retry"}) + "\n")
    assert converter.main(["-i", str(source), "-o", str(target)]) == 0
    assert target.read_text() == ""
    assert (
        converter.main(
            ["-i", str(source), "-o", str(target), "--include-weak-feedback"]
        )
        == 0
    )
    assert json.loads(target.read_text())["feedback"] == "retry"
