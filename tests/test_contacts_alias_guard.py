"""Contacts alias-guard contract tests (issue #1996 — হালকা গার্ড + kill-switch).

Pins (issue #1996-এর তিন প্রস্তাবের জন্য):
- kill-switch ``CONTACTS_ALIAS_AUTO``: default ON; স্পষ্ট falsy → OFF;
  OFF হলে এক-HIGH মিলও ``ambiguous`` (reason=alias_auto_disabled) → choices/HITL;
- অস্পষ্টতা-গার্ড: alias-গ্রুপের ≤৩-অক্ষর টোকেন ("pa"/"ma"/"maa") ও বহু-অর্থের
  শব্দ ("bore") → ``ambiguous`` (reason=ambiguous_alias_token), সাধারণ ছোট
  নাম ("ali") গার্ডে পড়ে না;
- gate_decision একই সিদ্ধান্ত দেয় — ambiguous → choices + block_send।

বিদ্যমান tests/test_contacts_t1.py-এর পাশে; কোনো live I/O নেই।
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.contacts.alias_graph import (
    ALIAS_AUTO_ENV,
    alias_auto_enabled,
    is_ambiguous_alias_token,
)
from core.services.contacts.resolver import gate_decision, resolve_contact


def _contacts():
    return [
        {
            "id": "c1",
            "name": "Ammu",
            "aliases": ["mother"],
            "endpoints": [{"type": "phone", "value": "+8801711000001", "label": "mobile"}],
        },
        {
            "id": "c2",
            "name": "Ali",
            "aliases": [],
            "endpoints": [{"type": "phone", "value": "+8801711000002", "label": "mobile"}],
        },
    ]


class AliasAutoKillSwitchTests(unittest.TestCase):
    def test_default_is_on_when_env_unset(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ALIAS_AUTO_ENV, None)
            self.assertTrue(alias_auto_enabled())

    def test_blank_env_is_on(self):
        with patch.dict(os.environ, {ALIAS_AUTO_ENV: "   "}):
            self.assertTrue(alias_auto_enabled())

    def test_explicit_falsy_is_off(self):
        for falsy in ("0", "false", "no", "off", "FALSE", " Off "):
            with patch.dict(os.environ, {ALIAS_AUTO_ENV: falsy}):
                self.assertFalse(alias_auto_enabled(), falsy)

    def test_explicit_truthy_is_on(self):
        for truthy in ("1", "true", "YES", "on"):
            with patch.dict(os.environ, {ALIAS_AUTO_ENV: truthy}):
                self.assertTrue(alias_auto_enabled(), truthy)

    def test_kill_switch_off_blocks_even_single_high_match(self):
        # "Ammu" → ঠিক এক HIGH মিল; kill-switch OFF হলে auto নয় → choices।
        with patch.dict(os.environ, {ALIAS_AUTO_ENV: "false"}):
            result = resolve_contact("Ammu", _contacts(), kind="phone")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result.get("reason"), "alias_auto_disabled")
        self.assertTrue(result["needs_choices"])
        self.assertEqual(result["candidates"][0]["id"], "c1")
        gate = gate_decision(result)
        self.assertEqual(gate["decision"], "choices")
        self.assertTrue(gate["block_send"])

    def test_kill_switch_on_keeps_owner_designed_auto(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ALIAS_AUTO_ENV, None)
            result = resolve_contact("Ammu", _contacts(), kind="phone")
        self.assertEqual(result["status"], "resolved")
        self.assertNotIn("reason", result)


class AmbiguousAliasTokenGuardTests(unittest.TestCase):
    def test_short_alias_tokens_are_ambiguous(self):
        for token in ("pa", "ma", "maa", "bon", "bou", "apa", "amu"):
            self.assertTrue(is_ambiguous_alias_token(token), token)

    def test_canonical_short_group_names_are_not_guarded(self):
        # "mom"/"dad" canonical গ্রুপ-নাম নিজেরাই ছোট — অদ্বিতীয়, গার্ডে নয়।
        self.assertFalse(is_ambiguous_alias_token("mom"))
        self.assertFalse(is_ambiguous_alias_token("dad"))

    def test_polysemous_long_token_is_ambiguous(self):
        self.assertTrue(is_ambiguous_alias_token("bore"))

    def test_common_short_names_are_not_guarded(self):
        # "Ali" alias-গ্রুপের সদস্য নয় — সাধারণ নাম, গার্ডে পড়বে না।
        self.assertFalse(is_ambiguous_alias_token("Ali"))
        self.assertFalse(is_ambiguous_alias_token("raj"))

    def test_non_alias_token_is_not_guarded(self):
        self.assertFalse(is_ambiguous_alias_token(""))
        self.assertFalse(is_ambiguous_alias_token("   "))

    def test_short_alias_query_resolves_as_ambiguous_with_reason(self):
        # "pa" → dad-গ্রুপ; "Ammu" মা-ঘরানার — dad-গ্রুপে মিলবে না; তাই
        # dad-মিল তৈরি করতে বাবা নামের কন্টাক্ট যোগ করি।
        contacts = _contacts() + [
            {"id": "c3", "name": "Baba", "aliases": ["father"],
             "endpoints": [{"type": "phone", "value": "+8801711000003", "label": "mobile"}]}
        ]
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ALIAS_AUTO_ENV, None)
            result = resolve_contact("pa", contacts, kind="phone")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result.get("reason"), "ambiguous_alias_token")
        self.assertTrue(result["needs_choices"])
        gate = gate_decision(result)
        self.assertEqual(gate["decision"], "choices")
        self.assertTrue(gate["block_send"])

    def test_bore_query_is_ambiguous_even_with_single_high(self):
        contacts = [
            {"id": "c4", "name": "Swami", "aliases": ["husband"],
             "endpoints": [{"type": "phone", "value": "+8801711000004", "label": "mobile"}]}
        ]
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ALIAS_AUTO_ENV, None)
            result = resolve_contact("bore", contacts, kind="phone")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result.get("reason"), "ambiguous_alias_token")


if __name__ == "__main__":
    unittest.main()
