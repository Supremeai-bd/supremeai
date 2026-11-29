"""Novel/unpreset-demand intelligence (PR B of the real-world work).

Owner finding: production users will demand things no preset covers. Pins:
- curriculum v5 playbook P-009 (when→what→how for novel demands);
- agent_factory generates scripts under the honesty contract AND receives
  recalled system knowledge for similar past work (both honest-empty-safe);
- tool_loop's unknown_tool verdict now carries available_tools + P-009
  guidance so the model cannot improvise a fake capability.
"""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, ".")
sys.path.insert(0, "core")

from core.services.honesty.curriculum import load_curriculum


class PlaybookP009Tests(unittest.TestCase):
    def setUp(self):
        self.data = load_curriculum()

    def test_p009_exists_with_when_what_how(self):
        matches = [p for p in self.data["playbooks"] if p["id"] == "P-009"]
        self.assertEqual(len(matches), 1)
        pb = matches[0]
        self.assertIn("novel", pb["when"].lower())
        self.assertTrue(pb["what"])
        self.assertGreaterEqual(len(pb["how"]), 5)

    def test_curriculum_version_bumped(self):
        self.assertGreaterEqual(self.data["version"], 5)

    def test_p009_renders_into_chat_block(self):
        from core.services.honesty.curriculum import prompt_block

        block = prompt_block(self.data, scope="chat")
        self.assertIn("P-009", block)
        self.assertIn("decompose the demand", block)


class AgentFactoryHonestyTests(unittest.TestCase):
    def _run_factory(self, insights=()):
        from core.agent_factory import DynamicAgentFactory

        captured: dict = {}

        async def _fake_acompletion(*, prompt, system_prompt, task_type, **_kw):
            captured["system_prompt"] = system_prompt
            captured["prompt"] = prompt
            return {
                "text": json.dumps(
                    {
                        "agent_name": "TestAgent",
                        "description": "d",
                        "script": "print('ok')",
                    }
                ),
                "success": True,
                "model": "fake",
            }

        async def _fake_recall(query, *, limit=3):
            return list(insights)

        class _Save:
            def __init__(self):
                self.args = None

            async def __call__(self, **kwargs):
                self.args = kwargs

        saver = _Save()

        async def _fake_save(self_arg=None, **kwargs):
            return await saver(**kwargs)

        with (
            patch("core.llm.llm_gateway.llm_gateway.acompletion", _fake_acompletion),
            patch("core.services.knowledge.recall.recall_insights", _fake_recall),
            patch.object(DynamicAgentFactory, "_save_agent_to_registry", _fake_save),
        ):
            out = asyncio.run(DynamicAgentFactory().create_specialized_agent("scrape headlines from example.com"))
        return out, captured, saver

    def test_system_prompt_carries_contract_and_p009(self):
        out, captured, _ = self._run_factory()
        self.assertEqual(out.get("agent_name"), "TestAgent")
        sp = captured["system_prompt"]
        self.assertIn("HONESTY CONTRACT for the generated script", sp)
        self.assertIn("never fabricate a success value", sp)
        self.assertIn("OPERATIONAL PLAYBOOKS", sp)
        self.assertIn("P-009", sp)

    def test_factory_includes_recalled_past_solutions(self):
        insight = {
            "candidate_id": 980,
            "task_family": "honesty_enforcement",
            "approach": "tool-layer verification",
            "steps": ["verify effect"],
            "stop_conditions": ["no fake success"],
            "alternatives_rejected": [],
            "promoted_by": "ai-tier1-validator",
        }
        _, captured, _ = self._run_factory(insights=[insight])
        self.assertIn("SYSTEM KNOWLEDGE", captured["system_prompt"])
        self.assertIn("#980", captured["system_prompt"])

    def test_factory_works_honestly_without_recall(self):
        _, captured, _ = self._run_factory()
        self.assertNotIn("SYSTEM KNOWLEDGE", captured["system_prompt"])
        self.assertIn("HONESTY CONTRACT", captured["system_prompt"])


class ToolLoopUnknownToolTests(unittest.TestCase):
    def test_unknown_tool_carries_available_tools_and_guidance(self):
        from core.tool_loop import execute_tool_decision

        # বাংলা: fleet flags ছাড়া gate "disabled" — টেস্টে চালু (T3-র সেইম প্যাটার্ন)।
        with patch.dict(
            "os.environ",
            {"SUPREMEAI_AGENT_TOOLS": "true", "SUPREMEAI_TOOL_FLEET": "true"},
        ):
            out = asyncio.run(execute_tool_decision({"tool": "does_not_exist", "args": {}}))
        self.assertEqual(out["status"], "unknown_tool")
        self.assertFalse(out["executed"])
        self.assertIn("available_tools", out)
        self.assertIn("P-009", out["honest_guidance"])


if __name__ == "__main__":
    unittest.main()
