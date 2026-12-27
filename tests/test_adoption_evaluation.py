"""Evaluation corpus + end-to-end integration: একটা chat turn-এ সব একসাথে।"""
import unittest

from core.agents.runtime.loop_guard import LoopGuard
from core.agents.skill_catalog import LazySkillsCatalog, SkillEntry
from core.evaluation.session_corpus import run_corpus
from core.knowledge.context_compaction import (
    Compactor,
    MemorySpillStorage,
    Message,
    ToolOutputSpiller,
    offload_rejected_images,
    total_tokens,
)
from core.policy.capability_seam import (
    CapabilityDefinition,
    CapabilitySeam,
    PlanApprovalGate,
    SandboxTier,
    StaticPolicyProvider,
)
from core.session_events.event_log import AppendOnlySessionLog, InMemoryEventStore


class TestCorpus(unittest.TestCase):
    def test_default_corpus_all_pass(self):
        report = run_corpus()
        for r in report.results:
            self.assertTrue(r.passed, f"{r.name} FAIL: {r.details}")
        self.assertTrue(report.ok)
        self.assertEqual(report.passed_count, 5)


class TestEndToEndTurn(unittest.TestCase):
    """একটা autonomous chat turn: plan → approve → policy → tool(result spill) →
    guard reminder → compaction → event log-এ সব append → replay।"""

    def test_full_turn_pipeline(self):
        # --- setup: সব phase একসাথে
        log = AppendOnlySessionLog(InMemoryEventStore())
        gate = PlanApprovalGate()
        seam = CapabilitySeam(StaticPolicyProvider())
        seam.register(CapabilityDefinition(name="browser_read", required_scope="browser:read"))
        seam.register(CapabilityDefinition(name="db_write", required_scope="db:write",
                                           risk_level="R2", sandbox_tier=SandboxTier.WORKSPACE_WRITE))
        catalog = LazySkillsCatalog([
            SkillEntry(name="research", summary="ওয়েব গবেষণার নিয়ম", body="SKILL.md গবেষণা নির্দেশনা " * 400)
        ])
        spiller = ToolOutputSpiller(MemorySpillStorage(), max_inline_tokens=200)
        guard = LoopGuard(remind_at=2, block_at=4)
        compactor = Compactor(token_budget=1500, keep_recent=3)

        sid = "e2e-1"
        # 1) skill lazy-load (catalog-এ শুধু ১ লাইন গেছে, body এখন load)
        self.assertNotIn("SKILL.md", str(catalog.catalog()))
        skill = catalog.load("research")
        self.assertTrue(skill.entry.instruction_bearing)

        # 2) plan প্রস্তাব → user approve (Plan gate, Phase 2)
        gate.propose("plan-1", "ব্রাউজার থেকে পড়ে DB-তে লিখব", "db_write")
        log.append(sid, "turn/start", {"turn": 1})
        log.append(sid, "plan/proposed", {"plan": "plan-1"})
        with self.assertRaises(PermissionError):
            gate.mark_executed("plan-1")  # approve ছাড়া execute নয় ✅ test নিজেই যাচাই করে
        gate.approve("plan-1")
        log.append(sid, "plan/approved", {"plan": "plan-1"})

        # 3) policy preview + authorize (read capability সরাসরি)
        preview = seam.preview("browser_read", frozenset({"browser:read"}))
        self.assertTrue(preview.allowed)
        self.assertTrue(seam.authorize("browser_read", "agent-1", frozenset({"browser:read"})).allowed)

        # 4) tool call + বড় output spill + guard reminder ধারাবাহিকতা
        big_page = "পেজের বিষয়বস্তু " * 3000
        reminders = []
        for _ in range(3):
            d = guard.check("browser_read", {"url": "https://example.com"})
            if d.reminder:
                reminders.append(d.reminder)
        self.assertTrue(reminders)  # একই call বারবার → reminder এসেছে
        spilled = spiller.spill_if_needed(big_page, tool_name="browser_read")
        self.assertTrue(spilled.spilled)
        log.append(sid, "tool/call", {"tool": "browser_read", "locator": spilled.locator})
        log.append(sid, "tool/result", {"spilled": True})

        # 5) ভিশন reject → image offload (turn মরে না)
        msgs = [Message("user", "ছবিটা দেখো", is_image=True, image_bytes=999),
                Message("tool", spilled.text_for_model, tool_name="browser_read")] + \
               [Message("user", f"followup {i} " * 30) for i in range(10)]
        msgs, changed = offload_rejected_images(msgs, route_accepts_image=False)
        self.assertTrue(changed)

        # 6) compaction → budget-এ নামে
        result = compactor.compact_if_needed(msgs)
        self.assertLessEqual(total_tokens(result.messages), 1500)

        # 7) turn শেষ + event log replay (crash-safe projection)
        log.append(sid, "turn/end", {"status": "success"})
        gate.mark_executed("plan-1")
        proj = log.replay(sid)
        self.assertEqual(proj.state, "Success")
        self.assertEqual(proj.turn_count, 1)
        types = [e.type for e in log.events(sid)]
        self.assertEqual(types[0], "turn/start")
        self.assertIn("plan/approved", types)
        self.assertGreaterEqual(proj.last_seq, 5)


if __name__ == "__main__":
    unittest.main()
