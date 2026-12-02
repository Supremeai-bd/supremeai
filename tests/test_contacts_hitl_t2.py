"""Stateful-actions T2 tests — HITL choice-card bridge (plan §T2).

Pins:
- choice cards are ONLY built from ambiguous resolutions (honest guard);
- request_recipient_choice suspends via HITLEngine + issues a one-time
  multi-door resume token (raw token never stored — only its hash);
- submit_choice: validate candidate BEFORE burning the token; token burn is
  replay-proof; chosen lands in the payload; approve dispatches the
  `contacts/` executor exactly once (CAS) — deterministic recording only;
- dashboard-door approve WITHOUT a chosen candidate fails closed (loud,
  execution_status=failed) — "approved but nothing happened" is impossible;
- unknown candidate ids are refused (never guessed); empty actor refused.
"""
from __future__ import annotations

import sys
import unittest
from typing import Any

sys.path.insert(0, ".")
sys.path.insert(0, "core")

import pytest

from core.services.contacts.hitl_bridge import (
    ChoiceBridgeError,
    build_choice_card,
    request_recipient_choice,
    submit_choice,
)
from core.services.hitl.dispatch import resolve_executor
from core.services.hitl.engine import HITLEngine
from core.services.hitl.resume_token import ResumeTokenAlreadyUsedError


def _ambiguous() -> dict[str, Any]:
    return {
        "status": "ambiguous",
        "confidence": "HIGH",
        "query": "mom",
        "kind": "phone",
        "candidates": [
            {
                "id": "c1",
                "name": "Ammu",
                "endpoints": [{"type": "phone", "value": "+8801711000001", "label": "mobile"}],
                "confidence": "HIGH",
            },
            {
                "id": "c2",
                "name": "Ammu Pearl",
                "endpoints": [{"type": "phone", "value": "+8801711000002", "label": "mobile"}],
                "confidence": "HIGH",
            },
        ],
        "needs_choices": True,
    }


# ── fake store (same contract shape as core/tests/hitl/test_hitl_approval_contract.py) ──


# Shared fake store (anti-duplication guard fix — one contract, one home).
from core.testing.hitl_fake_store import (
    FakeShim as _FakeShim,
)
from core.testing.hitl_fake_store import (
    FakeStore as _FakeStore,
)


def _engine() -> HITLEngine:
    return HITLEngine(db=_FakeShim(_FakeStore()))


# ── card building ─────────────────────────────────────────────────────────────


class ChoiceCardTests(unittest.TestCase):
    def test_card_from_ambiguous(self):
        card = build_choice_card(_ambiguous(), action_label="call")
        self.assertEqual(card["type"], "recipient_choice")
        self.assertEqual(card["kind"], "phone")
        self.assertEqual(len(card["candidates"]), 2)
        self.assertIn("call", card["question"])

    def test_card_refuses_non_ambiguous(self):
        with pytest.raises(ChoiceBridgeError):
            build_choice_card({"status": "resolved", "candidates": [{"id": "x"}]})
        with pytest.raises(ChoiceBridgeError):
            build_choice_card({"status": "ambiguous", "candidates": []})


# ── request (suspend + token) ─────────────────────────────────────────────────


