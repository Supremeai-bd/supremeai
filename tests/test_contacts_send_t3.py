"""Stateful-actions T3 tests — deterministic send bridge (plan §T3).

Pins:
- deep-link builders: tel:+E164, wa.me with URL-encoded text, mailto with
  subject/body — deterministic, no network, honest ValueError on bad input;
- send preview mirrors exactly what a human will approve;
- send executor: fail-closed without chosen/action, refuses mismatched
  endpoint kinds, produces the deep-link — never dials/sends itself;
- contacts_send governed tool: policy R2 (REQUIRE_APPROVAL), spec/registry
  parity, honest invalid-kind/empty-store/not_found, ambiguous → needs_choices
  (T2 card), single HIGH → awaiting_approval (preview suspension);
- end-to-end: request_send_approval (auto path) → submit_send_approval
  (token burn → approve) → deep-link produced exactly once; wrong-kind
  endpoint refused loudly; resolved-only guard.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

import pytest

from core.services.contacts import hitl_bridge as _bridge
from core.services.contacts.send_bridge import (
    SUPPORTED_ACTIONS,
    build_deep_link,
    build_send_preview,
)
from core.services.hitl.dispatch import resolve_executor
from core.services.hitl.engine import HITLEngine
from core.testing.hitl_fake_store import FakeShim as _FakeShim  # shared fakes
from core.testing.hitl_fake_store import FakeStore as _FakeStore


def _contacts():
    return [
        {
            "id": "c1",
            "name": "Ammu",
            "aliases": ["mother"],
            "endpoints": [{"type": "phone", "value": "+8801711000001", "label": "mobile"}],
            "owner_user_id": "usr_1",
        },
        {
            "id": "c3",
            "name": "Karim",
            "endpoints": [{"type": "mail", "value": "karim@test.bd"}],
            "owner_user_id": "usr_1",
        },
    ]


def _resolved_ammo():
    return {
        "status": "resolved",
        "confidence": "HIGH",
        "query": "Ammu",
        "kind": "phone",
        "candidates": [
            {
                "id": "c1",
                "name": "Ammu",
                "endpoints": [{"type": "phone", "value": "+8801711000001", "label": "mobile"}],
                "confidence": "HIGH",
            }
        ],
        "needs_choices": False,
    }


# ── deep-link builders ────────────────────────────────────────────────────────


class DeepLinkTests(unittest.TestCase):
    def test_tel_link_normalized(self):
        link = build_deep_link("call", {"type": "phone", "value": "+880 1711-000001"})
        self.assertEqual(link["url"], "tel:+8801711000001")
        self.assertEqual(link["scheme"], "tel")
        self.assertIn("never dials", link["honest_note"])

    def test_wa_me_link_with_message(self):
        link = build_deep_link("whatsapp", {"type": "phone", "value": "8801711000001"}, "হ্যালো mom")
        self.assertTrue(link["url"].startswith("https://wa.me/8801711000001?text="))
        self.assertEqual(link["scheme"], "wa.me")
        self.assertNotIn(" ", link["url"])  # quote() with safe='' encodes spaces

    def test_mailto_link(self):
        link = build_deep_link("mail", {"type": "mail", "value": "karim@test.bd"}, "আসসালামু")
        self.assertTrue(link["url"].startswith("mailto:karim@test.bd?subject=SupremeAI&body="))

    def test_wrong_endpoint_type_refused(self):
        with pytest.raises(ValueError):
            build_deep_link("call", {"type": "mail", "value": "x@y.bd"})
        with pytest.raises(ValueError):
            build_deep_link("mail", {"type": "phone", "value": "123"})

    def test_unknown_action_and_bad_phone(self):
        with pytest.raises(ValueError):
            build_deep_link("fax", {"type": "phone", "value": "1234567890"})
        with pytest.raises(ValueError):
            build_deep_link("call", {"type": "phone", "value": "abc"})  # no digits
        self.assertEqual(SUPPORTED_ACTIONS, ("call", "whatsapp", "mail"))

    def test_preview_mirrors_chosen(self):
        preview = build_send_preview(
            "whatsapp",
            {"id": "c1", "name": "Ammu", "endpoint": {"type": "phone", "value": "+8801711000001"}},
            "কেমন আছো",
        )
        self.assertEqual(preview["type"], "send_preview")
        self.assertEqual(preview["recipient"]["name"], "Ammu")
        self.assertEqual(preview["message"], "কেমন আছো")
        self.assertTrue(preview["deep_link"]["url"].startswith("https://wa.me/"))


# ── executor ──────────────────────────────────────────────────────────────────


class SendExecutorTests(unittest.TestCase):
    def test_prefix_routing(self):
        self.assertEqual(resolve_executor("contacts/send:abc")[0], "contacts/send:")
        self.assertEqual(resolve_executor("contacts/choice:abc")[0], "contacts/choice:")

    def test_fail_closed_without_chosen_or_action(self):
        from core.services.hitl.dispatch import (
            ApprovalDispatchError,
            execute_send_dispatch,
        )

        with pytest.raises(ApprovalDispatchError):
            execute_send_dispatch({})
        with pytest.raises(ApprovalDispatchError):
            execute_send_dispatch({"chosen": {"id": "c1", "endpoint": {"type": "phone", "value": "1234567890"}}})

    def test_produces_deep_link(self):
        from core.services.hitl.dispatch import execute_send_dispatch

        out = execute_send_dispatch(
            {
                "action": "call",
                "chosen": {
                    "id": "c1",
                    "name": "Ammu",
                    "endpoint": {"type": "phone", "value": "+8801711000001"},
                },
            }
        )
        self.assertTrue(out["dispatched"])
        self.assertEqual(out["deep_link"]["url"], "tel:+8801711000001")

    def test_action_endpoint_mismatch_refused(self):
        from core.services.hitl.dispatch import (
            ApprovalDispatchError,
            execute_send_dispatch,
        )

        with pytest.raises(ApprovalDispatchError):
            execute_send_dispatch(
                {
                    "action": "mail",
                    "chosen": {"id": "c1", "endpoint": {"type": "phone", "value": "1234567890"}},
                }
            )


# ── governed tool ─────────────────────────────────────────────────────────────


class ContactsSendToolTests(unittest.TestCase):
    def test_policy_is_require_approval_r2(self):
        from core.mcp_policy import evaluate_tool

        self.assertEqual(evaluate_tool("contacts_send"), ("REQUIRE_APPROVAL", "R2"))

    def test_spec_present(self):
        from core.agent_tool_specs import SPECS_BY_NAME

        spec = SPECS_BY_NAME["contacts_send"]
        self.assertEqual(spec["parameters"]["required"], ["query", "kind"])
        self.assertEqual(spec["parameters"]["properties"]["kind"]["enum"], ["call", "whatsapp", "mail"])

    def test_registry_membership_flag_on(self):
        from core.tool_loop import tool_registry

        with patch.dict("os.environ", {"SUPREMEAI_TOOL_FLEET": "true", "SUPREMEAI_AGENT_TOOLS": "true"}):
            self.assertIn("contacts_send", tool_registry())

    def test_tool_loop_arg_mapping(self):
        from core.tool_loop import _resolve_call_args

        args = _resolve_call_args("contacts_send", {"target": "mom", "kind": "call"})
        self.assertEqual(args, {"query": "mom", "kind": "call"})
        args2 = _resolve_call_args("contacts_send", {"query": "karim", "kind": "mail", "message": "hi"})
        self.assertEqual(args2, {"query": "karim", "kind": "mail", "message": "hi"})

    def test_invalid_kind_honest(self):
        from core.tools.agent_tools import contacts_send

        out = json.loads(asyncio.run(contacts_send("mom", "fax")))
        self.assertEqual(out["status"], "invalid_kind")

    def test_empty_store_honest(self):
        import tempfile
        from pathlib import Path

        from core.tools.agent_tools import contacts_send

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "none.json")}):
                out = json.loads(asyncio.run(contacts_send("mom", "call")))
                self.assertEqual(out["status"], "empty_store")

    def test_not_found_honest(self):
        import tempfile
        from pathlib import Path

        from core.tools.agent_tools import contacts_send

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "c.json")}):
                from core.services.contacts.store import save_contacts

                save_contacts(_contacts())
                out = json.loads(asyncio.run(contacts_send("rahim", "call")))
                self.assertEqual(out["status"], "not_found")
                self.assertEqual(out["candidates"], [])

    def _with_fake_engine(self):
        eng = HITLEngine(db=_FakeShim(_FakeStore()))
        return patch.object(_bridge, "_ENGINE_OVERRIDE", eng)

    def test_ambiguous_goes_to_choice_card(self):
        import tempfile
        from pathlib import Path

        from core.services.contacts.store import save_contacts
        from core.tools.agent_tools import contacts_send

        with tempfile.TemporaryDirectory() as tmp:
            with self._with_fake_engine(), patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "c.json")}):
                save_contacts(
                    _contacts()
                    + [
                        {
                            "id": "c2",
                            "name": "Ammu Pearl",
                            "endpoints": [{"type": "phone", "value": "+8801711000002"}],
                        }
                    ]
                )
                out = json.loads(asyncio.run(contacts_send("আম্মু", "call")))
                self.assertEqual(out["status"], "needs_choices")
                self.assertTrue(out["record_id"].startswith("contacts/choice:"))
                self.assertEqual(len(out["card"]["candidates"]), 2)

    def test_single_high_suspends_preview(self):
        import tempfile
        from pathlib import Path

        from core.services.contacts.store import save_contacts
        from core.tools.agent_tools import contacts_send

        with tempfile.TemporaryDirectory() as tmp:
            with self._with_fake_engine(), patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "c.json")}):
                save_contacts(_contacts())
                out = json.loads(asyncio.run(contacts_send("mom", "call")))
                self.assertEqual(out["status"], "awaiting_approval")
                self.assertTrue(out["record_id"].startswith("contacts/send:"))
                self.assertEqual(out["preview"]["deep_link"]["scheme"], "tel")


# ── end-to-end (auto path → approval → deep-link) ─────────────────────────────


class SendApprovalFlowTests(unittest.TestCase):
    def test_request_refuses_ambiguous(self):
        from core.services.contacts.hitl_bridge import (
            ChoiceBridgeError,
            request_send_approval,
        )

        with pytest.raises(ChoiceBridgeError):
            request_send_approval(
                {"status": "ambiguous", "candidates": [{"id": "a"}, {"id": "b"}]},
                action="call",
                actor_id="usr_9",
                engine=HITLEngine(db=_FakeShim(_FakeStore())),
            )

    def test_full_auto_flow_produces_deep_link_once(self):
        from core.services.contacts.hitl_bridge import (
            request_send_approval,
            submit_send_approval,
        )

        eng = HITLEngine(db=_FakeShim(_FakeStore()))
        req = request_send_approval(_resolved_ammo(), action="call", actor_id="usr_9", tenant_id="t1", engine=eng)
        record = eng.get_pending_approval(req["record_id"])
        self.assertTrue(req["record_id"].startswith("contacts/send:"))
        self.assertEqual(record["payload"]["type"], "send_preview")
        self.assertIsNone(record["payload"]["chosen"])  # fail-closed seed
        self.assertNotIn(req["resume_token"], str(record))  # raw token never stored

        out = submit_send_approval(req["record_id"], req["resume_token"], engine=eng)
        self.assertEqual(out["execution_status"], "executed")
        self.assertTrue(out["chosen"]["dispatched"])
        self.assertEqual(out["chosen"]["deep_link"]["url"], "tel:+8801711000001")
        self.assertEqual(out["actor_id"], "usr_9")

        record = eng.get_pending_approval(req["record_id"])
        self.assertEqual(record["status"], "approved")

    def test_replay_of_send_token_refused(self):
        from core.services.contacts.hitl_bridge import (
            request_send_approval,
            submit_send_approval,
        )
        from core.services.hitl.resume_token import ResumeTokenAlreadyUsedError

        eng = HITLEngine(db=_FakeShim(_FakeStore()))
        req = request_send_approval(_resolved_ammo(), action="call", actor_id="usr_9", engine=eng)
        submit_send_approval(req["record_id"], req["resume_token"], engine=eng)
        with pytest.raises(ResumeTokenAlreadyUsedError):
            submit_send_approval(req["record_id"], req["resume_token"], engine=eng)


if __name__ == "__main__":
    unittest.main()
