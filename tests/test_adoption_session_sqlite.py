"""Slice 5 tests: SQLite-backed session event store (real repo)।"""
import sqlite3
import tempfile
import unittest
from pathlib import Path


class TestSQLiteSessionStore(unittest.TestCase):
    def test_sqlite_roundtrip_and_resume(self):
        from core.policy.capability_seam import SandboxTier  # noqa: F401 (import sanity)
        from core.session_events.event_log import AppendOnlySessionLog
        from core.session_events.sqlite_store import SQLiteEventStore

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "events.db"
            log1 = AppendOnlySessionLog(SQLiteEventStore(db))
            log1.append("s9", "turn/start")
            log1.append("s9", "todo/upsert", {"id": "t1", "text": "sqlite-এ টেকে"})
            log2 = AppendOnlySessionLog(SQLiteEventStore(db))  # নতুন connection = restart-এর রূপক
            proj = log2.replay("s9")
            self.assertEqual(proj.todos, {"t1": "sqlite-এ টেকে"})
            ev = log2.append("s9", "turn/end", {"status": "success"})
            self.assertEqual(ev.seq, 3)

    def test_duplicate_seq_rejected_by_db(self):
        from core.session_events.event_log import SessionEvent
        from core.session_events.sqlite_store import SQLiteEventStore

        store = SQLiteEventStore(":memory:")
        ev = SessionEvent(seq=1, session_id="s", type="turn/start", payload={}, ts=1.0)
        store.append(ev)
        with self.assertRaises(sqlite3.IntegrityError):
            store.append(ev)  # PRIMARY KEY (session_id, seq) আটকায়
