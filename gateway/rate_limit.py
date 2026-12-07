"""SupremeAI Gateway — keyed sliding-window rate limiter (issue #336 AC2).

Per-key (X-SupremeAI-Key identity, IP fallback) sliding window with the
standardized header contract::

    X-RateLimit-Limit: <max_requests>
    X-RateLimit-Remaining: <n>
    X-RateLimit-Reset: <unix epoch seconds when the window frees>

On rejection the response carries ``Retry-After`` (MCP_CONNECT §4 etiquette:
"Wait Retry-After seconds; retry with backoff. Never hot-loop.").

Thread-safe via a single asyncio lock; per-key memory is bounded (oldest
windows evicted beyond ``max_keys`` — a key cannot OOM the gateway).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from .config import utc_ts


@dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    remaining: int
    reset_epoch: int
    retry_after_s: int | None = None


class SlidingWindowLimiter:
    """asyncio-safe sliding window; deterministic under a injected clock."""

    def __init__(
        self,
        window_s: int,
        max_requests: int,
        *,
        max_keys: int = 10_000,
        clock: callable = utc_ts,
    ):
        if window_s <= 0 or max_requests <= 0:
            raise ValueError("window_s and max_requests must be positive (fail-closed)")
        self.window_s = window_s
        self.max_requests = max_requests
        self.max_keys = max_keys
        self._clock = clock
        self._hits: dict[str, deque[int]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> RateDecision:
        async with self._lock:
            now = self._clock()
            cutoff = now - self.window_s
            if key not in self._hits and len(self._hits) >= self.max_keys:
                # Bound memory: evict the oldest key (deterministic FIFO).
                oldest = next(iter(self._hits))
                del self._hits[oldest]
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.max_requests:
                retry_after = max(1, (hits[0] + self.window_s) - now)
                return RateDecision(
                    allowed=False,
                    remaining=0,
                    reset_epoch=hits[0] + self.window_s,
                    retry_after_s=retry_after,
                )
            hits.append(now)
            reset_epoch = (hits[0] + self.window_s) if hits else now + self.window_s
            return RateDecision(
                allowed=True,
                remaining=self.max_requests - len(hits),
                reset_epoch=reset_epoch,
            )


# Atomic sliding-window admission. KEYS[1]=zset; ARGV = now, window_s, limit, member.
# Returns {allowed(0|1), count_after_decision, oldest_score_in_window}.
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
local allowed = 0
if count < limit then
  redis.call('ZADD', key, now, ARGV[4])
  redis.call('EXPIRE', key, window + 1)
  count = count + 1
  allowed = 1
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local edge = now
if oldest[2] then edge = tonumber(oldest[2]) end
return {allowed, count, edge}
"""


def _eval_unsupported(exc: BaseException) -> bool:
    """True when the server refuses scripting (ACL/managed Redis), not a transport fault."""
    text = str(exc).lower()
    return any(
        marker in text
        for marker in (
            "unknown command",
            "noperm",
            "no permissions",
            "scripting is disabled",
        )
    )


class RedisSlidingWindowLimiter:
    """Redis-backed sliding window for multi-instance deployments.

    Uses a sorted set per key (score = epoch second). Falls back to the
    in-memory limiter when REDIS_URL is unset or redis is unavailable.
    """

    def __init__(
        self,
        window_s: int,
        max_requests: int,
        *,
        redis_url: str | None = None,
        client: Any = None,
        prefix: str = "supremeai:rl:",
        clock: callable = utc_ts,
    ):
        if window_s <= 0 or max_requests <= 0:
            raise ValueError("window_s and max_requests must be positive (fail-closed)")
        self.window_s = window_s
        self.max_requests = max_requests
        self.prefix = prefix
        self._clock = clock
        self._use_eval = True  # flips to the MULTI/EXEC path once if EVAL is refused
        if client is not None:
            self._client = client
        else:
            import redis.asyncio as _redis

            url = (
                redis_url
                or os.environ.get("REDIS_URL")
                or os.environ.get("SUPREMEAI_REDIS_URL")
            )
            if not url:
                raise ValueError("redis_url required for RedisSlidingWindowLimiter")
            self._client = _redis.from_url(url, decode_responses=True)

    async def check(self, key: str) -> RateDecision:
        """Atomic prune → count → admit decision for ``key``.

        বাংলা (2026-12-07 audit P0): আগে prune+count এক pipeline-এ, আর ZADD আলাদা
        round-trip-এ হত — একসাথে অনেক request এলে সবাই একই পুরোনো count দেখে limit
        ছাড়িয়ে যেত (check-then-act race)। এখন পুরো সিদ্ধান্ত একটা Lua script-এ (Redis-এ
        একটাই atomic অপারেশন)। EVAL নিষিদ্ধ এমন Redis-এ MULTI/EXEC fallback: আগে নিজেকে
        যোগ, তারপর গোনা, limit ছাড়ালে নিজেকে সরানো — কখনো বেশি admit করে না।
        """
        now = self._clock()
        rkey = f"{self.prefix}{key}"
        member = f"{now}:{uuid.uuid4().hex}"
        if self._use_eval:
            try:
                raw = await self._client.eval(
                    _SLIDING_WINDOW_LUA,
                    1,
                    rkey,
                    now,
                    self.window_s,
                    self.max_requests,
                    member,
                )
                allowed, count, edge = (int(v) for v in raw)
                return self._decision(bool(allowed), count, edge, now)
            except Exception as exc:
                # classify: scripting refused → fallback; transport/OOM faults re-raise
                if not _eval_unsupported(exc):
                    raise
                # বাংলা: scripting বন্ধ (NOPERM/unknown command) — একবারই নামি, প্রতিবার নয়।
                self._use_eval = False
        return await self._check_transactional(rkey, member, now)

    async def _check_transactional(
        self, rkey: str, member: str, now: int
    ) -> RateDecision:
        pipe = self._client.pipeline(transaction=True)
        pipe.zremrangebyscore(rkey, 0, now - self.window_s)
        pipe.zadd(rkey, {member: now})
        pipe.zcard(rkey)
        pipe.expire(rkey, self.window_s + 1)
        results = await pipe.execute()
        # includes this request — MULTI serialises concurrent callers
        count = int(results[2])
        if count > self.max_requests:
            await self._client.zrem(rkey, member)
            oldest = await self._client.zrange(rkey, 0, 0, withscores=True)
            edge = int(oldest[0][1]) if oldest else now
            return self._decision(False, count - 1, edge, now)
        first = await self._client.zrange(rkey, 0, 0, withscores=True)
        edge = int(first[0][1]) if first else now
        return self._decision(True, count, edge, now)

    def _decision(self, allowed: bool, count: int, edge: int, now: int) -> RateDecision:
        reset = edge + self.window_s
        if not allowed:
            return RateDecision(
                allowed=False,
                remaining=0,
                reset_epoch=reset,
                retry_after_s=max(1, reset - now),
            )
        return RateDecision(
            allowed=True,
            remaining=max(0, self.max_requests - count),
            reset_epoch=reset,
        )
