"""Hooks system (Claude Code ধারণার নিজস্ব Python রূপ)।

Hook হলো নির্দিষ্ট event-এ আগে/পরে চলা callback:
  - tool_pre   : tool চলার আগে — arguments বদলাতে পারে, বা block করতে পারে
  - tool_post  : tool চলার পরে — result observe/log করতে পারে
  - session_start / plan_approved : lifecycle observer

SupremeAI-এ বাস্তব জায়গা: apps/core/orchestration/conversation_orchestrator.py
এর dispatch-এর চারপাশে (capability dispatch-এর আগে/পরে), policy gate-এর পাশাপাশি
কিন্তু policy-কে বাইপাস করতে পারে না — hook শুধু seam-এর consumer হিসেবে বসে।

নিরাপত্তা নীতি: hook exception হলে fail-closed না করে log করে এগিয়ে যাওয়া হয়
(observer hook), কিন্তু স্পষ্ট block সিদ্ধান্ত (HookBlock) সবসময় সম্মান করা হয়।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_HOOKS_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional


class HookBlock(Exception):
    """Hook tool execution আটকে দিতে চাইলে এই exception তোলে।"""


@dataclass
class HookContext:
    event: str
    tool_name: str = ""
    arguments: dict = field(default_factory=dict)
    result: object = None
    session_id: str = ""


# hook callable: (HookContext) -> Optional[dict]  (tool_pre-এ নতুন arguments ফেরত দিতে পারে)
HookFn = Callable[[HookContext], dict | None]


class HookRegistry:
    EVENTS = ("tool_pre", "tool_post", "session_start", "plan_approved", "turn_end")

    def __init__(self):
        self._hooks: dict[str, list[HookFn]] = {e: [] for e in self.EVENTS}
        self.errors: list[str] = []   # observer hook-এর exception লগ
        self.fired: list[str] = []     # কোন event কখন fire হলো (test/audit-এর জন্য)

    def register(self, event: str, fn: HookFn) -> None:
        if event not in self.EVENTS:
            raise ValueError(f"অজানা hook event '{event}'। বৈধ: {self.EVENTS}")
        self._hooks[event].append(fn)

    def fire(self, event: str, ctx: HookContext) -> HookContext:
        """সব hook চালান। tool_pre-এ ফেরত দেওয়া dict arguments replace করে।
        HookBlock উঠলে তা propagates (execution থামবে)। অন্য exception log হয়ে এগিয়ে যায়।"""
        self.fired.append(event)
        for fn in self._hooks.get(event, []):
            try:
                out = fn(ctx)
                if event == "tool_pre" and isinstance(out, dict):
                    ctx.arguments = out
            except HookBlock:
                raise
            except Exception as e:  # observer failure চলমান কাজ থামাবে না
                self.errors.append(f"{event}:{getattr(fn, '__name__', fn)} -> {e}")
        return ctx

    def run_tool(self, session_id: str, tool_name: str, arguments: dict,
                 executor: Callable[[str, dict], object]):
        """Hook দিয়ে ঘেরা tool execution — orchestrator ঠিক এভাবেই ডাকবে।"""
        ctx = HookContext(event="tool_pre", tool_name=tool_name,
                          arguments=dict(arguments), session_id=session_id)
        self.fire("tool_pre", ctx)  # HookBlock এখান থেকে propagate হয়, executor ডাকা হবে না
        result = executor(tool_name, ctx.arguments)
        post = HookContext(event="tool_post", tool_name=tool_name,
                           arguments=ctx.arguments, result=result, session_id=session_id)
        self.fire("tool_post", post)
        return post.result
