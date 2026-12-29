"""Loop hygiene guard: repeat-tool-reminder + timeout-policy।

DeepSeek Harness-এর `guard/` প্যাটার্নের নিজস্ব বাস্তবায়ন।
SupremeAI-এর বাস্তব জায়গা: apps/core/agents/runtime/agent_tool_policy.py
এবং tool_loop নির্বাহের gate-সমূহে (flag → registry → MCP policy-এর পাশে)।

যাচাইকৃত অভাব: agent_tool_policy.py-তে repeat/timeout keyword ছিল 0।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_LOOP_GUARD_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import asyncio
import hashlib
import json
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Optional


class ToolTimeoutError(TimeoutError):
    def __init__(self, tool_name: str, timeout_s: float):
        super().__init__(f"tool '{tool_name}' timed out after {timeout_s}s")
        self.tool_name = tool_name
        self.timeout_s = timeout_s


@dataclass
class GuardDecision:
    allowed: bool
    repeat_count: int
    reminder: str | None = None
    reason: str = ""


def _signature(tool_name: str, arguments: Mapping) -> str:
    raw = tool_name + "|" + json.dumps(dict(arguments), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


class RepeatToolReminder:
    """একই tool+args বারবার কল হলে মডেলকে সতর্ক করা; চরমে block করা।"""

    def __init__(self, remind_at: int = 3, block_at: int = 8, window: int = 50):
        self.remind_at = remind_at
        self.block_at = block_at
        self.window = window
        self._recent: deque[str] = deque(maxlen=window)
        self._counts: Counter[str] = Counter()
        self._names: dict[str, str] = {}

    def observe(self, tool_name: str, arguments: Mapping | None = None) -> GuardDecision:
        sig = _signature(tool_name, arguments or {})
        self._names[sig] = tool_name
        self._recent.append(sig)
        self._counts[sig] += 1
        n = self._counts[sig]
        if n >= self.block_at:
            return GuardDecision(
                allowed=False,
                repeat_count=n,
                reminder=(
                    f"⛔ Loop guard: '{tool_name}' একই arguments দিয়ে {n} বার কল হয়েছে। "
                    "অন্য approach নিন বা এখানে শেষ করুন — আর retry করবেন না।"
                ),
                reason="repeat-block",
            )
        if n >= self.remind_at:
            return GuardDecision(
                allowed=True,
                repeat_count=n,
                reminder=(
                    f"⚠️ আপনি '{tool_name}' একই arguments দিয়ে {n} বার কল করেছেন। "
                    "ফলাফল বদলাচ্ছে না — approach বদলান বা কাজ শেষ করুন।"
                ),
                reason="repeat-reminder",
            )
        return GuardDecision(allowed=True, repeat_count=n)

    def reset(self, tool_name: str | None = None) -> None:
        if tool_name is None:
            self._recent.clear()
            self._counts.clear()
            self._names.clear()
        else:
            for sig in [s for s, name in self._names.items() if name == tool_name]:
                del self._counts[sig]
                del self._names[sig]


class TimeoutPolicy:
    """প্রতিটি tool call-এর জন্য deadline (per-tool override সহ)।"""

    def __init__(self, default_timeout_s: float = 30.0, per_tool: Mapping[str, float] | None = None):
        self.default_timeout_s = default_timeout_s
        self.per_tool = dict(per_tool or {})

    def timeout_for(self, tool_name: str) -> float:
        return self.per_tool.get(tool_name, self.default_timeout_s)

    async def run(self, tool_name: str, factory: Callable[[], Awaitable]):
        timeout_s = self.timeout_for(tool_name)
        try:
            return await asyncio.wait_for(factory(), timeout=timeout_s)
        except TimeoutError:
            raise ToolTimeoutError(tool_name, timeout_s) from None


class LoopGuard:
    """Repeat reminder + timeout একসাথে — tool_loop-এর সামনে বসবে।"""

    def __init__(self, remind_at: int = 3, block_at: int = 8, default_timeout_s: float = 30.0,
                 per_tool_timeouts: Mapping[str, float] | None = None):
        self.repeat = RepeatToolReminder(remind_at=remind_at, block_at=block_at)
        self.timeout = TimeoutPolicy(default_timeout_s=default_timeout_s, per_tool=per_tool_timeouts)

    def check(self, tool_name: str, arguments: Mapping | None = None) -> GuardDecision:
        return self.repeat.observe(tool_name, arguments)

    async def execute(self, tool_name: str, arguments: Mapping | None, factory: Callable[[], Awaitable]):
        decision = self.check(tool_name, arguments)
        if not decision.allowed:
            raise PermissionError(decision.reminder or "loop guard blocked")
        result = await self.timeout.run(tool_name, factory)
        return result, decision
