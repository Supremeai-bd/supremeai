"""Slice 7 tests: Plan -> Approve controller (real repo)।"""
import unittest

from core.orchestration.plan_act import PlanActController, PlanStep


class TestPlanActUI(unittest.TestCase):
    def test_non_destructive_plan_can_act_after_present(self):
        ran = []
        ctl = PlanActController({"read": lambda a: ran.append(a) or "ok"})
        ctl.present_plan([PlanStep("পড়ো", "read", {"f": "x"})])
        self.assertEqual(ctl.state, "ready")
        records = ctl.act()
        self.assertEqual(records[0].status, "done")
        self.assertEqual(ctl.state, "done")

    def test_destructive_requires_approve(self):
        ran = []
        ctl = PlanActController({"delete": lambda a: ran.append(a)})
        ctl.present_plan([PlanStep("মুছো", "delete", {}, destructive=True)])
        self.assertEqual(ctl.state, "awaiting_approval")
        with self.assertRaises(PermissionError):
            ctl.act()
        self.assertEqual(ran, [])
        ctl.approve()
        ctl.act()
        self.assertEqual(len(ran), 1)

    def test_reject_skips_everything(self):
        ctl = PlanActController({"t": lambda a: "ok"})
        ctl.present_plan([PlanStep("কিছু", "t", {}, destructive=True)])
        ctl.reject()
        self.assertEqual(ctl.state, "rejected")
        self.assertTrue(all(r.status == "skipped" for r in ctl.records))

    def test_step_failure_stops_rest(self):
        def boom(args):
            raise RuntimeError("ভেঙেছে")

        ctl = PlanActController({"ok_tool": lambda a: "ok", "bad": boom})
        ctl.present_plan([PlanStep("১", "ok_tool"), PlanStep("২", "bad"), PlanStep("৩", "ok_tool")])
        records = ctl.act()
        self.assertEqual([r.status for r in records], ["done", "failed", "skipped"])
        self.assertEqual(ctl.state, "failed")
