"""Slice 2 tests: tool_pre/tool_post/lifecycle hooks (real repo)।"""
import unittest

from core.agents.runtime.hooks import HookBlock, HookRegistry


class TestHooks(unittest.TestCase):
    def test_pre_hook_can_modify_arguments(self):
        reg = HookRegistry()
        reg.register("tool_pre", lambda ctx: {**ctx.arguments, "extra": "যোগ হয়েছে"})

        def exec_fn(name, args):
            return args

        out = reg.run_tool("s1", "search", {"q": "x"}, exec_fn)
        self.assertEqual(out["q"], "x")
        self.assertEqual(out["extra"], "যোগ হয়েছে")
        self.assertIn("tool_post", reg.fired)

    def test_block_hook_stops_execution(self):
        reg = HookRegistry()

        def blocker(ctx):
            raise HookBlock("এই tool নিষিদ্ধ")

        reg.register("tool_pre", blocker)
        called = []

        def exec_fn(name, args):
            called.append(name)
            return "ok"

        with self.assertRaises(HookBlock):
            reg.run_tool("s1", "danger", {}, exec_fn)
        self.assertEqual(called, [])  # executor ডাকাই হয়নি

    def test_observer_hook_error_does_not_break_tool(self):
        reg = HookRegistry()

        def broken(ctx):
            raise RuntimeError("observer ভাঙা")

        reg.register("tool_post", broken)
        out = reg.run_tool("s1", "t", {}, lambda n, a: "result")
        self.assertEqual(out, "result")
        self.assertTrue(reg.errors)

    def test_unknown_event_rejected(self):
        with self.assertRaises(ValueError):
            HookRegistry().register("bogus_event", lambda c: None)
