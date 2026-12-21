"""Tests for ops/ci/knowledge_inbox_intake.py (Phase 4 quarantine intake)."""

from __future__ import annotations

import json
from pathlib import Path

from ops.ci.knowledge_inbox_intake import MAX_PACKET_BYTES, run_intake, validate_packet_bytes


def _valid_packet() -> dict:
    return {
        "agent_name": "test-agent",
        "domain": "ci",
        "topic": "quarantine-intake",
        "insight": "Validate packets as data before human promotion.",
        "pitfalls": ["Never auto-promote"],
        "reusable_pattern": "sha256-receipt-idempotent-intake",
        "touched_files": ["ops/ci/knowledge_inbox_intake.py"],
        "source": "PR #2628",
        "confidence": "high",
        "provenance": {
            "created_at": "2026-12-21",
            "repo": "Supremeai-bd/supremeai-public",
        },
    }


def test_valid_packet_passes():
    raw = json.dumps(_valid_packet()).encode("utf-8")
    ok, errs, data = validate_packet_bytes("valid-packet.json", raw)
    assert ok is True
    assert errs == []
    assert data is not None


def test_rejects_secret_bearing_packet():
    pkt = _valid_packet()
    pkt["insight"] = "leaked token ghp_1234567890abcdefghij1234567890"
    ok, errs, _ = validate_packet_bytes("secret-leak.json", json.dumps(pkt).encode("utf-8"))
    assert ok is False
    assert "secret_pattern_detected" in errs


def test_rejects_oversized_and_bad_filename():
    big = b"x" * (MAX_PACKET_BYTES + 1)
    ok, errs, _ = validate_packet_bytes("big-packet.json", big)
    assert ok is False
    assert any(e.startswith("exceeds_max_bytes") for e in errs)

    ok2, errs2, _ = validate_packet_bytes("Bad_Name.json", b"{}")
    assert ok2 is False
    assert any(e.startswith("invalid_filename") for e in errs2)


def test_intake_is_idempotent_and_zero_auto_promote(tmp_path: Path):
    src = tmp_path / "knowledge-share"
    inbox = tmp_path / "knowledge-inbox" / "public"
    src.mkdir()
    (src / "sample-packet.json").write_text(json.dumps(_valid_packet()), encoding="utf-8")
    (src / "bad-packet.json").write_text("{not-json", encoding="utf-8")

    r1 = run_intake(src, inbox, dry_run=False)
    assert r1["accepted"] == ["sample-packet.json"]
    assert r1["rejected_count"] == 1
    assert r1["auto_promoted"] == 0
    assert (inbox / "sample-packet.json").is_file()
    assert (inbox / "receipt.json").is_file()

    # Second run must skip duplicate idempotently
    r2 = run_intake(src, inbox, dry_run=False)
    assert r2["accepted"] == []
    assert r2["skipped_duplicate"] == ["sample-packet.json"]
    assert r2["auto_promoted"] == 0
