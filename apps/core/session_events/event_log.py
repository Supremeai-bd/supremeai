"""Append-only session event log + fork/resume + projection।

OpenHands event-stream / dsh session log প্যাটার্নের Python রূপ।
SupremeAI-এর বাস্তব জায়গা:
  - apps/core/models/agent_session.py-এর পাশে নতুন event table
    (বর্তমান 6-column state row থাকবে projection/cache হিসেবে)
  - apps/core/orchestration/conversation_orchestrator.py এর dispatch থেকে event append

নীতি: event একবার লিখলে বদলানো যায় না (append-only)। State সবসময় event
থেকে replay করে তৈরি — crash/restart-এর পরেও resume সম্ভব।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SESSION_EVENTS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class SessionEvent:
    seq: int
    session_id: str
    type: str  # turn/start, tool/call, tool/result, plan/proposed, plan/approved, todo/upsert, goal/set, turn/end, await/input
    payload: dict = field(default_factory=dict)
    parent_turn_id: str | None = None
    ts: float = 0.0

    def to_dict(self) -> dict:
        return {"seq": self.seq, "session_id": self.session_id, "type": self.type,
                "payload": self.payload, "parent_turn_id": self.parent_turn_id, "ts": self.ts}

    @staticmethod
    def from_dict(d: dict) -> SessionEvent:
        return SessionEvent(seq=d["seq"], session_id=d["session_id"], type=d["type"],
                            payload=d.get("payload", {}), parent_turn_id=d.get("parent_turn_id"), ts=d.get("ts", 0.0))


class InMemoryEventStore:
    def __init__(self):
        self._by_session: dict[str, list[SessionEvent]] = {}

    def append(self, event: SessionEvent) -> None:
        self._by_session.setdefault(event.session_id, []).append(event)

    def load(self, session_id: str) -> list[SessionEvent]:
        return list(self._by_session.get(session_id, []))


class JsonLinesEventStore:
    """Crash-safe: প্রতি event এক লাইন JSON হিসেবে append হয়।"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)

    def append(self, event: SessionEvent) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")

    def load(self, session_id: str) -> list[SessionEvent]:
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ev = SessionEvent.from_dict(json.loads(line))
            if ev.session_id == session_id:
                out.append(ev)
        return sorted(out, key=lambda e: e.seq)


@dataclass
class SessionProjection:
    """Event log থেকে replay করে তৈরি বর্তমান অবস্থা (= পুরনো state row-এর সমতুল্য)।"""

    session_id: str
    state: str = "Idle"  # AgentSessionState-এর সাথে মিলিয়ে নাম
    control_mode: str = "agent"
    todos: dict[str, str] = field(default_factory=dict)
    goal: str | None = None
    last_seq: int = 0
    turn_count: int = 0


_STATE_BY_EVENT = {
    "turn/start": "Executing_Workflows",
    "plan/proposed": "Awaiting_Human_Input",
    "await/input": "Awaiting_Human_Input",
    "plan/approved": "Executing_Workflows",
    "turn/end:success": "Success",
    "turn/end:failed": "Failed",
    "circuit/open": "Circuit_Breaker_Open",
}


