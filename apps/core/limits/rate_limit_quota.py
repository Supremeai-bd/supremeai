"""Daily Quota Limiter — Sliding window daily usage limiter.

Tracks and enforces daily usage quotas per user to prevent abuse
and control LLM costs over a 24-hour period.
"""

from __future__ import annotations

import os
import threading
import time

import redis.asyncio as aioredis
from core.monitoring.logging_config import logger


def _daily_limits_from_env() -> dict[str, int]:
    """বাংলা (Dynamic Audit #8, WARM step): টিয়ার ডেইলি কোটা env-দিয়ে বদলানো যায়
    (SUPREMEAI_TIER_DAILY_LIMIT_<TIER>) — ডিপ্লয় ছাড়া, bounded (1..10M);
    অবৈধ মান হলে ডিফল্ট + warning (fail-closed, কখনো silent অসীম নয়)।"""
    defaults = {"anonymous": 50, "authenticated": 500, "premium": 5000, "admin": 999999}
    limits = dict(defaults)
    for tier in defaults:
        raw = os.environ.get(f"SUPREMEAI_TIER_DAILY_LIMIT_{tier.upper()}", "").strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except ValueError:
            logger.warning("tier daily limit env for %s invalid (%r) — using default %s", tier, raw, defaults[tier])
            continue
        if 1 <= value <= 10_000_000:
            limits[tier] = value
        else:
            logger.warning("tier daily limit env for %s out of bounds (%s) — using default %s", tier, value, defaults[tier])
    return limits


class DailyQuotaLimiter:
    """
    Tracks and enforces daily usage quotas per user to prevent abuse
    and control LLM costs over a 24-hour period.
    """

    def __init__(self, redis_url: str | None = None):
        from core.config import settings

        self.redis_url = redis_url or getattr(settings, "redis_url", None)
        self._redis = None
        self.DAILY_LIMITS = _daily_limits_from_env()
        # Issue #1703: Redis-down degraded-mode guard — per-process daily
        # counters যাতে quota কখনো অসীম না হয় (আগে নীরব fail-open)।
        # বাংলা মন্তব্য (#2226 C7 L1): counter-যুক্তি এখন core.rate_limiting.DailyCounter-এ।
        from core.rate_limiting import DailyCounter

        self._fallback_core = DailyCounter()

    def _fallback_check(self, user_id: str, limit: int) -> bool:
        """In-memory fallback quota check (issue #1703).

        Redis অনুপলব্ধ হলে per-process daily কাউন্টারে একই লিমিট প্রয়োগ
        হয় — multi-instance ডিপ্লয়ে এটি per-instance সীমা (দুর্বল কিন্তু
        অসীম নয়); single-instance ডিপ্লয়ে সম্পূর্ণ সঠিক।
        (#2226 C7 L1: যুক্তি core.rate_limiting.DailyCounter-এ।)
        """
        return self._fallback_core.hit(user_id, limit)

    async def get_redis(self):
        if not self._redis:
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
        return self._redis

    async def check_daily_quota(self, user_id: str, tier: str) -> bool:
        """
        Check if the user has exceeded their daily quota.
        Increments the counter and returns True if allowed, False if exceeded.
        """
        limit = self.DAILY_LIMITS.get(tier, self.DAILY_LIMITS["anonymous"])

        try:
            redis = await self.get_redis()

            # Use current date as part of the key
            today = time.strftime("%Y-%m-%d")
            key = f"daily_quota:{user_id}:{today}"

            current = await redis.incr(key)
            if current == 1:
                # First request of the day, set expiration to 24 hours (86400 seconds)
                await redis.expire(key, 86400)

            if current > limit:
                logger.warning(f"User {user_id} exceeded daily quota of {limit} for tier {tier}")
                return False

            return True
        except Exception as e:
            # Issue #1703: নীরব fail-open বাদ — Redis ডাউন হলে per-process
            # in-memory fallback guard-এ একই দৈনিক লিমিট প্রয়োগ হয়। Unlimited
            # spend আর সম্ভব নয়, আবার সম্পূর্ণ deny-outage-ও নয়।
            logger.critical(
                f"Daily quota check UNAVAILABLE (Redis unreachable) for "
                f"{user_id} — using in-memory fallback quota (issue #1703): "
                f"{type(e).__name__}: {e}"
            )
            return self._fallback_check(user_id, limit)
