"""
Config Cache Invalidation Subscriber — Phase 3.

# বাংলা মন্তব্য: DB trigger `pg_notify('config_changed', ...)` বা Redis pub/sub থেকে
# ইভেন্ট এলে লোকাল ইন-মেমরি কনফিগ ক্যাশ ইনভ্যালিডেট করার জন্য সাবস্ক্রাইবার।
"""

from __future__ import annotations

from collections.abc import Callable
import logging

logger = logging.getLogger(__name__)

_CALLBACKS: list[Callable[[str], None]] = []


def register_invalidation_callback(fn: Callable[[str], None]) -> None:
    """Register a callback invoked with the changed config key."""
    if fn not in _CALLBACKS:
        _CALLBACKS.append(fn)


def notify_config_changed(key: str) -> int:
    """Dispatch a config_changed notification to all registered callbacks."""
    count = 0
    for cb in list(_CALLBACKS):
        try:
            cb(key)
            count += 1
        except Exception as exc:
            logger.warning(f"[config-cache-subscriber] callback failed for key={key}: {exc}")
    return count
