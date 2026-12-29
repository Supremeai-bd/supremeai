"""Plan vs Act controller (Cline Plan/Act UX-এর backend state machine)।

আগের PlanApprovalGate শুধু state বদলাত; এই controller আসল ধাপ চালায়:
  plan উপস্থাপন → (destructive step থাকলে) user approval বাধ্যতামূলক →
  approve হলে step-by-step execute → কোনো step fail হলে থামে ও বাকিটা বাতিল।

React UI বাস্তব repo-তে (supremeai-public Chat) এই state-এর ওপর বোতাম বসবে;
এখানে headless controller হিসেবে পুরো আচরণ test করা যায়।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_PLAN_ACT_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class PlanStep:
    title: str
    tool: str
    arguments: dict = field(default_factory=dict)
    destructive: bool = False


@dataclass
class StepRecord:
    title: str
    status: str  # done | failed | skipped
    detail: str = ""


class PlanActController:
    def __init__(self, handlers: dict[str, Callable[[dict], object]]):
        self.handlers = handlers
        self._state = "idle"  # idle | awaiting_approval | executing | done | rejected | failed
        self._steps: list[PlanStep] = []
        self.records: list[StepRecord] = []

    @property
    def state(self) -> str:
        return self._state

    def present_plan(self, steps: list[PlanStep]) -> str:
        """Plan mode: এখনো কিছু execute হয় না, শুধু উপস্থাপন।"""
        if not steps:
            raise ValueError("খালি plan উপস্থাপন করা যায় না")
        self._steps = list(steps)
        self.records = []
        needs = any(s.destructive for s in steps)
        self._state = "awaiting_approval" if needs else "ready"
        lines = ["📋 Plan:"]
        for i, s in enumerate(steps, 1):
            flag = " ⚠️ destructive" if s.destructive else ""
            lines.append(f"  {i}. {s.title} ({s.tool}){flag}")
        if needs:
            lines.append("অনুমোদনের জন্য অপেক্ষা করছি — approve বললে তবেই execute হবে।")
        return "\n".join(lines)

    def approve(self) -> None:
        if self._state not in ("awaiting_approval", "ready"):
            raise ValueError(f"এই state-এ approve হয় না: {self._state}")
        self._state = "ready"

    def reject(self) -> None:
        self._state = "rejected"
        self.records = [StepRecord(s.title, "skipped", "user reject") for s in self._steps]

    def act(self) -> list[StepRecord]:
        """Act mode: approve-এর পরই চলবে। fail হলে বাকি step skipped।"""
        if self._state == "awaiting_approval":
            raise PermissionError("destructive step-এর approval এখনো হয়নি")
        if self._state != "ready":
            raise ValueError(f"এই state-এ act হয় না: {self._state}")
        self._state = "executing"
        for s in self._steps:
            handler = self.handlers.get(s.tool)
            if handler is None:
                self.records.append(StepRecord(s.title, "failed", f"handler নেই: {s.tool}"))
                self._state = "failed"
                self._skip_remaining(s)
                break
            try:
                handler(s.arguments)
                self.records.append(StepRecord(s.title, "done"))
            except Exception as e:
                self.records.append(StepRecord(s.title, "failed", str(e)))
                self._state = "failed"
                self._skip_remaining(s)
                break
        else:
            self._state = "done"
        return self.records

    def _skip_remaining(self, failed_step: PlanStep) -> None:
        idx = self._steps.index(failed_step)
        for s in self._steps[idx + 1:]:
            self.records.append(StepRecord(s.title, "skipped", "আগের step fail"))
