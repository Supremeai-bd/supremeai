"""শেয়ার্ড window/counter primitives (#2226 C7 L1) — কোনো redis/fastapi import নেই।

প্রতিটি primitive আগের copy থেকে আক্ষরিকভাবে একই যুক্তি নিয়ে এসেছে (behavior parity
tests দিয়ে নিশ্চিত); শুধু একটি জায়গায় রাখা হয়েছে যাতে নতুন limiter আবার লিখতে না পারে।
"""

from __future__ import annotations

import time
from typing import Callable

# ক্যানোনিক্যাল sliding-window Lua (Redis ZSET) — AsyncRateLimiter ও
# GlobalRateLimiterMiddleware (একই কোর ব্যবহার করে) এর একমাত্র উৎস।
# (security/rate_limiter.SlidingWindowRateLimiter একটি deprecation-shim,
#  তার নিজস্ব পুরনো script রাখা — সেটি মৃত্যু-পথে।)
SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

local clear_before = now - window
redis.call('ZREMRANGEBYSCORE', key, 0, clear_before)
local current_requests = redis.call('ZCARD', key)

if current_requests < limit then
    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, math.ceil(window))
    return {1, current_requests + 1}
else
    return {0, current_requests}
end
"""


class SlidingWindowHits:
    """In-memory sliding-window hit list (per-key timestamps, bounded sweep).

    উৎস: `core.middleware.rate_limiter.InMemoryFallbackLimiter`-এর
    cleanup/sweep/is_allowed যুক্তি (Audit B-11 sweep সহ) — redis-down fallback-এর
    জন্য। সমান্তরাল-সুরক্ষা নেই (per-process, যেমন আগেও ছিল)।
    """

    _MAX_KEYS = 1000

    def __init__(self, window: float = 60.0, store: dict[str, list[float]] | None = None) -> None:
        self.window = window
        # store দিলে সেই dict-টিই ব্যবহার হবে (wrapper-কে নিজের `_hits` অ্যাট্রিবিউট
        # লাইভ রাখতে দেয় — যেমন InMemoryFallbackLimiter._hits.clear() কলগুলো)।
        self._hits: dict[str, list[float]] = store if store is not None else {}

    def _sweep_expired(self, now: float) -> None:
        if len(self._hits) <= self._MAX_KEYS:
            return
        expired = [k for k, ts in self._hits.items() if not ts or now - ts[-1] >= self.window]
        for k in expired:
            self._hits.pop(k, None)

    def _cleanup(self, key: str, now: float) -> None:
        # বাংলা মন্তব্য: মেমোরি লিক এড়াতে যদি কোনো কী-তে নতুন কোনো হিট না থাকে, তবে ডিকশনারি থেকে কী-টি ডিলিট করা হচ্ছে।
        if key in self._hits:
            self._hits[key] = [t for t in self._hits[key] if now - t < self.window]
            if not self._hits[key]:
                del self._hits[key]

    def is_allowed(self, key: str, limit: int = 6) -> bool:
        now = time.time()
        self._cleanup(key, now)
        self._sweep_expired(now)
        hits = self._hits.setdefault(key, [])
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


class DailyCounter:
    """Per-process daily fallback counter (lock-protected, pruning-cap).

    উৎস: `core.limits.rate_limit_quota.DailyQuotaLimiter._fallback_check`
    (Issue #1703 — redis-down-এ quota অসীম না হওয়ার guard)।
    """

    def __init__(self, max_keys: int = 50_000) -> None:
        import threading

        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._max_keys = max_keys

    def hit(self, user_id: str, limit: int) -> bool:
        """একটি hit রেকর্ড করে; limit-এর মধ্যে থাকলে True (allowed)।"""
        key = f"{user_id}:{time.strftime('%Y-%m-%d')}"
        with self._lock:
            if len(self._counts) > self._max_keys:
                today = time.strftime("%Y-%m-%d")
                self._counts = {
                    k: v for k, v in self._counts.items() if k.endswith(f":{today}")
                }
            current = self._counts.get(key, 0) + 1
            self._counts[key] = current
        return current <= limit


def make_bounded_cache(maxsize: int, ttl: float) -> dict:
    """TTL-bounded dict fallback cache (cachetools থাকলে TTLCache, না থাকলে
    নিজস্ব OrderedDict-based বাউন্ডেড dict)।

    উৎস: `core.rate_limit.RateLimitMiddleware` মডিউলের fallback_cache নির্মাণ
    (RUNTIME-002: অসীম dict → OOM প্রতিরোধ) — এখন তিনটি জায়গায় যা দরকার সেটাই।
    """
    try:
        import cachetools

        return cachetools.TTLCache(maxsize=maxsize, ttl=ttl)
    except ImportError:
        from collections import OrderedDict

        class _BoundedDict(OrderedDict):
            """Bounded dict that evicts oldest entries when max size is reached."""

            def __setitem__(self, key, value):
                super().__setitem__(key, value)
                if len(self) > maxsize:
                    self.popitem(last=False)

        return _BoundedDict()
