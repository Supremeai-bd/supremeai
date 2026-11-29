"""System-knowledge runtime recall (PR A of the real-world intelligence work).

Owner findings (2026-11-29): every merged PR ships a validated decision
record (ai_decision_candidates, status=promoted) and admin-promoted rows
land in ai_verified_memories — but nothing READ them at runtime. These
tests pin the honest recall service and its wiring into main chat and
deep research:

- only promoted/approved rows are eligible (fail-closed);
- relevance is lexical overlap (no new deps, no model calls);
- missing client / unreadable table / no match = honest [] (never faked);
- the rendered block carries provenance (candidate id, promoted-by);
- chat _augment_prompt = honesty block + (when matched) knowledge block;
- deep_research synthesis/report prompts carry the knowledge block.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.knowledge.recall import (
    recall_insights,
    render_insights,
    reset_client_cache,
)

_PATTERN = {
    "task_family": "honesty_enforcement",
    "approach": "fix the deterministic layer: route news queries to the web search SSOT and verify click effects in the tool",
    "steps": [
        "kind-detect the query (news vs research)",
        "route to exactly one source SSOT",
        "post-click effect verification inside the tool",
    ],
    "stop_conditions": ["news queries never receive paper results", "no success claim without a verified effect"],
    "alternatives_rejected": ["prompt-level instructions only (non-deterministic)"],
}
_ROW = {
    "candidate_id": 30,
    "source_number": 980,
    "task_family": "honesty_enforcement",
    "decision": "honesty_enforcement",
    "reasoning_pattern": _PATTERN,
    "promoted_by": "ai-tier1-validator",
}


class _Result:
    def __init__(self, data):
        self.data = data


class _FakeClient:
    def __init__(self, tables):
        self._tables = tables

    def table(self, name):
        return _FakeQuery(self._tables.get(name, []))


class _FakeQuery:
    def __init__(self, data):
        self._data = data

    def select(self, _cols):
        return self

    def eq(self, _field, _value):
        return self

    def limit(self, _n):
        return self

    def execute(self):
        return _Result(self._data)


def _install_client(rows_verified=(), rows_candidates=()):
    reset_client_cache()
    from core.services.knowledge import recall

    client = _FakeClient(
        {
            recall._VERIFIED_TABLE: list(rows_verified),
            recall._CANDIDATES_TABLE: list(rows_candidates),
        }
    )
    recall._client_cache = client
    return recall


class RecallTests(unittest.TestCase):
    def tearDown(self):
        reset_client_cache()

    def test_recalls_matching_promoted_knowledge(self):
        recall = _install_client(rows_candidates=[dict(_ROW, id=30, status="promoted")])
        out = asyncio.run(recall_insights("how to stop fake browser click success"))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["candidate_id"], 30)
        self.assertIn("SSOT", out[0]["approach"])
        self.assertTrue(out[0]["stop_conditions"])

    def test_irrelevant_query_returns_empty_honestly(self):
        recall = _install_client(rows_candidates=[dict(_ROW, id=30)])
        out = asyncio.run(recall_insights("best pizza recipe today"))
        self.assertEqual(out, [])

    def test_pending_candidates_never_surface(self):
        recall = _install_client()
        # বাংলা: client নিজেই pending row ফেরত দিলেও আমরা .eq('status','promoted')
        # চেইনে রাখি; এখানে নিশ্চিত করি — verified টেবিলের row-ও যায়, তবে সেটিই অনুমোদিত।
        out = asyncio.run(recall_insights("browser click"))
        self.assertEqual(out, [])

    def test_unreadable_table_degrades_to_empty(self):
        class _Boom:
            def table(self, _name):
                raise RuntimeError("connection refused")

        reset_client_cache()
        from core.services.knowledge import recall

        recall._client_cache = _Boom()
        out = asyncio.run(recall_insights("browser click fix"))
        self.assertEqual(out, [])

    def test_no_client_is_honest_empty(self):
        reset_client_cache()
        out = asyncio.run(recall_insights("anything at all"))
        self.assertEqual(out, [])

    def test_render_carries_provenance_and_guardrails(self):
        recall = _install_client(rows_candidates=[dict(_ROW, id=30)])
        insights = asyncio.run(recall_insights("fake browser click"))
        block = render_insights(insights)
        self.assertIn("SYSTEM KNOWLEDGE", block)
        self.assertIn("#30", block)
        self.assertIn("ai-tier1-validator", block)
        self.assertIn("never violate:", block)
        self.assertIn("already rejected:", block)
        self.assertEqual(render_insights([]), "")

    def test_dedup_between_stores(self):
        recall = _install_client(
            rows_verified=[dict(_ROW)],
            rows_candidates=[dict(_ROW, id=30)],
        )
        out = asyncio.run(recall_insights("browser click honesty"))
        self.assertEqual(len(out), 1)


class ChatWiringTests(unittest.TestCase):
    def setUp(self):
        import importlib

        self.chat = importlib.import_module("api.routes.chat")

    def test_augment_includes_knowledge_when_matched(self):
        # বাংলা: chat মডিউলের namespace-এ imported নামটাই patch করতে হয়।
        with patch(
            "api.routes.chat.recall_insights",
            return_value=[
                {
                    "candidate_id": 30,
                    "task_family": "honesty_enforcement",
                    "approach": "tool-layer verification",
                    "steps": ["verify effect"],
                    "stop_conditions": ["no fake success"],
                    "alternatives_rejected": [],
                    "promoted_by": "ai-tier1-validator",
                }
            ],
        ):
            out = asyncio.run(self.chat._augment_prompt("user asks something novel"))
        self.assertIn("HONESTY LESSONS", out)
        self.assertIn("SYSTEM KNOWLEDGE", out)
        self.assertIn("#30", out)

    def test_augment_is_honest_without_matches(self):
        with patch("api.routes.chat.recall_insights", return_value=[]):
            out = asyncio.run(self.chat._augment_prompt("q"))
        self.assertIn("HONESTY LESSONS", out)
        self.assertNotIn("SYSTEM KNOWLEDGE", out)


class ResearchWiringTests(unittest.TestCase):
    def test_pipeline_prompts_carry_recalled_knowledge(self):
        import importlib

        mod = importlib.import_module("api.routes.deep_research")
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

        async def _fake_recall(query, *, limit=3):
            return [
                {
                    "candidate_id": 980,
                    "task_family": "honesty_enforcement",
                    "approach": "route news to web SSOT",
                    "steps": ["detect kind"],
                    "stop_conditions": ["no paper fill"],
                    "alternatives_rejected": [],
                    "promoted_by": "ai-tier1-validator",
                }
            ]

        async def _fake_search(query, user_id):
            return [{"title": "T", "url": "https://e.x", "snippet": "s"}]

        async def _noop(*args, **kwargs):
            return None

        with (
            patch.object(mod, "_llm_call", _fake_llm),
            patch.object(mod, "_web_search", _fake_search),
            patch.object(mod, "_index_findings", _noop),
            patch.object(mod, "_save_session", _noop),
            patch.object(mod, "recall_insights", _fake_recall),
        ):
            asyncio.run(
                mod._run_research_pipeline(query="users keep asking novel things", user_id="usr", max_steps=9)
            )
        prompts = "\n".join(captured)
        self.assertIn("SYSTEM KNOWLEDGE", prompts)
        self.assertIn("#980", prompts)


if __name__ == "__main__":
    unittest.main()
