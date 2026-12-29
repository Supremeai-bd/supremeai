"""Multi-agent: parent→child subagent tree + shared team task board।

DeepSeek Harness (`subagent/` + `team/`) ও deepagents প্যাটার্নের Python রূপ:
  - parent child spawn করে (fresh অথবা history-seeded — session fork দিয়ে)
  - child-কে message/interrupt পাঠানো যায়, result parent-এর কাছে ফেরে
  - team board: dependency-সহ shared task — dependency শেষ না হলে task শুরু হয় না

SupremeAI-এ বাস্তব জায়গা: apps/core/orchestration/ (conversation_orchestrator ও
FSM/DAG-এর সাথে — DAGPlanner-এর execution tiers team board-এর depended-by-র সাথে মিলবে)।
বর্তমান Tower memory-র procedural নিয়মের সাথেও মিল: work_claim → touching files ঘোষণা
বোর্ডের task claim হিসেবে এখানে বসবে।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SUBAGENTS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional

from core.session_events.event_log import AppendOnlySessionLog


@dataclass
class Subagent:
    agent_id: str
    parent_id: str | None
    session_id: str
    seeded: bool = False
    status: str = "running"  # running | done | interrupted | failed
    result: str | None = None


class SubagentTree:
    def __init__(self, log: AppendOnlySessionLog):
        self.log = log
        self._agents: dict[str, Subagent] = {}

    def spawn(self, parent_session: str, agent_id: str, seed_history: bool = False,
              task: str = "") -> Subagent:
        if agent_id in self._agents:
            raise ValueError(f"agent '{agent_id}' ইতিমধ্যে আছে")
        child_session = f"{parent_session}::{agent_id}"
        if seed_history:
            self.log.fork(parent_session, child_session)
        else:
            self.log.append(child_session, "session/created", {"fresh": True, "parent": parent_session})
        self.log.append(child_session, "task/assigned", {"task": task})
        agent = Subagent(agent_id=agent_id, parent_id=parent_session, session_id=child_session,
                         seeded=seed_history)
        self._agents[agent_id] = agent
        return agent

    def send(self, agent_id: str, message: str) -> None:
        agent = self._agents[agent_id]
        if agent.status == "done":
            raise ValueError(f"শেষ হওয়া agent '{agent_id}'-কে message পাঠানো যাবে না")
        self.log.append(agent.session_id, "parent/message", {"text": message})

    def interrupt(self, agent_id: str, reason: str = "") -> None:
        agent = self._agents[agent_id]
        agent.status = "interrupted"
        self.log.append(agent.session_id, "parent/interrupt", {"reason": reason})

    def complete(self, agent_id: str, result: str) -> None:
        agent = self._agents[agent_id]
        agent.status = "done"
        agent.result = result
        self.log.append(agent.session_id, "task/done", {"result": result})
        # parent-এর session-এও receipt (verified receipt ধারণা #1042-এর সাথে মিলে)
        self.log.append(agent.parent_id or "", "subagent/result", {"agent": agent_id, "result": result})

    def children_of(self, parent_session: str) -> list[Subagent]:
        return [a for a in self._agents.values() if a.parent_id == parent_session]

    def get(self, agent_id: str) -> Subagent:
        return self._agents[agent_id]


@dataclass
class TeamTask:
    task_id: str
    title: str
    depends_on: list[str] = field(default_factory=list)
    status: str = "pending"  # pending | claimed | done | failed
    claimed_by: str | None = None


class TeamTaskBoard:
    def __init__(self):
        self._tasks: dict[str, TeamTask] = {}

    def add(self, task_id: str, title: str, depends_on: list[str] | None = None) -> TeamTask:
        if task_id in self._tasks:
            raise ValueError(f"task '{task_id}' ইতিমধ্যে বোর্ডে আছে")
        deps = list(depends_on or [])
        unknown = [d for d in deps if d not in self._tasks]
        if unknown:
            raise ValueError(f"অজানা dependency: {unknown} — আগে সেগুলো add করুন")
        t = TeamTask(task_id=task_id, title=title, depends_on=deps)
        self._tasks[task_id] = t
        return t

    def ready(self) -> list[TeamTask]:
        """Dependency শেষ এমন pending task — শুরু করা যায়।"""
        return [t for t in self._tasks.values()
                if t.status == "pending" and all(self._tasks[d].status == "done" for d in t.depends_on)]

    def claim(self, task_id: str, agent_id: str) -> TeamTask:
        t = self._tasks[task_id]
        if t not in self.ready():
            raise PermissionError(f"task '{task_id}' এখনো ready নয় (dependency বা status)")
        t.status = "claimed"
        t.claimed_by = agent_id
        return t

    def complete(self, task_id: str) -> TeamTask:
        t = self._tasks[task_id]
        if t.status != "claimed":
            raise ValueError(f"claimed ছাড়া complete নয় (state={t.status})")
        t.status = "done"
        return t

    def fail(self, task_id: str) -> TeamTask:
        t = self._tasks[task_id]
        t.status = "failed"
        return t

    def get(self, task_id: str) -> TeamTask:
        return self._tasks[task_id]
