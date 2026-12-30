"""Capability onboarding — brain প্রস্তাব → admin সিদ্ধান্ত → staging install।"""

from __future__ import annotations

import pytest

from core.self_evolution import capability_onboarding as onb

NOW = "2026-12-30T00:00:00Z"

ELIGIBLE = {"id": "ok-entry", "name": "OK", "kind": "agent-skill", "license": "MIT",
            "risk": "low", "trust_tier": "official", "install_mode": "skill-manifest",
            "url": "https://example.com/ok", "repo": "o/ok", "addresses_needs": ["skill_authoring"]}
BLOCKED = {"id": "blocked-entry", "name": "Blocked", "kind": "library", "license": "verify",
           "risk": "high", "trust_tier": "community", "install_mode": "dependency-proposal",
           "url": "https://example.com/b", "repo": "o/b", "addresses_needs": ["web_collection"]}


def _rec(entry, score=1.0):
    return {"id": entry["id"], "score": score, "matched_needs": entry["addresses_needs"]}


def test_safety_assessment_gates():
    assert onb.safety_assessment(ELIGIBLE)["eligible"] is True
    s = onb.safety_assessment(BLOCKED)
    assert s["eligible"] is False
    assert len(s["blockers"]) == 3  # license + risk + trust


def test_make_proposals_dedupes_pending_and_approved():
    catalog = [ELIGIBLE, BLOCKED]
    first = onb.make_proposals([_rec(ELIGIBLE)], catalog, [], NOW)
    again = onb.make_proposals([_rec(ELIGIBLE)], catalog, first, NOW)
    assert len(first) == 1 and first[0]["status"] == "pending"
    assert again == []  # pending থাকলে re-propose হয় না
    rejected = [{**first[0], "status": "rejected"}]
    reproposed = onb.make_proposals([_rec(ELIGIBLE)], catalog, rejected, NOW)
    assert len(reproposed) == 1  # rejected হলে আবার প্রস্তাব করা যায়


def test_decide_requires_override_for_blocked():
    rows = onb.make_proposals([_rec(BLOCKED)], [BLOCKED], [], NOW)
    with pytest.raises(ValueError, match="override"):
        onb.decide(rows, rows[0]["id"], True, "admin@x", now=NOW)
    decided = onb.decide(rows, rows[0]["id"], True, "admin@x",
                         override_reason="license checked manually", now=NOW)
    assert decided["status"] == "approved" and decided["override_reason"]
    with pytest.raises(ValueError, match="already decided"):
        onb.decide(rows, rows[0]["id"], False, "admin@x", now=NOW)
    with pytest.raises(KeyError):
        onb.decide(rows, "prop-9999-nope", True, "admin@x", now=NOW)


def test_apply_installs_registers_staging_and_marks_installed():
    rows = onb.make_proposals([_rec(ELIGIBLE)], [ELIGIBLE], [], NOW)
    onb.decide(rows, rows[0]["id"], True, "admin@x", now=NOW)
    staging = {"registered": []}
    result = onb.apply_installs(rows, staging, NOW)
    assert result == {"installed": 1, "skipped_ineligible": 0}
    assert staging["registered"][0]["entry_id"] == "ok-entry"
    assert staging["registered"][0]["install_mode"] == "skill-manifest"
    assert rows[0]["installed_at"] == NOW
    # দ্বিতীয়বার install = no-op (idempotent)
    assert onb.apply_installs(rows, staging, NOW)["installed"] == 0


def test_store_roundtrip(tmp_path):
    rows = onb.make_proposals([_rec(ELIGIBLE)], [ELIGIBLE], [], NOW)
    path = str(tmp_path / "props.jsonl")
    onb.save_store(path, rows)
    assert onb.load_store(path) == rows
    assert onb.load_store(str(tmp_path / "missing.jsonl")) == []
