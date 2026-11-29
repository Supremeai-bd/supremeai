"""Owner directive (2026-11-29): "keep teaching more and more so that our
system knows when, what to do & how to do."

These tests pin the operational playbook half of the honesty curriculum
(JSON SSOT): when→what→how entries, fail-loud validation, and the wiring
into the MAIN chat prompt (both completion and stream paths) and the
deep-research block.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.honesty.curriculum import (
    CurriculumError,
    load_curriculum,
    playbooks_for,
    prompt_block,
    render_playbooks,
)

_SSOT = Path("core/config/honesty_curriculum.json")


class PlaybookTests(unittest.TestCase):
    def setUp(self):
        self.data = load_curriculum()

    def test_ssot_has_playbooks(self):
        self.assertGreaterEqual(len(self.data.get("playbooks") or []), 8)
        for pb in self.data["playbooks"]:
            self.assertTrue(pb.get("when"), pb["id"])
            self.assertTrue(pb.get("what"), pb["id"])
            self.assertTrue(pb.get("how"), pb["id"])

    def test_render_when_what_how(self):
        block = render_playbooks(self.data)
        self.assertIn("OPERATIONAL PLAYBOOKS (owner-mandated", block)
        self.assertIn("WHEN", block)
        self.assertIn("→ WHAT:", block)
        self.assertIn("→ HOW: (1)", block)
        self.assertIn("P-001", block)

    def test_scope_filter(self):
        browser_only = playbooks_for(self.data, "browser")
        self.assertTrue(browser_only)
        self.assertTrue(all("browser" in (p.get("scope") or []) or "global" in (p.get("scope") or []) for p in browser_only))
        self.assertTrue(any(p["id"] == "P-004" for p in browser_only))
        # global playbooks সব scope-এ থাকে
        chat = playbooks_for(self.data, "chat")
        self.assertTrue(any(p["id"] == "P-007" for p in chat))

    def test_prompt_block_combines_lessons_and_playbooks(self):
        block = prompt_block(self.data, scope="research")
        self.assertIn("HONESTY LESSONS (owner-mandated", block)
        self.assertIn("OPERATIONAL PLAYBOOKS", block)

    def test_duplicate_playbook_id_fails_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.json"
            data = load_curriculum()
            data["playbooks"] = [dict(data["playbooks"][0]), dict(data["playbooks"][0])]
            bad.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(CurriculumError):
                load_curriculum(bad)

    def test_empty_how_fails_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.json"
            data = load_curriculum()
            data["playbooks"] = [{"id": "PX", "scope": ["chat"], "when": "w", "what": "v", "how": []}]
            bad.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(CurriculumError):
                load_curriculum(bad)

    def test_new_lessons_exist(self):
        ids = {l["id"] for l in self.data["lessons"]}
        for expected in ("H-007", "H-008", "H-009", "H-010", "H-011", "H-012"):
            self.assertIn(expected, ids)


class ChatWiringTests(unittest.TestCase):
    def setUp(self):
        import importlib

        self.chat = importlib.import_module("api.routes.chat")

    def test_with_honesty_prepends_block(self):
        out = self.chat._with_honesty("user question here")
        self.assertIn("HONESTY LESSONS", out)
        self.assertIn("OPERATIONAL PLAYBOOKS", out)
        self.assertTrue(out.endswith("user question here"))

    def test_with_honesty_is_idempotent(self):
        once = self.chat._with_honesty("q")
        twice = self.chat._with_honesty(once)
        self.assertEqual(once, twice)
        self.assertEqual(twice.count("HONESTY LESSONS"), 1)

    def test_chat_scope_block_has_owner_lessons(self):
        block = self.chat.prompt_block(self.chat._HONESTY, scope="chat")
        self.assertIn("H-008", block)  # chat-scoped lesson
        self.assertIn("P-001", block)  # news playbook
        self.assertTrue("news" in block.lower())


class DeepResearchBlockTests(unittest.TestCase):
    def test_block_includes_research_playbooks(self):
        import importlib

        mod = importlib.import_module("api.routes.deep_research")
        block = mod._honesty_block()
        self.assertIn("HONESTY LESSONS", block)
        self.assertIn("P-001", block)
        self.assertIn("P-002", block)


if __name__ == "__main__":
    unittest.main()
