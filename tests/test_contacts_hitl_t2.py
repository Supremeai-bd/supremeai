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


class _FakeDocument:
    def __init__(self, store: _FakeStore, path: str):
        self._store = store
        self._path = path
        self.exists = path in store._docs
        self._data = dict(store._docs.get(path, {}))

    def set(self, data: dict[str, Any]) -> None:
        self._store._docs[self._path] = dict(data)
        self._store.version += 1

    def update(self, data: dict[str, Any]) -> None:
        self._store._docs.setdefault(self._path, {}).update(data)
        self._store.version += 1

    def get(self) -> _FakeDocument:
        self.exists = self._path in self._store._docs
        self._data = dict(self._store._docs.get(self._path, {}))
        return self

    def to_dict(self) -> dict[str, Any]:
        return dict(self._data)


class _FakeTransaction:
    def __init__(self, store: _FakeStore):
        self._store = store
        self._ops: list[tuple[_FakeDocument, dict[str, Any]]] = []
        self._seen: int | None = None

    def get(self, doc_ref: _FakeDocument) -> _FakeDocument:
        self._seen = self._store.version
        return doc_ref.get()

    def update(self, doc_ref: _FakeDocument, fields: dict[str, Any]) -> None:
        self._ops.append((doc_ref, dict(fields)))

    def commit(self) -> None:
        if self._seen is not None and self._store.version != self._seen:
            raise RuntimeError("concurrent modification (fake CAS)")
        for doc_ref, fields in self._ops:
            doc_ref.update(fields)


class _FakeCollection:
    def __init__(self, store: _FakeStore, name: str):
        self._store = store
        self._name = name

    def document(self, doc_id: str) -> _FakeDocument:
        return _FakeDocument(self._store, f"{self._name}/{doc_id}")

    def where(self, field: str, op: str, value: Any):
        return self

    def order_by(self, field: str, direction: str | None = None):
        return self

    def limit(self, n: int):
        return self

    def stream(self) -> list[_FakeDocument]:
        out = []
        for path in self._store._docs:
            if path.startswith(f"{self._name}/"):
                out.append(_FakeDocument(self._store, path))
        return out


class _FakeClient:
    def __init__(self, store: _FakeStore):
        self._store = store

    def collection(self, name: str) -> _FakeCollection:
        return _FakeCollection(self._store, name)

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction(self._store)


class _FakeStore:
    def __init__(self) -> None:
        self._docs: dict[str, dict[str, Any]] = {}
        self.version = 0
        self.client = _FakeClient(self)


class _FakeShim:
    def __init__(self, store: _FakeStore):
        self.client = store.client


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
        prefix, _ = resolve_executor("contacts/choice:abc123")
        self.assertEqual(prefix, "contacts/")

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
