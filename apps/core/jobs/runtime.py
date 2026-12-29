"""Background jobs + scheduled follow-ups (dsh `jobs/` + `schedule/`-এর Python রূপ)।

Deterministic synchronous runtime: clock inject করা যায়, thread/network লাগে না,
ফলে test পুরোপুরি নিয়ন্ত্রণযোগ্য। Production-এ একই interface-এর ওপর
আসল worker (Render worker/Redis queue) বসবে।

SupremeAI-এ বাস্তব জায়গা: render-worker service ও zero_cost_queue-এর পাশে।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_JOBS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Job:
    job_id: str
    name: str
    run_at: float  # logical/monotonic বা epoch — clock-এর সাথে একই একক
    payload: dict = field(default_factory=dict)
    status: str = "scheduled"  # scheduled | done | failed
    attempts: int = 0
    result: object = None
    error: str = ""


class JobRuntime:
    def __init__(self, clock: Callable[[], float] = time.time,
                 handlers: dict[str, Callable[[dict], object]] | None = None):
        self._clock = clock
        self.handlers: dict[str, Callable[[dict], object]] = dict(handlers or {})
        self._jobs: dict[str, Job] = {}
        self._counter = 0

    def register(self, name: str, handler: Callable[[dict], object]) -> None:
        self.handlers[name] = handler

    def schedule(self, name: str, payload: dict | None = None, run_at: float | None = None,
                 job_id: str | None = None) -> Job:
        if name not in self.handlers:
            raise ValueError(f"handler '{name}' register করা নেই")
        self._counter += 1
        jid = job_id or f"job-{self._counter}"
        if jid in self._jobs:
            raise ValueError(f"job '{jid}' ইতিমধ্যে আছে")
        job = Job(job_id=jid, name=name, run_at=self._clock() if run_at is None else run_at,
                  payload=dict(payload or {}))
        self._jobs[jid] = job
        return job

    def due_jobs(self) -> list[Job]:
        now = self._clock()
        return [j for j in self._jobs.values() if j.status == "scheduled" and j.run_at <= now]

    def run_due(self) -> list[Job]:
        """সময় হয়েছে এমন সব job চালায়; fail হলে status=failed, থামে না (বাকিগুলোও চলে)।"""
        ran = []
        for job in self.due_jobs():
            job.attempts += 1
            try:
                job.result = self.handlers[job.name](job.payload)
                job.status = "done"
            except Exception as e:
                job.status = "failed"
                job.error = str(e)
            ran.append(job)
        return ran

    def get(self, job_id: str) -> Job:
        return self._jobs[job_id]

    def jobs(self) -> list[Job]:
        return list(self._jobs.values())