class RequestChoiceTests(unittest.TestCase):
    def test_suspend_creates_pending_record_with_hashed_token(self):
        eng = _engine()
        req = request_recipient_choice(_ambiguous(), actor_id="usr_9", tenant_id="t1", engine=eng)
        record = eng.get_pending_approval(req["record_id"])
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "pending_approval")
        self.assertEqual(record["tenant_id"], "t1")
        self.assertIsNone(record["payload"]["chosen"])  # fail-closed seed
        self.assertEqual(record["target_resource"], req["record_id"])
        self.assertTrue(req["record_id"].startswith("contacts/choice:"))
        tokens = record.get("resume_tokens") or []
        self.assertEqual(len(tokens), 1)
        self.assertIsNone(tokens[0]["used_at"])
        self.assertNotIn(req["resume_token"], str(record))  # raw never stored

    def test_executor_prefix_is_registered(self):
        # T3 added specific prefixes (choice:/send:) ahead of the contacts/
        # catch-all — the choice record must hit its dedicated executor.
        prefix, _ = resolve_executor("contacts/choice:abc123")
        self.assertEqual(prefix, "contacts/choice:")
        self.assertEqual(resolve_executor("contacts/send:x")[0], "contacts/send:")
        self.assertEqual(resolve_executor("contacts/other")[0], "contacts/")

    def test_resolved_result_is_refused(self):
        eng = _engine()
        with pytest.raises(ChoiceBridgeError):
            request_recipient_choice(
                {"status": "resolved", "confidence": "HIGH", "candidates": [{"id": "c1"}]},
                actor_id="usr_9",
                engine=eng,
            )
        self.assertEqual(eng.get_pending_approvals(), [])

    def test_empty_actor_refused(self):
        eng = _engine()
        with pytest.raises(ChoiceBridgeError):
            request_recipient_choice(_ambiguous(), actor_id="  ", engine=eng)


# ── submit (choice → burn → approve) ──────────────────────────────────────────


class SubmitChoiceTests(unittest.TestCase):
    def test_happy_path_records_choice_and_executes_once(self):
        eng = _engine()
        req = request_recipient_choice(_ambiguous(), actor_id="usr_9", tenant_id="t1", engine=eng)
        out = submit_choice(req["record_id"], req["resume_token"], "c2", engine=eng)
        self.assertEqual(out["execution_status"], "executed")
        self.assertTrue(out["chosen"]["recorded"])
        self.assertEqual(out["chosen"]["chosen"]["id"], "c2")
        self.assertEqual(out["chosen"]["chosen"]["endpoint"]["value"], "+8801711000002")
        self.assertEqual(out["chosen"]["chosen_by"], "usr_9")
        record = eng.get_pending_approval(req["record_id"])
        self.assertEqual(record["status"], "approved")
        self.assertEqual(record["payload"]["chosen"]["id"], "c2")

    def test_token_burn_is_replay_proof(self):
        eng = _engine()
        req = request_recipient_choice(_ambiguous(), actor_id="usr_9", engine=eng)
        submit_choice(req["record_id"], req["resume_token"], "c1", engine=eng)
        with pytest.raises(ResumeTokenAlreadyUsedError):
            submit_choice(req["record_id"], req["resume_token"], "c2", engine=eng)

    def test_unknown_candidate_refused_without_burning_token(self):
        eng = _engine()
        req = request_recipient_choice(_ambiguous(), actor_id="usr_9", engine=eng)
        with pytest.raises(ChoiceBridgeError):
            submit_choice(req["record_id"], req["resume_token"], "c999", engine=eng)
        # token must still be usable with a VALID candidate afterwards
        out = submit_choice(req["record_id"], req["resume_token"], "c1", engine=eng)
        self.assertEqual(out["chosen"]["chosen"]["id"], "c1")

    def test_dashboard_approve_without_choice_fails_closed(self):
        eng = _engine()
        req = request_recipient_choice(_ambiguous(), actor_id="usr_9", engine=eng)
        with pytest.raises(Exception) as excinfo:
            eng.approve("admin_1", req["record_id"])
        record = eng.get_pending_approval(req["record_id"])
        self.assertEqual(record.get("execution_status"), "failed")
        self.assertIn("without a chosen candidate", str(record.get("execution_error")))
        # the loud re-raise is the contract — no silent send
        self.assertIsNotNone(excinfo)

    def test_unknown_record_refused(self):
        eng = _engine()
        with pytest.raises(ChoiceBridgeError):
            submit_choice("contacts/choice:nope", "irrelevant", "c1", engine=eng)


if __name__ == "__main__":
    unittest.main()
