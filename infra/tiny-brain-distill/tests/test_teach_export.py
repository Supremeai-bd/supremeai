"""Teach-packet export tests — Slow Gear bridge fail-closed contract (issue #3306)."""

from __future__ import annotations

import json
from pathlib import Path

import export_teach_packets as export
import pytest


def _packet_row(packet_id: str, *, goal_fp: str, strategy_fp: str = "", category: str = "planning") -> dict:
    return {
        "id": packet_id,
        "policy_context": {
            "status": "verified_live",
            "teacher_agent": "zai-studio-agent",
            "category": category,
            "goal_fingerprint": goal_fp,
            "strategy_sha256": strategy_fp,
            "strategy": {"key": "exam_study_planner", "steps": ["gather_topics", "prioritize_by_weight"]},
        },
        "evidence": [{"kind": "test", "reference": "ci:run-42"}],
    }


def _goal_fp(goal: str) -> str:
    return __import__("hashlib").sha256(" ".join(goal.casefold().split()).encode("utf-8")).hexdigest()


def _monkey_store(monkeypatch: pytest.MonkeyPatch, packets: list[dict], experience_rows: list[dict]) -> None:
    calls: list[tuple[str, str]] = []

    def fake_request(method: str, path: str, params: str, payload=None):
        calls.append((method, path))
        if "task_type=eq.brain_teach_packet" in params and "status=eq.verified_live" in params:
            return packets
        if "task_type=eq.problem_solving_experience" in params:
            return experience_rows
        return []

    monkeypatch.setattr(export, "_request", fake_request)
    return calls


def test_export_writes_f2_trace_with_matching_fingerprint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    goal = "help me organize my study plan for exams"
    packets = [_packet_row("11111111-1111-4111-8111-111111111111", goal_fp=_goal_fp(goal), strategy_fp="a" * 64)]
    _monkey_store(monkeypatch, packets, [])
    goals = tmp_path / "goals.jsonl"
    goals.write_text(json.dumps({"packet_id": "11111111-1111-4111-8111-111111111111", "goal": goal}), encoding="utf-8")
    out = tmp_path / "teacher_traces.jsonl"
    summary = export.export(out, goals)
    assert summary["written"] == 1
    trace = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert trace["trace_id"].startswith("teach:")
    assert trace["provenance"].startswith("teach_loop:")
    assert trace["source_kind"] == "export"
    assert trace["consent_to_learn"] is True
    assert trace["verified"] is True
    from build_trace_dataset import validate_trace

    validate_trace(trace, "test")  # F2 SSOT — নীরবে পাস করতেই হবে


def test_export_skips_fingerprint_mismatch_and_demoted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    goal = "help me organize my study plan for exams"
    good = _packet_row("22222222-2222-4222-8222-222222222222", goal_fp=_goal_fp(goal), strategy_fp="a" * 64)
    stale = _packet_row("33333333-3333-4333-8333-333333333333", goal_fp="f" * 64, strategy_fp="b" * 64)
    demoted_strategy = _packet_row(
        "44444444-4444-4444-8444-444444444444", goal_fp=_goal_fp("another teaching goal")
    )
    demoted_strategy["policy_context"]["strategy_sha256"] = "c" * 64
    experience_rows = [{"policy_context": {"strategy_sha256": "c" * 64}, "outcome": "failure"}]
    _monkey_store(monkeypatch, [good, stale, demoted_strategy], experience_rows)
    goals = tmp_path / "goals.jsonl"
    goals.write_text(
        "\n".join([
            json.dumps({"packet_id": "22222222-2222-4222-8222-222222222222", "goal": goal}),
            json.dumps({"packet_id": "33333333-3333-4333-8333-333333333333", "goal": "stale goal"}),
            json.dumps({"packet_id": "44444444-4444-4444-8444-444444444444", "goal": "another teaching goal"}),
        ]),
        encoding="utf-8",
    )
    out = tmp_path / "teacher_traces.jsonl"
    summary = export.export(out, goals)
    assert summary["written"] == 1
    assert summary["demoted"] == 1
    assert summary["rejected"] == 1
    lines = [line for line in out.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 1
    assert json.loads(lines[0])["goal"] == goal


def test_export_without_store_is_honest_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("BRAIN_REPORT_WRITER_KEY", raising=False)
    summary = export.export(tmp_path / "teacher_traces.jsonl", None)
    assert summary["written"] == 0 and summary["total"] == 0
