"""Roadmap M7 (2026-12-29): Tiny Brain memory governance policy tests.

`memory_governance.py` হলো memory lifecycle policy-র SSOT: evidence-ভিত্তিক
promotion, conflict/stale quarantine, success-delta quality metric।
(ai_memory_write_guard.py হলো WRITE-PATH authorization — আলাদা সীমানা।)
Path-loaded — agents প্যাকেজের eager sqlalchemy chain এই pure মডিউলে ঢুকবে না।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_SPEC_PATH = REPO / "apps" / "core" / "agents" / "runtime" / "memory_governance.py"

_spec = importlib.util.spec_from_file_location("audit_memory_governance", _SPEC_PATH)
mg = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("audit_memory_governance", mg)
_spec.loader.exec_module(mg)

MemoryGovernor = mg.MemoryGovernor
MemoryGovernanceTier = mg.MemoryGovernanceTier
QuarantineReason = mg.QuarantineReason
TaskEvidence = mg.TaskEvidence


def make_governor() -> MemoryGovernor:
    return MemoryGovernor(now_fn=lambda: 1_000.0)


def test_promotion_requires_minimum_evidence():
    gov = make_governor()
    gov.admit_candidate("m1", "deploy needs blue-green preflight")
    decision = gov.evaluate_promotion("m1")
    assert decision.allowed is False
    assert "insufficient evidence" in decision.reason
    assert gov.records["m1"].tier is MemoryGovernanceTier.CANDIDATE


def test_promotion_requires_success_delta_and_rubric():
    gov = make_governor()
    gov.admit_candidate("m2", "prefer redis chain cooldown rotation")
    gov.attach_evidence("m2", TaskEvidence(task_id="T01", task_success=True, success_delta=0.01, rubric_score=0.9))
    gov.attach_evidence("m2", TaskEvidence(task_id="T02", task_success=True, success_delta=0.01, rubric_score=0.95))
    decision = gov.evaluate_promotion("m2")
    assert decision.allowed is False
    assert "success delta" in decision.reason

    gov.attach_evidence("m2", TaskEvidence(task_id="T03", task_success=True, success_delta=0.20, rubric_score=0.9))
    decision2 = gov.evaluate_promotion("m2")
    assert decision2.allowed is True
    assert gov.records["m2"].tier is MemoryGovernanceTier.TRUSTED


def test_failed_task_evidence_blocks_promotion():
    gov = make_governor()
    gov.admit_candidate("m3", "kaggle pool rebalance rule")
    gov.attach_evidence("m3", TaskEvidence(task_id="T04", task_success=True, success_delta=0.3, rubric_score=0.9))
    gov.attach_evidence("m3", TaskEvidence(task_id="T05", task_success=False, success_delta=-0.1, rubric_score=0.2))
    decision = gov.evaluate_promotion("m3")
    assert decision.allowed is False
    assert "failed task" in decision.reason


def test_quarantined_memory_cannot_promote():
    gov = make_governor()
    gov.admit_candidate("m4", "stale routing claim")
    gov.attach_evidence("m4", TaskEvidence(task_id="T06", task_success=True, success_delta=0.3, rubric_score=0.9))
    gov.attach_evidence("m4", TaskEvidence(task_id="T07", task_success=True, success_delta=0.3, rubric_score=0.9))
    gov.quarantine("m4", reason=QuarantineReason.FAILED_VERIFICATION, detail="verifier verdict negative")
    decision = gov.evaluate_promotion("m4")
    assert decision.allowed is False
    assert "quarantined" in decision.reason


def test_conflict_quarantine_requires_conflicting_ids():
    gov = make_governor()
    gov.admit_candidate("m5", "claim A")
    with pytest.raises(ValueError, match="conflicting_ids"):
        gov.quarantine("m5", reason=QuarantineReason.CONFLICT, detail="no ids given")


def test_auto_quarantine_scan_stale():
    gov = make_governor()
    gov.admit_candidate("old", "old advice")
    gov.records["old"].staleness_days = 90
    gov.admit_candidate("fresh", "current advice")
    decisions = gov.auto_quarantine_scan()
    assert any(d.reason is QuarantineReason.STALE for d in decisions)
    assert gov.records["old"].tier is MemoryGovernanceTier.QUARANTINED
    # বাংলা: বাসি না হওয়া candidate স্পর্শ হয় না।
    assert gov.records["fresh"].tier is MemoryGovernanceTier.CANDIDATE


def test_auto_quarantine_conflict_between_two_live_records():
    gov = make_governor()
    gov.admit_candidate("a", "claim A")
    gov.admit_candidate("b", "claim B contradicts A")
    gov.records["b"].conflicts_with = ("a",)
    decisions = gov.auto_quarantine_scan()
    assert any(d.reason is QuarantineReason.CONFLICT for d in decisions)
    assert gov.records["b"].tier is MemoryGovernanceTier.QUARANTINED


def test_quality_report_measures_success_delta_not_count():
    gov = make_governor()
    gov.admit_candidate("q1", "useful rule")
    for i, delta in enumerate((0.10, 0.25, 0.25)):
        gov.attach_evidence("q1", TaskEvidence(task_id=f"TQ{i}", task_success=True, success_delta=delta, rubric_score=0.9))
    gov.evaluate_promotion("q1")
    gov.admit_candidate("q2", "bad rule")
    gov.quarantine("q2", reason=QuarantineReason.STALE, detail="aged out")
    report = gov.quality_report()
    assert report.trusted_count == 1
    assert report.quarantined_count == 1
    assert report.avg_success_delta == pytest.approx(0.20, abs=1e-3)
    assert report.net_success_delta == pytest.approx(0.60, abs=1e-3)
    assert "not memory count" in report.metric_note


def test_audit_trail_captures_every_action():
    gov = make_governor()
    gov.admit_candidate("m6", "some memory")
    gov.attach_evidence("m6", TaskEvidence(task_id="TA", task_success=True, success_delta=0.5, rubric_score=0.95))
    gov.attach_evidence("m6", TaskEvidence(task_id="TB", task_success=True, success_delta=0.5, rubric_score=0.95))
    gov.evaluate_promotion("m6")
    actions = [entry["action"] for entry in gov.records["m6"].history]
    assert actions == ["admit_candidate", "attach_evidence", "attach_evidence", "promote"]
    # বাংলা: promote entry-তে প্রমাণ থাকতে হবে — 'promote' শব্দটা একা নয়।
    promote_entry = gov.records["m6"].history[-1]
    assert "evidence" in promote_entry["detail"]
