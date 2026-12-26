"""Adoption Part 5 — Tiny Brain training flywheel (miner + schema + triage gaps).

বাংলা: session event log → verified experience → dataset (privacy-minimized,
integrity-manifest সহ), triage architecture-gap features, golden trajectory cases।
সবকিছু flag/wiring ছাড়াই isolated module হিসেবে — পুরনো আচরণ বদলায় না।
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "apps"), str(ROOT / "apps" / "core"),
           str(ROOT / "apps" / "core" / "services" / "brain")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.services.brain.dataset_schema import (
    breaking_changes,
    validate_dataset_row,
    validate_experience_record,
)
from core.services.brain.experience_mining import (
    build_training_dataset,
    extract_plan_labels,
    extract_preference_pairs,
    mine_experience_records,
    persistence_ready,
    verify_dataset,
)


def _ev(sid, seq, typ, payload=None, ts=0.0):
    return {"session_id": sid, "seq": seq, "type": typ, "payload": payload or {}, "ts": ts}


_SHA = "a" * 64
_GOAL = "fix the quota banner text"


def _session_success(sid="sess-a", ts=100.0):
    return [
        _ev(sid, 1, "turn/start", {"goal": _GOAL, "tenant_id": "t1", "consent_to_learn": True}, ts),
        _ev(sid, 2, "tool/call", {"tool": "search"}, ts + 1),
        _ev(sid, 3, "turn/end", {"status": "success", "verified_by": "ci",
                                 "verification_evidence": [
                                     {"kind": "test", "reference": "pytest-quota", "sha256": _SHA}]}, ts + 2),
    ]


def _session_failure(sid="sess-b", ts=200.0):
    return [
        _ev(sid, 1, "turn/start", {"goal": _GOAL, "tenant_id": "t1", "consent_to_learn": True}, ts),
        _ev(sid, 2, "tool/call", {"tool": "guess_edit"}, ts + 1),
        _ev(sid, 3, "turn/end", {"status": "failure"}, ts + 2),
    ]


class DatasetSchemaTest(unittest.TestCase):
    def _valid_record(self):
        return {
            "decision_id": "550e8400-e29b-41d4-a716-446655440000",
            "tenant_id": "t1",
            "goal": _GOAL,
            "strategy": {"key": "search-first", "steps": ["search"]},
            "outcome": "success",
            "consent_to_learn": True,
            "verified": True,
            "verified_by": "ci",
            "verification_evidence": [{"kind": "test", "reference": "pytest-quota", "sha256": _SHA}],
        }

    def test_valid_record_passes(self):
        self.assertEqual(validate_experience_record(self._valid_record()), [])

    def test_missing_field_and_bad_digest_reported(self):
        rec = self._valid_record()
        del rec["goal"]
        self.assertTrue(any("missing field: goal" in e for e in validate_experience_record(rec)))
        rec = self._valid_record()
        rec["verification_evidence"] = [{"kind": "test", "reference": "x", "sha256": "nope"}]
        self.assertTrue(any("sha256" in e for e in validate_experience_record(rec)))

    def test_verified_without_evidence_rejected(self):
        rec = self._valid_record()
        rec["verification_evidence"] = []
        self.assertTrue(any("evidence" in e for e in validate_experience_record(rec)))

    def test_dataset_row_rejects_raw_goal_and_unknown_version(self):
        row = {
            "schema_version": 1,
            "decision_id": "550e8400-e29b-41d4-a716-446655440000",
            "tenant_id": "t1",
            "goal_sha256": _SHA,
            "strategy": {"key": "search-first", "steps": ["search"]},
            "outcome": "success",
            "verified": True,
            "consent_to_learn": True,
            "ts": 123.0,
        }
        self.assertEqual(validate_dataset_row(row), [])
        self.assertTrue(any("raw goal" in e for e in validate_dataset_row({**row, "goal": _GOAL})))
        self.assertTrue(any("schema_version" in e for e in validate_dataset_row({**row, "schema_version": 99})))

    def test_breaking_changes_detection(self):
        old = {"a": "str", "b": "int"}
        self.assertEqual(breaking_changes(old, {"a": "str", "b": "number", "c": "list"}), [])
        changes = breaking_changes(old, {"a": "int"})
        self.assertEqual(len(changes), 2)  # type changed a + removed b


class ExperienceMiningTest(unittest.TestCase):
    def test_mines_verified_success_and_unverified_failure(self):
        records = mine_experience_records(_session_success() + _session_failure())
        self.assertEqual(len(records), 2)
        ok = next(r for r in records if r["outcome"] == "success")
        self.assertTrue(ok["verified"])
        self.assertEqual(ok["verified_by"], "ci")
        self.assertEqual(ok["strategy"]["steps"], ["search"])
        bad = next(r for r in records if r["outcome"] == "failure")
        self.assertFalse(bad["verified"])
        for r in records:
            self.assertEqual(validate_experience_record(r), [])

    def test_sessions_without_goal_or_outcome_are_skipped(self):
        no_goal = [_ev("s1", 1, "tool/call", {"tool": "search"}),
                   _ev("s1", 2, "turn/end", {"status": "success"})]
        no_outcome = [_ev("s2", 1, "turn/start", {"goal": "something"})]
        self.assertEqual(mine_experience_records(no_goal + no_outcome), [])

    def test_object_events_supported(self):
        events = [
            SimpleNamespace(session_id="obj", seq=1, type="turn/start",
                            payload={"goal": _GOAL, "tenant_id": "t9"}, ts=1.0),
            SimpleNamespace(session_id="obj", seq=2, type="turn/end",
                            payload={"status": "partial"}, ts=2.0),
        ]
        records = mine_experience_records(events)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["outcome"], "partial")
        self.assertEqual(records[0]["tenant_id"], "t9")

    def test_persistence_ready_requires_consent(self):
        no_consent = [
            _ev("nc", 1, "turn/start", {"goal": "paint the fence", "tenant_id": "t2"}),
            _ev("nc", 2, "turn/end", {"status": "success"}),
        ]
        records = mine_experience_records(no_consent + _session_success())
        ready = persistence_ready(records)
        self.assertEqual(len(ready), 1)
        self.assertTrue(ready[0]["consent_to_learn"])

    def test_plan_labels_extracted(self):
        events = [
            _ev("p1", 1, "turn/start", {"goal": "deploy friday"}, 1.0),
            _ev("p1", 2, "plan/propose", {"steps": [{"tool": "deploy"}, {"tool": "notify"}]}, 2.0),
            _ev("p1", 3, "plan/reject", {"reason": "too risky"}, 3.0),
            _ev("p2", 1, "turn/start", {"goal": "deploy friday"}, 1.0),
            _ev("p2", 2, "plan/approve", {"steps": [{"tool": "deploy"}]}, 2.0),
        ]
        labels = extract_plan_labels(events)
        self.assertEqual([lb["decision"] for lb in labels], ["rejected", "approved"])
        self.assertEqual(labels[0]["reason"], "too risky")
        self.assertEqual(labels[0]["steps"], ["deploy", "notify"])

    def test_preference_pair_from_fork(self):
        pairs = extract_preference_pairs(_session_success() + _session_failure())
        self.assertEqual(len(pairs), 1)
        pair = pairs[0]
        self.assertEqual(pair["prefix_len"], 1)
        self.assertEqual(pair["chosen_session"], "sess-a")
        self.assertEqual(pair["rejected_session"], "sess-b")
        self.assertEqual(pair["chosen"]["steps"], ["search"])

    def test_dataset_privacy_split_and_integrity(self):
        events = []
        for i in range(5):
            status = "success" if i % 2 == 0 else "failure"
            sid = f"ds-{i}"
            events += [
                _ev(sid, 1, "turn/start", {"goal": f"task number {i}", "tenant_id": "t1",
                                           "consent_to_learn": True}, 100.0 * (i + 1)),
                _ev(sid, 2, "turn/end", {"status": status}, 100.0 * (i + 1) + 1),
            ]
        built = build_training_dataset(events, eval_fraction=0.2)
        self.assertEqual(len(built["train"]), 4)
        self.assertEqual(len(built["eval"]), 1)
        for row in built["train"] + built["eval"]:
            self.assertNotIn("goal", row)
            self.assertEqual(validate_dataset_row(row), [])
        self.assertTrue(verify_dataset(built["train"], built["eval"], built["manifest"]))
        tampered = [dict(r) for r in built["train"]]
        tampered[0]["outcome"] = "failure" if tampered[0]["outcome"] == "success" else "success"
        self.assertFalse(verify_dataset(tampered, built["eval"], built["manifest"]))


class TriageGapFeaturesTest(unittest.TestCase):
    def setUp(self):
        from ops.ci import brain_pr_triage as brain
        self.brain = brain

    def _meta(self):
        return {"title": "fix(chat): quota banner honesty", "user": {"login": "dev"},
                "additions": 40, "deletions": 5}

    def test_dup_basename_excludes_init_and_signals_pass_through(self):
        files = [
            {"filename": "a/utils.py"}, {"filename": "b/utils.py"},
            {"filename": "c/__init__.py"}, {"filename": "d/__init__.py"},
            {"filename": "src/main.py"},
        ]
        feats = self.brain.extract_features(
            self._meta(), files, {"sys_path_mutations": 2, "new_module_orphans": 1}, [], None)
        self.assertEqual(feats["dup_basename_count"], 1)
        self.assertEqual(feats["sys_path_mutation_count"], 2)
        self.assertEqual(feats["new_module_orphan_count"], 1)
        for name in ("dup_basename_count", "sys_path_mutation_count", "new_module_orphan_count"):
            self.assertIn(name, self.brain.LOG_FEATURES)

    def test_arch_gaps_raise_risk_and_floor_review(self):
        feats = {
            "churn": 45, "n_files": 3, "ci_state": "passed", "ci_kind": "",
            "secret_hits": 0, "secret_test_only": False, "revert_signal": False,
            "admin_path_count": 0, "workflow_touch": False, "docs_only": False,
            "test_ratio": 0.0, "author_bot": False, "title_len": 30,
            "dup_basename_count": 1, "sys_path_mutation_count": 1, "new_module_orphan_count": 1,
        }
        pred = self.brain.predict(feats)
        self.assertTrue(any(r.startswith("arch_gaps") for r in pred["reasons"]))
        self.assertEqual(pred["recommendation"], "REVIEW")

    def test_no_gap_features_no_reason(self):
        feats = {
            "churn": 45, "n_files": 1, "ci_state": "passed", "ci_kind": "",
            "secret_hits": 0, "secret_test_only": False, "revert_signal": False,
            "admin_path_count": 0, "workflow_touch": False, "docs_only": False,
            "test_ratio": 0.0, "author_bot": False, "title_len": 30,
        }
        pred = self.brain.predict(feats)
        self.assertFalse(any(r.startswith("arch_gaps") for r in pred["reasons"]))


class GoldenTrajectoryTest(unittest.TestCase):
    def test_trajectory_cases_present_and_pass(self):
        try:
            from core.services.brain.golden_eval import evaluate_case, load_cases
        except ImportError as exc:  # pragma: no cover - import env dependent
            self.skipTest(f"golden_eval unavailable here: {exc}")
        cases = load_cases()
        traj = [c for c in cases if c.get("category") == "trajectory"]
        self.assertGreaterEqual(len(traj), 4)
        for case in traj:
            self.assertEqual(evaluate_case(case), [], case["id"])


if __name__ == "__main__":
    unittest.main()
