"""core.bg_tasks — strong references for fire-and-forget asyncio tasks.

বাংলা: ``asyncio.create_task``-এর return কোনো variable-এ না রাখলে event loop
শেষ হওয়ার আগেই task object GC হয়ে যেতে পারে — ফলে coroutine অর্ধেকে বাতিল
হয় বা ``Task was destroyed but it is pending!`` দেখায় (ruff RUF006)। এই
helper প্রতিটি background task-এর শক্ত রেফারেন্স রাখে এবং শেষ হলে নিজে থেকেই
সেট থেকে সরায়; সাথে সাথে অংশ-গ্রহণ-না-করা failure-ও সৎভাবে log করে
(নীরব exception discard নিষিদ্ধ — silent-failure policy)।
"""

from __future__ import annotations

import asyncio
from typing import Any

#: সব spawn করা task-এর শক্ত রেফারেন্টার সেট (done → auto-remove)。
_PENDING: set[asyncio.Task[Any]] = set()


def _report_failure(task: asyncio.Task[Any]) -> None:
    """Done-callback: অমনোনীত failure-ও কখনো নীরব থাকতে দেবে না।"""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is None:
        return
    # lazy import: callback-সময় import করলে circular-import এড়ানো যায়।
    from core.monitoring.logging_config import logger  # noqa: PLC0415

    logger.error(f"[bg_tasks] background task failed: {exc!r}", exc_info=exc)


def spawn(coro: Any) -> asyncio.Task[Any]:
    """``asyncio.create_task`` + শক্ত রেফারেন্স + failure audit log."""
    task = asyncio.create_task(coro)
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)
    task.add_done_callback(_report_failure)
    return task


def pending_count() -> int:
    """Observability: কয়টি background task এখনও চলছে (tests/debug)।"""
    return len(_PENDING)
