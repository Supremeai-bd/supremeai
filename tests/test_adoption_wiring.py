"""Slice 11 wiring tests: chat-loop spill hook + tool-loop LoopGuard flag (real repo)।

Flag OFF আচরণ অপরিবর্তিত থাকাটাই এখানে সবচেয়ে গুরুত্বপূর্ণ প্রমাণ —
default-এ কোনো নতুন আচরণ production-এ ঢুকবে না।
"""
import os
import re
import tempfile
import unittest
from unittest import mock


class TestChatLoopSpillWiring(unittest.TestCase):
    def test_flag_off_truncates_exactly_like_before(self):
        from core.agents.runtime.agent_chat_loop import (
            _observation_for_history,
            _truncate,
        )

        big = "x" * 9000
        # বাংলা: spill এখন default ON (audit P1); off অবস্থা explicit "0" দিয়ে।
        with mock.patch.dict(os.environ, {"SUPREMEAI_CONTEXT_ENGINE_ENABLED": "0"}, clear=True):
            self.assertEqual(_observation_for_history(big, "browser_read"), _truncate(big))

    def test_flag_on_spills_with_retrievable_locator(self):
        from core.agents.runtime.agent_chat_loop import _observation_for_history
        from core.knowledge.spill_stores import FileSpillStorage

        big = "বড় আউটপুট " * 1500
        with tempfile.TemporaryDirectory() as td:
            env = {"SUPREMEAI_CONTEXT_ENGINE_ENABLED": "true", "SUPREMEAI_SPILL_DIR": td}
            with mock.patch.dict(os.environ, env, clear=True):
                out = _observation_for_history(big, "browser_read")
            m = re.search(r"locator=(spill://\S+)", out)
            self.assertIsNotNone(m, "spill locator আসা উচিত")
            self.assertLess(len(out), len(big))
            self.assertEqual(FileSpillStorage(td).get(m.group(1)), big)


class TestToolLoopGuardWiring(unittest.TestCase):
    def test_guard_flag_default_on_and_env_off(self):
        # বাংলা (২০২৬-১২-২৯ audit P1 triage): LoopGuard এখন default ON —
        # unset = True; explicit off ("0") = False।
        from core.tool_loop import loop_guard_enabled

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(loop_guard_enabled())
        with mock.patch.dict(os.environ, {"SUPREMEAI_LOOP_GUARD_ENABLED": "0"}):
            self.assertFalse(loop_guard_enabled())
        with mock.patch.dict(os.environ, {"SUPREMEAI_LOOP_GUARD_ENABLED": "true"}):
            self.assertTrue(loop_guard_enabled())

    def test_loop_guard_singleton_blocks_repeats(self):
        from core.tool_loop import _get_loop_guard

        guard = _get_loop_guard()
        tool = "adoption_wiring_probe_tool"
        decision = None
        for _ in range(10):
            decision = guard.check(tool, {"probe": 1})
        self.assertIsNotNone(decision)
        self.assertFalse(decision.allowed)
        self.assertTrue(decision.reminder)


if __name__ == "__main__":
    unittest.main()
