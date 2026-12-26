"""Slice 2 tests: LoopGuard repeat-reminder + timeout policy (real repo)।"""
import asyncio
import unittest

from core.agents.runtime.loop_guard import (
    LoopGuard,
    RepeatToolReminder,
    ToolTimeoutError,
)


class TestRepeatReminder(unittest.TestCase):
    def test_reminder_after_threshold_block_after_hard_limit(self):
        g = RepeatToolReminder(remind_at=3, block_at=5)
        decisions = [g.observe("search", {"q": "x"}) for _ in range(5)]
        self.assertTrue(decisions[0].allowed)
        self.assertIsNone(decisions[0].reminder)
        self.assertTrue(decisions[2].allowed)
        self.assertIsNotNone(decisions[2].reminder)
        self.assertIn("search", decisions[2].reminder)
        self.assertFalse(decisions[4].allowed)  # 5ম বার = block

    def test_different_args_not_counted_as_repeat(self):
        g = RepeatToolReminder(remind_at=3, block_at=5)
        for i in range(4):
            d = g.observe("search", {"q": f"query-{i}"})
            self.assertIsNone(d.reminder)

    def test_reset(self):
        g = RepeatToolReminder(remind_at=2, block_at=9)
        g.observe("t", {})
        g.observe("t", {})
        g.reset("t")
        d = g.observe("t", {})
        self.assertEqual(d.repeat_count, 1)


class TestTimeoutPolicy(unittest.TestCase):
    def test_slow_tool_times_out_fast_tool_passes(self):
        async def scenario():
            guard = LoopGuard(remind_at=99, block_at=999, default_timeout_s=0.05,
                              per_tool_timeouts={"fast": 1.0})

            async def slow():
                await asyncio.sleep(0.5)
                return "slow-done"

            async def fast():
                return "fast-done"

            res, _ = await guard.execute("fast", {}, fast)
            self.assertEqual(res, "fast-done")
            with self.assertRaises(ToolTimeoutError):
                await guard.execute("slow_tool", {}, slow)

        asyncio.run(scenario())

    def test_loop_guard_blocks_repeat_before_execute(self):
        async def scenario():
            guard = LoopGuard(remind_at=2, block_at=3, default_timeout_s=5)

            async def ok():
                return "ok"

            await guard.execute("t", {"a": 1}, ok)
            await guard.execute("t", {"a": 1}, ok)
            with self.assertRaises(PermissionError):
                await guard.execute("t", {"a": 1}, ok)

        asyncio.run(scenario())
