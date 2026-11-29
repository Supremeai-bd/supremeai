"""Owner mandate (2026-11-29): SupremeAI must make correct decisions — no fake
or wrong feedback; lessons persist as JSON. These tests pin the honesty
curriculum SSOT + its runtime injection into the deep-research prompts.

বাংলা: কারিকুলাম ভাঙলে লাউড ব্যর্থ হতে হবে (ভান করা 'শিক্ষা লোড হয়েছে' নয়),
আর synthesis/report prompt আসলেই শিক্ষা পড়ে — নইলে পাঠ শুধু ডকুমেন্ট।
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
    curriculum_version,
    lessons_for,
    load_curriculum,
    render_directives,
)

_SSOT = Path("core/config/honesty_curriculum.json")


class CurriculumTests(unittest.TestCase):
    def test_ssot_is_valid_and_versioned(self):
        data = load_curriculum()
        self.assertEqual(data["schema"], "honesty-curriculum/1")
        self.assertGreaterEqual(curriculum_version(data), 1)
        self.assertGreaterEqual(len(data["lessons"]), 5)

    def test_lesson_ids_unique_and_complete(self):
        data = load_curriculum()
        ids = [l["id"] for l in data["lessons"]]
        self.assertEqual(len(ids), len(set(ids)))
        for lesson in data["lessons"]:
            for field in ("title", "when", "forbidden", "required", "evidence"):
                self.assertTrue(lesson.get(field), f"{lesson['id']} missing {field}")

    def test_broken_json_fails_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(CurriculumError):
                load_curriculum(bad)

    def test_empty_lessons_fails_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.json"
            bad.write_text(json.dumps({"schema": "honesty-curriculum/1", "version": 1, "lessons": []}), encoding="utf-8")
            with self.assertRaises(CurriculumError):
                load_curriculum(bad)

    def test_duplicate_ids_fail_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.json"
            lesson = {"id": "X-1", "title": "t", "when": "w", "forbidden": "f", "required": "r"}
            bad.write_text(
                json.dumps({"schema": "honesty-curriculum/1", "version": 1, "lessons": [lesson, lesson]}),
                encoding="utf-8",
            )
            with self.assertRaises(CurriculumError):
                load_curriculum(bad)

    def test_render_contains_owner_contract(self):
        block = render_directives(load_curriculum())
        self.assertIn("HONESTY LESSONS (owner-mandated", block)
        self.assertIn("H-001", block)
        self.assertTrue("Do NOT claim" in block or "not_configured" in block)
        self.assertIn("news", block.lower())

    def test_scope_filter_picks_relevant_lessons(self):
        data = load_curriculum()
        browser_only = lessons_for(data, "browser")
        self.assertTrue(all("browser" in (l.get("scope") or []) or "global" in (l.get("scope") or []) for l in browser_only))
        self.assertTrue(any(l["id"] == "H-003" for l in browser_only))


class DeepResearchWiringTests(unittest.TestCase):
    def _pipeline_module(self):
        import importlib

        sys.path.insert(0, "core")
        return importlib.import_module("api.routes.deep_research")

    def test_module_loads_curriculum_at_import(self):
        mod = self._pipeline_module()
        self.assertTrue(mod._HONESTY.get("lessons"))
        block = mod._honesty_block()
        self.assertIn("HONESTY LESSONS", block)

    def test_synthesis_and_report_prompts_receive_lessons(self):
        import asyncio
        from unittest.mock import patch

        mod = self._pipeline_module()
        captured: list[str] = []

        async def _fake_llm(prompt, user_id, task_type="deep_research"):
            captured.append(prompt)
            if task_type == "deep_research_sub_queries":
                return '["q1"]'
            if task_type == "deep_research_synthesis":
                return "synth"
            return json.dumps(
                {
                    "title": "t",
                    "summary": "s",
                    "sections": [],
                    "sources": [{"title": "T", "url": "https://e.x", "snippet": "s"}],
                }
            )

        async def _fake_search(query, user_id):
            return [{"title": "T", "url": "https://e.x", "snippet": "real snippet"}]

        async def _fake_index(results, user_id):
            return 1

        async def _noop(*args, **kwargs):
            return None

        with (
            patch.object(mod, "_llm_call", _fake_llm),
            patch.object(mod, "_web_search", _fake_search),
            patch.object(mod, "_index_findings", _fake_index),
            patch.object(mod, "_save_session", _noop),
        ):
            report, steps, sources = asyncio.run(
                mod._run_research_pipeline(query="latest news of bangladesh", user_id="usr_x", max_steps=9)
            )
        self.assertTrue(captured)
        prompts = "\n".join(captured)
        self.assertIn("HONESTY LESSONS", prompts)
        self.assertIn("H-001", prompts)  # news-specific lesson reaches the model
        # বাংলা: sources থাকায় honest no-source flag থাকবে না — এটাই সঠিক অবস্থা।
        self.assertNotIn("no_web_sources", report)


if __name__ == "__main__":
    unittest.main()
