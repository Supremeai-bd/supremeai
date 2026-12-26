"""Context: spill / compaction / pruner / image-offload / budget caps-এর test।"""
import unittest

from core.knowledge.context_compaction import (
    Compactor,
    ImageBudgetCaps,
    ImageBudgetExceeded,
    ImageMeta,
    MemorySpillStorage,
    Message,
    ToolOutputSpiller,
    ToolResultPruner,
    estimate_tokens,
    fit_context,
    offload_rejected_images,
    total_tokens,
)


class TestSpill(unittest.TestCase):
    def setUp(self):
        self.storage = MemorySpillStorage()
        self.spiller = ToolOutputSpiller(self.storage, max_inline_tokens=100)

    def test_small_output_not_spilled(self):
        r = self.spiller.spill_if_needed("ছোট output", tool_name="read")
        self.assertFalse(r.spilled)
        self.assertEqual(r.text_for_model, "ছোট output")

    def test_big_output_spilled_and_retrievable(self):
        big = "বড় আউটপুট " * 2000
        r = self.spiller.spill_if_needed(big, tool_name="browser_read")
        self.assertTrue(r.spilled)
        self.assertIsNotNone(r.locator)
        self.assertIn(r.locator, r.text_for_model)
        self.assertLess(len(r.text_for_model), len(big))
        self.assertEqual(self.spiller.retrieve(r.locator), big)

    def test_protected_skill_never_spilled(self):
        body = "SKILL.md নির্দেশনা " * 1000
        r = self.spiller.spill_if_needed(body, tool_name="skill")
        self.assertFalse(r.spilled)
        r2 = self.spiller.spill_if_needed(body, tool_name="anything")
        self.assertFalse(r2.spilled)  # SKILL.md marker থাকলেই protected

    def test_storage_failure_keeps_original(self):
        class Broken:
            def put(self, k, v): raise OSError("disk full")
            def get(self, k): raise KeyError(k)

        spiller = ToolOutputSpiller(Broken(), max_inline_tokens=10)
        big = "z" * 5000
        r = spiller.spill_if_needed(big, tool_name="read")
        self.assertFalse(r.spilled)
        self.assertEqual(r.text_for_model, big)  # data loss নেই


class TestCompaction(unittest.TestCase):
    def test_under_budget_no_compaction(self):
        msgs = [Message("user", "হ্যালো")]
        r = Compactor(token_budget=1000).compact_if_needed(msgs)
        self.assertFalse(r.compacted)
        self.assertEqual(len(r.messages), 1)

    def test_long_session_actually_fits_budget(self):
        msgs = [Message("system", "sys")] + [Message("user", f"প্রশ্ন {i} " * 40) for i in range(30)]
        r = Compactor(token_budget=800, keep_recent=4).compact_if_needed(msgs)
        self.assertTrue(r.compacted)
        self.assertLessEqual(total_tokens(r.messages), 800)
        self.assertLess(r.tokens_after, r.tokens_before)
        types = [e["type"] for e in r.events]
        self.assertEqual(types[0], "compaction/start")
        self.assertEqual(types[-1], "compaction/end")

    def test_pruner_protects_skill(self):
        msgs = [
            Message("tool", "a" * 20000, tool_name="skill"),
            Message("tool", "b" * 20000, tool_name="browser"),
            Message("tool", "SKILL.md নিয়ম " * 3000, tool_name="read_file"),
        ]
        out = ToolResultPruner(max_tool_tokens=100).prune(msgs)
        self.assertEqual(out[0].content, msgs[0].content)   # skill protected
        self.assertLess(len(out[1].content), len(msgs[1].content))  # browser pruned
        self.assertEqual(out[2].content, msgs[2].content)   # SKILL.md marker protected

    def test_prune_only_path(self):
        msgs = [Message("user", "q")] + [Message("tool", "x" * 9000, tool_name="read")] + \
               [Message("user", "শেষ প্রশ্ন")]
        r = Compactor(token_budget=1000).compact_if_needed(msgs)
        self.assertTrue(r.compacted)
        self.assertTrue(any(e.get("via") == "prune-only" for e in r.events))


class TestImage(unittest.TestCase):
    def test_caps_reject_too_many_before_encode(self):
        caps = ImageBudgetCaps(max_request_images=2)
        with self.assertRaises(ImageBudgetExceeded):
            caps.validate([ImageMeta(100, 100, 10)] * 3)

    def test_caps_reject_oversize_dimension_and_bytes_and_pixels(self):
        caps = ImageBudgetCaps()
        with self.assertRaises(ImageBudgetExceeded):
            caps.validate([ImageMeta(9999, 10, 10)])
        with self.assertRaises(ImageBudgetExceeded):
            caps.validate([ImageMeta(10, 10, 99_000_000)])
        with self.assertRaises(ImageBudgetExceeded):
            caps.validate([ImageMeta(4000, 4000, 10)])  # একটাই 16M px > 12M

    def test_caps_accept_ok(self):
        ImageBudgetCaps().validate([ImageMeta(800, 600, 100_000)])  # raise করলে test fail হবে

    def test_offload_when_route_rejects(self):
        msgs = [Message("user", "", is_image=True, image_bytes=1234), Message("user", "টেক্সট")]
        out, changed = offload_rejected_images(msgs, route_accepts_image=False)
        self.assertTrue(changed)
        self.assertIn("image omitted", out[0].content)
        self.assertFalse(out[0].is_image)
        self.assertEqual(out[1].content, "টেক্সট")

    def test_no_offload_when_route_accepts(self):
        msgs = [Message("user", "", is_image=True, image_bytes=1)]
        out, changed = offload_rejected_images(msgs, route_accepts_image=True)
        self.assertFalse(changed)
        self.assertTrue(out[0].is_image)


class TestProgressiveDisclosure(unittest.TestCase):
    def test_stage_budgets(self):
        big = "ক" * 20000
        self.assertLessEqual(estimate_tokens(fit_context("discovery", big)), 1005)
        self.assertLessEqual(estimate_tokens(fit_context("activation", big)), 4005)
        self.assertEqual(fit_context("full", "ছোট"), "ছোট")


if __name__ == "__main__":
    unittest.main()