class AppendOnlySessionLog:
    def __init__(self, store, clock: Callable[[], float] = time.time):
        self.store = store
        self._clock = clock
        self._seq: dict[str, int] = {}

    # --- append (একমাত্র লেখার পথ; update/delete API ইচ্ছে করে নেই) -----
    def append(self, session_id: str, type: str, payload: dict | None = None,
               parent_turn_id: str | None = None) -> SessionEvent:
        seq = self._seq.get(session_id, 0) + 1
        # store থেকে reload করা session-এর seq ধারাবাহিক রাখতে:
        existing = self.store.load(session_id)
        if existing:
            seq = max(seq, max(e.seq for e in existing) + 1)
        ev = SessionEvent(seq=seq, session_id=session_id, type=type,
                          payload=payload or {}, parent_turn_id=parent_turn_id, ts=self._clock())
        self.store.append(ev)
        self._seq[session_id] = seq
        return ev

    def events(self, session_id: str) -> list[SessionEvent]:
        return self.store.load(session_id)

    # --- projection / resume ---------------------------------------------
    def replay(self, session_id: str, upto_seq: int | None = None) -> SessionProjection:
        proj = SessionProjection(session_id=session_id)
        for ev in self.events(session_id):
            if upto_seq is not None and ev.seq > upto_seq:
                break
            proj.last_seq = ev.seq
            if ev.type == "turn/start":
                proj.turn_count += 1
                proj.state = "Executing_Workflows"
            elif ev.type == "turn/end":
                proj.state = "Success" if ev.payload.get("status") == "success" else "Failed"
            elif ev.type in _STATE_BY_EVENT:
                proj.state = _STATE_BY_EVENT[ev.type]
            elif ev.type == "todo/upsert":
                proj.todos[str(ev.payload.get("id"))] = str(ev.payload.get("text", ""))
            elif ev.type == "todo/done":
                proj.todos.pop(str(ev.payload.get("id")), None)
            elif ev.type == "goal/set":
                proj.goal = ev.payload.get("goal")
            elif ev.type == "control/set":
                proj.control_mode = ev.payload.get("mode", proj.control_mode)
        return proj

    # --- fork -------------------------------------------------------------
    def fork(self, session_id: str, new_session_id: str, at_seq: int | None = None) -> list[SessionEvent]:
        src = self.events(session_id)
        if at_seq is not None:
            src = [e for e in src if e.seq <= at_seq]
        forked: list[SessionEvent] = []
        for e in src:
            ne = SessionEvent(seq=len(forked) + 1, session_id=new_session_id, type=e.type,
                              payload=dict(e.payload), parent_turn_id=e.parent_turn_id, ts=e.ts)
            self.store.append(ne)
            forked.append(ne)
        self.append(new_session_id, "session/forked", {"from_session": session_id, "from_seq": at_seq or (src[-1].seq if src else 0)})
        return forked

    # --- search (dsh session-search/session-query-এর ধারণা) ----------------
    def search_events(self, session_id: str, query: str, type_prefix: str | None = None,
                      limit: int = 10) -> list[SessionEvent]:
        """Token-overlap ranking দিয়ে session event খোঁজা (payload + type-এর ওপর)।"""
        terms = [t for t in query.lower().split() if t]
        scored: list[tuple[int, SessionEvent]] = []
        for ev in self.events(session_id):
            if type_prefix and not ev.type.startswith(type_prefix):
                continue
            hay = (ev.type + " " + json.dumps(ev.payload, ensure_ascii=False)).lower()
            score = sum(hay.count(t) for t in terms)
            if score > 0 or not terms:
                scored.append((score, ev))
        scored.sort(key=lambda pair: (-pair[0], pair[1].seq))
        return [ev for _, ev in scored[:limit]]

    # --- checkpoint / restore (Gemini-ধাঁচের checkpointing) ----------------
    def create_checkpoint(self, session_id: str, label: str = "") -> dict:
        """বর্তমান projection-কে একটা seq-এ স্থির করে রাখে; পরে সেখান থেকে restore করা যায়।"""
        proj = self.replay(session_id)
        checkpoint = {
            "session_id": session_id,
            "at_seq": proj.last_seq,
            "label": label,
            "state": proj.state,
            "todos": dict(proj.todos),
            "goal": proj.goal,
        }
        self.append(session_id, "checkpoint/created", {"at_seq": proj.last_seq, "label": label})
        return checkpoint

    def restore_checkpoint(self, checkpoint: dict) -> SessionProjection:
        """Checkpoint-এর পরের event গুলো উপেক্ষা করে সেখানকার projection ফেরত দেয়।"""
        return self.replay(checkpoint["session_id"], upto_seq=int(checkpoint["at_seq"]))
