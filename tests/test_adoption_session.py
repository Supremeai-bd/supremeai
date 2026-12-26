"""Append-only session event log: append / replay / fork / crash-safe resume-এর test।"""
import tempfile
import unittest
from pathlib import Path

from core.session_events.event_log import (
    AppendOnlySessionLog,
    InMemoryEventStore,
    JsonLinesEventStore,
)


class TestSessionLog(unittest.TestCase):
    def setUp(self):
        self.log = AppendOnlySessionLog(InMemoryEventStore())

    def test_append_sequential_and_replay_projection(self):
        self.log.append("s1", "turn/start", {"turn": 1})
        self.log.append("s1", "tool/call", {"tool": "search"})
        self.log.append("s1", "await/input", {"prompt": "অনুমতি দিন"})
        proj = self.log.replay("s1")
        self.assertEqual(proj.state, "Awaiting_Human_Input")
        self.assertEqual(proj.turn_count, 1)
        self.assertEqual(proj.last_seq, 3)
        seqs = [e.seq for e in self.log.events("s1")]
        self.assertEqual(seqs, [1, 2, 3])

    def test_todo_and_goal_survive_replay(self):
        self.log.append("s1", "todo/upsert", {"id": "t1", "text": "graph artifact"})
        self.log.append("s1", "goal/set", {"goal": "Phase 0 শেষ করা"})
        proj = self.log.replay("s1")
        self.assertEqual(proj.todos, {"t1": "graph artifact"})
        self.assertEqual(proj.goal, "Phase 0 শেষ করা")

    def test_turn_end_sets_final_state(self):
        self.log.append("s1", "turn/start")
        self.log.append("s1", "turn/end", {"status": "success"})
        self.assertEqual(self.log.replay("s1").state, "Success")

    def test_fork_copies_prefix_then_diverges(self):
        self.log.append("s1", "turn/start")
        self.log.append("s1", "tool/call", {"tool": "a"})
        self.log.append("s1", "tool/call", {"tool": "b"})
        forked = self.log.fork("s1", "s2", at_seq=2)
        self.assertEqual(len(forked), 2)
        self.assertEqual([e.payload.get("tool") for e in forked], [None, "a"])
        # মূল session অপরিবর্তিত, fork আলাদা করে এগোয়
        self.log.append("s2", "tool/call", {"tool": "z"})
        self.assertEqual(len(self.log.events("s1")), 3)
        self.assertEqual(self.log.events("s2")[-1].payload["tool"], "z")
        fmeta = [e for e in self.log.events("s2") if e.type == "session/forked"]
        self.assertTrue(fmeta)

    def test_no_mutation_api_on_log(self):
        # append-only ডিজাইন: update/delete method থাকা উচিত নয়
        self.assertFalse(hasattr(self.log, "update"))
        self.assertFalse(hasattr(self.log, "delete"))


class TestCrashSafeResume(unittest.TestCase):
    def test_jsonlines_store_survives_new_instance(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "events.jsonl"
            log1 = AppendOnlySessionLog(JsonLinesEventStore(path))
            log1.append("sx", "turn/start")
            log1.append("sx", "todo/upsert", {"id": "t9", "text": "টিক থাকুক"})
            # "crash": নতুন instance, একই ফাইল থেকে পড়ে
            log2 = AppendOnlySessionLog(JsonLinesEventStore(path))
            proj = log2.replay("sx")
            self.assertEqual(proj.todos, {"t9": "টিক থাকুক"})
            self.assertEqual(proj.state, "Executing_Workflows")
            # নতুন append-এ seq ধারাবাহিক থাকে (reload সামলায়)
            ev = log2.append("sx", "turn/end", {"status": "success"})
            self.assertEqual(ev.seq, 3)
            self.assertEqual(AppendOnlySessionLog(JsonLinesEventStore(path)).replay("sx").state, "Success")


if __name__ == "__main__":
    unittest.main()
