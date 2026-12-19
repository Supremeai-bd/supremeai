"""Stateful-actions T1 tests (plan: docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md).

Pins:
- deterministic relationship-alias graph (mom ↔ আম্মু/মা/ammu) + name normalize;
- contact resolver: HIGH exact/alias match → auto; multiple/substring → choices;
  nothing → not_found (honest, never guessed);
- deterministic disambiguation gate shapes (T2-seed);
- JSON contact store (env-path, owner scope, atomic save);
- @Phone/@Mail/@Inbox mention extraction + surface hints;
- contacts_resolve governed tool: spec/registry/policy parity, honest empty store,
  kind validation, kind-filtered resolution;
- @mention routing through AgentChatLoop (surfaceHint in meta, clean decider task).
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.contacts.alias_graph import (
    alias_group,
    alias_variants,
    normalize_name,
)
from core.services.contacts.mentions import extract_mention, surface_hint
from core.services.contacts.resolver import gate_decision, resolve_contact
from core.services.contacts.store import load_contacts, save_contacts, store_path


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
            "id": "c2",
            "name": "Ammu Pearl",
            "aliases": [],
            "endpoints": [{"type": "phone", "value": "+8801711000002", "label": "mobile"}],
            "owner_user_id": "usr_1",
        },
        {
            "id": "c3",
            "name": "Karim",
            "aliases": [],
            "endpoints": [{"type": "mail", "value": "karim@test.bd"}],
            "owner_user_id": "usr_1",
        },
    ]


# ── alias graph ───────────────────────────────────────────────────────────────


class AliasGraphTests(unittest.TestCase):
    def test_normalize_bangla_and_punct(self):
        self.assertEqual(normalize_name("  আম্মু!  "), "আম্মু")
        self.assertEqual(normalize_name("Amm-U."), "amm u")
        self.assertEqual(normalize_name("ＭＯＭ"), "mom")  # NFKC full-width

    def test_mom_expands_to_bangla_variants(self):
        variants = alias_variants("mom")
        self.assertIn("আম্মু", variants)
        self.assertIn("মা", variants)
        self.assertIn("ammu", variants)

    def test_group_lookup_both_directions(self):
        self.assertEqual(alias_group("আম্মু"), "mom")
        self.assertEqual(alias_group("Mother"), "mom")
        self.assertIsNone(alias_group("Rahim"))

    def test_unknown_name_variants_is_self_only(self):
        self.assertEqual(alias_variants("Rahim"), ("rahim",))


# ── resolver + gate ───────────────────────────────────────────────────────────


class ResolverTests(unittest.TestCase):
    def test_single_exact_match_is_auto_high(self):
        result = resolve_contact("Karim", _contacts())
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["confidence"], "HIGH")
        self.assertFalse(result["needs_choices"])
        self.assertEqual(result["candidates"][0]["id"], "c3")

    def test_relationship_alias_resolves_unique(self):
        solo = [c for c in _contacts() if c["id"] != "c2"]
        result = resolve_contact("mom", solo)  # "Ammu" name ∈ mom variants
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["candidates"][0]["name"], "Ammu")
        self.assertEqual(result["candidates"][0]["alias_group"], "mom")

    def test_two_matches_force_choices(self):
        result = resolve_contact("আম্মু", _contacts())  # Ammu + Ammu Pearl
        self.assertEqual(result["status"], "ambiguous")
        self.assertTrue(result["needs_choices"])
        self.assertEqual(len(result["candidates"]), 2)

    def test_substring_is_low_and_blocked(self):
        result = resolve_contact("kar", _contacts())
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["confidence"], "LOW")
        self.assertTrue(gate_decision(result)["block_send"])

    def test_not_found_is_honest(self):
        result = resolve_contact("Rahim", _contacts())
        self.assertEqual(result["status"], "not_found")
        self.assertEqual(result["candidates"], [])
        self.assertTrue(gate_decision(result)["block_send"])

    def test_kind_filter_excludes_endpointless_contacts(self):
        result = resolve_contact("Karim", _contacts(), kind="phone")
        self.assertEqual(result["status"], "not_found")  # Karim has mail only

    def test_kind_filter_selects_right_contact(self):
        result = resolve_contact("Karim", _contacts(), kind="mail")
        self.assertEqual(result["status"], "resolved")

    def test_gate_shapes(self):
        auto = gate_decision({"status": "resolved", "confidence": "HIGH", "candidates": [{"id": "x"}]})
        self.assertEqual(auto["decision"], "auto")
        self.assertFalse(auto["block_send"])
        choices = gate_decision({"status": "ambiguous", "candidates": [{"id": "a"}, {"id": "b"}]})
        self.assertEqual(choices["decision"], "choices")
        self.assertTrue(choices["needs_choices"])


# ── store ─────────────────────────────────────────────────────────────────────


class StoreTests(unittest.TestCase):
    def test_missing_store_is_empty_not_error(self):
        self.assertEqual(load_contacts("/nonexistent/contacts.json"), [])

    def test_roundtrip_and_owner_scope(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contacts.json"
            self.assertEqual(save_contacts(_contacts(), path), 3)
            self.assertEqual(len(load_contacts(path)), 3)
            owner_rows = [c for c in load_contacts(path) if c.get("owner_user_id") == "usr_1"]
            self.assertEqual(len(owner_rows), 3)
            self.assertEqual([c["id"] for c in load_contacts(path) if c.get("owner_user_id") == "nobody"], [])

    def test_env_path_override(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "c.json")}):
                self.assertIn("c.json", str(store_path()))
                save_contacts(_contacts()[:1])
                self.assertEqual(len(load_contacts()), 1)

    def test_corrupt_store_fails_open_empty(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(load_contacts(path), [])


# ── mentions ──────────────────────────────────────────────────────────────────


class MentionTests(unittest.TestCase):
    def test_phone_mention_bangla_remainder(self):
        self.assertEqual(extract_mention("@Phone আম্মুকে কল দাও"), ("phone", "আম্মুকে কল দাও"))

    def test_mail_case_insensitive_with_punct(self):
        self.assertEqual(extract_mention("@Mail: Karim-কে মেইল করো"), ("mail", "Karim-কে মেইল করো"))

    def test_inbox(self):
        self.assertEqual(extract_mention("@inbox show all"), ("inbox", "show all"))
        self.assertEqual(surface_hint("inbox")["tool"], "agent_inbox")

    def test_no_mention_is_none(self):
        self.assertIsNone(extract_mention("আম্মুকে কল দাও"))
        self.assertIsNone(extract_mention("my phone number is..."))

    def test_hint_shape(self):
        hint = surface_hint("phone")
        self.assertEqual(hint["tool"], "contacts_resolve")
        self.assertEqual(hint["kind"], "phone")
        self.assertIsNone(surface_hint("@unknown"))


# ── governed tool surface ─────────────────────────────────────────────────────


class GovernedSurfaceTests(unittest.TestCase):
    def test_policy_is_allow_r1(self):
        from core.mcp_runtime.mcp_policy import evaluate_tool

        self.assertEqual(evaluate_tool("contacts_resolve"), ("ALLOW", "R1"))

    def test_spec_present_and_wellformed(self):
        from core.agent_tool_specs import SPECS_BY_NAME

        spec = SPECS_BY_NAME["contacts_resolve"]
        self.assertEqual(spec["parameters"]["required"], ["query"])
        self.assertEqual(spec["parameters"]["properties"]["kind"]["enum"], ["any", "phone", "mail", "telegram"])

    def test_registry_membership_when_fleet_flag_on(self):
        from core.tool_loop import tool_registry

        with patch.dict("os.environ", {"SUPREMEAI_TOOL_FLEET": "true", "SUPREMEAI_AGENT_TOOLS": "true"}):
            registry = tool_registry()
            self.assertIn("contacts_resolve", registry)

    def test_registry_excluded_when_fleet_flag_off(self):
        from core.tool_loop import tool_registry

        with patch.dict("os.environ", {"SUPREMEAI_TOOL_FLEET": ""}):
            self.assertNotIn("contacts_resolve", tool_registry())

    def test_executor_honest_empty_store(self):
        import tempfile
        from pathlib import Path

        from core.tools.agent_tools import contacts_resolve

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "none.json")}):
                out = json.loads(asyncio.run(contacts_resolve("mom")))
                self.assertEqual(out["status"], "empty_store")
                self.assertEqual(out["candidates"], [])

    def test_executor_resolves_and_filters(self):
        import tempfile
        from pathlib import Path

        from core.tools.agent_tools import contacts_resolve

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"SUPREMEAI_CONTACTS_PATH": str(Path(tmp) / "c.json")}):
                save_contacts(_contacts())
                out = json.loads(asyncio.run(contacts_resolve("mom", "phone")))
                self.assertEqual(out["status"], "ambiguous")  # Ammu + Ammu Pearl, both phone
                self.assertEqual(len(out["candidates"]), 2)
                invalid = json.loads(asyncio.run(contacts_resolve("mom", "fax")))
                self.assertEqual(invalid["status"], "invalid_kind")

    def test_tool_loop_arg_mapping(self):
        from core.tool_loop import _resolve_call_args

        args = _resolve_call_args("contacts_resolve", {"target": "mom", "kind": "phone"})
        self.assertEqual(args, {"query": "mom", "kind": "phone"})


# ── loop routing ──────────────────────────────────────────────────────────────


class _RecordingDecider:
    def __init__(self):
        self.calls = []

    async def decide(self, task, context=None, tools=None):
        self.calls.append({"task": task, "context": context})
        return {"tool": "done", "args": {}, "thought": "", "source": "fake"}


class _SilentLLM:
    async def acompletion(self, prompt=None, context=None, stream=False, model=None, **kwargs):
        async def _gen():
            yield {"delta": "ok"}

        if stream:
            return {"stream": _gen(), "model": "fake"}
        return {"success": True, "text": "ok", "model": "fake"}


class LoopMentionRoutingTests(unittest.TestCase):
    def test_mention_strips_task_and_sets_meta_hint(self):
        from core.agent_chat_loop import AgentChatLoop

        decider = _RecordingDecider()
        loop = AgentChatLoop(decider=decider, llm=_SilentLLM())
        with patch.dict("os.environ", {"SUPREMEAI_AGENT_TOOLS": "true", "SUPREMEAI_TOOL_FLEET": "true"}):
            result = asyncio.run(
                loop.run(messages=[{"role": "user", "content": "@Phone আম্মুকে কল দাও"}], tenant_id="t1")
            )
        meta = result["meta"]
        self.assertEqual(meta.get("surfaceHint"), "phone")
        self.assertEqual(meta.get("surfaceTool"), "contacts_resolve")
        self.assertEqual(decider.calls[0]["task"], "আম্মুকে কল দাও")
        self.assertEqual(decider.calls[0]["context"].get("surface_hint"), "phone")

    def test_no_mention_leaves_task_and_meta_untouched(self):
        from core.agent_chat_loop import AgentChatLoop

        decider = _RecordingDecider()
        loop = AgentChatLoop(decider=decider, llm=_SilentLLM())
        with patch.dict("os.environ", {"SUPREMEAI_AGENT_TOOLS": "true", "SUPREMEAI_TOOL_FLEET": "true"}):
            result = asyncio.run(
                loop.run(messages=[{"role": "user", "content": "আম্মুকে কল দাও"}], tenant_id="t1")
            )
        self.assertNotIn("surfaceHint", result["meta"])
        self.assertEqual(decider.calls[0]["task"], "আম্মুকে কল দাও")


if __name__ == "__main__":
    unittest.main()
