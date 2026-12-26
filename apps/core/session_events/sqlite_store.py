"""SQLite-backed session event store (stdlib sqlite3 — local/fallback production store)।

AppendOnlySessionLog-এর store interface (append/load)-এর বাস্তব বাস্তবায়ন।
SupremeAI-এর memory cluster-এও SQLite fallback আছে (sqlite_store.py) — একই ধাঁচ।
Postgres/Supabase store একই interface-এ পরে বসবে; এই store-ই local test ও
edge fallback হিসেবে কাজ করবে। UNIQUE(session_id, seq) — duplicate append
DB স্তরেই আটকায় (append-only অখণ্ডতার শেষ প্রতিরক্ষা)।
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from core.session_events.event_log import SessionEvent

_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_session_events (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    parent_turn_id TEXT,
    ts REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, seq)
)
"""


class SQLiteEventStore:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def append(self, event: SessionEvent) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_session_events (session_id, seq, type, payload_json, parent_turn_id, ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (event.session_id, event.seq, event.type,
                 json.dumps(event.payload, ensure_ascii=False),
                 event.parent_turn_id, event.ts),
            )
            self._conn.commit()

    def load(self, session_id: str) -> list[SessionEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq, type, payload_json, parent_turn_id, ts FROM agent_session_events "
                "WHERE session_id = ? ORDER BY seq ASC",
                (session_id,),
            ).fetchall()
        return [
            SessionEvent(seq=r[0], session_id=session_id, type=r[1],
                         payload=json.loads(r[2]), parent_turn_id=r[3], ts=r[4])
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
