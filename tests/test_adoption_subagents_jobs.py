"""Subagent tree + team board + jobs/schedule + session search/checkpoint-এর test।"""
import unittest

from core.jobs.runtime import JobRuntime
from core.orchestration.subagent_tree import SubagentTree, TeamTaskBoard
from core.session_events.event_log import AppendOnlySessionLog, InMemoryEventStore


class TestSubagents(unittest.TestCase):
    def setUp(self):
        self.log = AppendOnlySessionLog(InMemoryEventStore())
        self.log.append("parent-1", "turn/start")
        self.tree = SubagentTree(self.log)

    def test_fresh_spawn_and_complete_with_parent_receipt(self):
        child = self.tree.spawn("parent-1", "scout-1", seed_history=False, task="খুঁজে দেখো")
        self.assertFalse(child.seeded)
        self.tree.send("scout-1", "এই লিংকটা দেখো")
        self.tree.complete("scout-1", "পেয়ে গেছি")
        self.assertEqual(self.tree.get("scout-1").status, "done")
        parent_events = self.log.events("parent-1")
        self.assertTrue(any(e.type == "subagent/result" for e in parent_events))

    def test_seeded_spawn_copies_history(self):
        self.log.append("parent-1", "tool/call", {"tool": "search"})
        child = self.tree.spawn("parent-1", "coder-1", seed_history=True, task="কোড লেখো")
        self.assertTrue(child.seeded)
        child_events = self.log.events(child.session_id)
        self.assertTrue(any(e.type == "tool/call" for e in child_events))

    def test_message_to_done_agent_rejected_and_interrupt(self):
        self.tree.spawn("parent-1", "a1")
        self.tree.interrupt("a1", "থামাও")
        self.assertEqual(self.tree.get("a1").status, "interrupted")
        self.tree.spawn("parent-1", "a2")
        self.tree.complete("a2", "শেষ")
        with self.assertRaises(ValueError):
            self.tree.send("a2", "আরও করো")

    def test_duplicate_agent_id_rejected(self):
        self.tree.spawn("parent-1", "dup")
        with self.assertRaises(ValueError):
            self.tree.spawn("parent-1", "dup")


class TestTeamBoard(unittest.TestCase):
    def test_dependency_order_claim_complete_flow(self):
        board = TeamTaskBoard()
        board.add("t1", "graph বানাও")
        board.add("t2", "graph ব্যবহার করো", depends_on=["t1"])
        self.assertEqual([t.task_id for t in board.ready()], ["t1"])
        with self.assertRaises(PermissionError):
            board.claim("t2", "agent-x")  # dependency শেষ হয়নি
        board.claim("t1", "agent-x")
        board.complete("t1")
        self.assertEqual([t.task_id for t in board.ready()], ["t2"])
        board.claim("t2", "agent-y")
        board.complete("t2")
        self.assertEqual(board.ready(), [])

    def test_unknown_dependency_rejected_eagerly(self):
        with self.assertRaises(ValueError):
            TeamTaskBoard().add("x", "কাজ", depends_on=["ghost"])


class TestJobs(unittest.TestCase):
    def test_schedule_future_then_run_when_due(self):
        now = [1000.0]
        rt = JobRuntime(clock=lambda: now[0])
        rt.register("email", lambda p: f"পাঠানো: {p['to']}")
        job = rt.schedule("email", {"to": "a@b.com"}, run_at=2000.0)
        self.assertEqual(rt.run_due(), [])  # এখনো সময় হয়নি
        now[0] = 2000.0
        ran = rt.run_due()
        self.assertEqual(len(ran), 1)
        self.assertEqual(job.status, "done")
        self.assertEqual(job.result, "পাঠানো: a@b.com")
        self.assertEqual(rt.run_due(), [])  # দ্বিতীয়বার চলে না

    def test_failed_job_recorded_not_crash(self):
        rt = JobRuntime(clock=lambda: 0.0)

        def boom(p):
            raise RuntimeError("SMTP down")

        rt.register("email", boom)
        job = rt.schedule("email", {})
        rt.run_due()
        self.assertEqual(job.status, "failed")
        self.assertIn("SMTP down", job.error)

    def test_unknown_handler_and_duplicate_id_rejected(self):
        rt = JobRuntime(clock=lambda: 0.0)
        with self.assertRaises(ValueError):
            rt.schedule("nope", {})
        rt.register("x", lambda p: 1)
        rt.schedule("x", {}, job_id="j1")
        with self.assertRaises(ValueError):
            rt.schedule("x", {}, job_id="j1")


class TestSessionSearchCheckpoint(unittest.TestCase):
    def setUp(self):
        self.log = AppendOnlySessionLog(InMemoryEventStore())
        self.log.append("s1", "turn/start")
        self.log.append("s1", "tool/call", {"tool": "search", "q": "graph artifact"})
        self.log.append("s1", "tool/call", {"tool": "browser", "url": "example.com"})
        self.log.append("s1", "todo/upsert", {"id": "t1", "text": "graph শেষ করা"})

    def test_search_ranks_matching_first(self):
        hits = self.log.search_events("s1", "graph")
        self.assertTrue(hits)
        self.assertEqual(hits[0].type, "tool/call")

    def test_search_type_prefix_filter(self):
        hits = self.log.search_events("s1", "graph", type_prefix="todo/")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].type, "todo/upsert")

    def test_checkpoint_restore_ignores_later_events(self):
        cp = self.log.create_checkpoint("s1", label="শুরুর অবস্থা")
        self.assertEqual(cp["at_seq"], 4)
        self.log.append("s1", "todo/done", {"id": "t1"})
        self.log.append("s1", "turn/end", {"status": "success"})
        restored = self.log.restore_checkpoint(cp)
        self.assertIn("t1", restored.todos)          # checkpoint-এর সময় todo ছিল
        self.assertEqual(restored.state, "Executing_Workflows")  # turn চলছিল তখন
        self.assertEqual(restored.last_seq, 4)
        current = self.log.replay("s1")
        self.assertNotIn("t1", current.todos)         # বাস্তব বর্তমান অবস্থা আলাদা
        self.assertEqual(current.state, "Success")


if __name__ == "__main__":
    unittest.main()
