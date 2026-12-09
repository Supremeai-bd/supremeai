"""Zero-cost architecture: Phase 2 — Upstash Redis REST client.

বাংলা: Phase 2 — Upstash Redis (free tier) REST ক্লায়েন্ট।
Split out of ``zero_cost_patch_phase1_4`` (P2 large-file split); that module
re-exports every public name, so existing imports keep working.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import (
    Any,
)

import aiohttp

from core.monitoring.logging_config import logger
from core.zero_cost_architecture.zero_cost_config import ZeroCostConfig, get_zero_cost_config

# ============================================================================
# PHASE 2: UPSTASH REDIS INTEGRATION (Free Tier Optimized)
# ============================================================================


class UpstashRedisClient:
    """
    Upstash Redis client optimized for free tier usage.

    বাংলা: Upstash Redis Free Tier (10K requests/day) স্মার্টলি ব্যবহার করে।
    Request caching, batching, and rate limiting built-in.

    KEY OPTIMIZATIONS FOR FREE TIER:
    1. Local cache layer (reduces Redis calls by ~80%)
    2. Request batching (pipeline multiple operations)
    3. Smart TTL management (avoid unnecessary refreshes)
    4. Rate limit awareness (track daily usage)
    5. Fallback to local when limit approached
    """

    def __init__(self, config: ZeroCostConfig | None = None):
        self.config = config or get_zero_cost_config()
        self._redis: aiohttp.ClientSession | None = None
        self._local_cache: dict[str, tuple[Any, float]] = {}  # key -> (value, expiry)
        self._request_count: int = 0
        self._last_reset_date: str = datetime.now(UTC).strftime("%Y-%m-%d")
        self._enabled: bool = bool(self.config.UPSTASH_REDIS_URL)
        self._lock: asyncio.Lock = asyncio.Lock()

        if self._enabled:
            logger.info(
                f"UpstashRedisClient initialized (URL: {self.config.UPSTASH_REDIS_URL[:30]}...)"
            )
        else:
            logger.warning("UpstashRedisClient disabled (no URL configured)")

    @property
    def is_connected(self) -> bool:
        """Sync config-level connectivity signal (issue #1830).

        ``/zero-cost/health`` reads ``redis.is_connected``; the class only
        exposed the async ``health_check()`` before, so the endpoint raised
        AttributeError → 500. True when Upstash is configured; live
        reachability is reported by :meth:`health_check`.
        """
        return self._enabled

    async def _get_session(self) -> aiohttp.ClientSession | None:
        """Lazy initialization of HTTP session for Upstash REST API."""
        if not self._enabled:
            return None

        if self._redis is None or self._redis.closed:
            headers = {"Authorization": f"Bearer {self.config.UPSTASH_REDIS_TOKEN}"}
            self._redis = aiohttp.ClientSession(
                base_url=self.config.UPSTASH_REDIS_URL,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=2.0),
            )
        return self._redis

    async def _check_rate_limit(self) -> bool:
        """
        Check if we're within daily rate limit.

        বাংলা: Daily limit ক্রস করলে local cache-ই use করবে।
        """
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        if today != self._last_reset_date:
            self._request_count = 0
            self._last_reset_date = today

        return (
            self._request_count < self.config.RATE_LIMIT_REDIS_CALLS_PER_DAY * 0.9
        )  # 90% safety margin

    def _get_local(self, key: str) -> Any | None:
        """Check local cache first."""
        if key in self._local_cache:
            value, expiry = self._local_cache[key]
            if time.time() < expiry:
                return value
            del self._local_cache[key]
        return None

    def _set_local(self, key: str, value: Any, ttl: int | None = None) -> None:
        """Set value in local cache."""
        ttl = ttl or self.config.REDIS_CACHE_TTL_SECONDS
        self._local_cache[key] = (value, time.time() + ttl)

    async def get(self, key: str) -> str | None:
        """
        Get value from Redis (with local cache).

        Args:
            key: Full Redis key (prefix will be added automatically)

        Returns:
            Value string or None if not found
        """
        # Check local cache first
        local_value = self._get_local(key)
        if local_value is not None:
            return local_value

        # Skip Redis if rate limited
        if not await self._check_rate_limit():
            logger.debug("Redis rate limit approaching, using local cache only")
            return None

        try:
            session = await self._get_session()
            if not session:
                return None

            full_key = f"{self.config.REDIS_COORDINATION_PREFIX}{key}"
            async with session.get(f"/get/{full_key}") as response:
                if response.status == 200:
                    data = await response.json()
                    result = data.get("result")
                    if result:
                        self._set_local(key, result)
                        self._request_count += 1
                        return result
                return None

        except Exception as e:
            logger.warning(f"Redis GET error for {key}: {e}")
            return None

    async def set(self, key: str, value: Any, ttl: int | None = None) -> bool:
        """
        Set value in Redis (with local cache update).

        Args:
            key: Key name
            value: Value to set
            TTL: Time-to-live in seconds

        Returns:
            True if successful
        """
        # Always update local cache
        self._set_local(key, value, ttl)

        # Skip Redis if rate limited
        if not await self._check_rate_limit():
            return True  # Locally cached, report success

        try:
            session = await self._get_session()
            if not session:
                return False

            full_key = f"{self.config.REDIS_COORDINATION_PREFIX}{key}"
            params = {"nex": "true"}  # Only set if not exists (for simple cases)
            if ttl:
                params["ex"] = ttl

            payload = [full_key, str(value)]
            async with session.post("/set", json=payload, params=params) as response:
                self._request_count += 1
                return response.status == 200

        except Exception as e:
            logger.warning(f"Redis SET error for {key}: {e}")
            return False  # Still cached locally

    async def delete(self, key: str) -> bool:
        """Delete a key from Redis and local cache."""
        # Remove from local cache
        self._local_cache.pop(key, None)

        if not await self._check_rate_limit():
            return True

        try:
            session = await self._get_session()
            if not session:
                return False

            full_key = f"{self.config.REDIS_COORDINATION_PREFIX}{key}"
            async with session.post("/del", json=[full_key]) as response:
                self._request_count += 1
                return response.status == 200

        except Exception as e:
            logger.warning(f"Redis DEL error for {key}: {e}")
            return False

    async def get_json(self, key: str) -> dict | None:
        """Get and deserialize JSON value."""
        value = await self.get(key)
        if value:
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return None
        return None

    async def set_json(self, key: str, value: dict, ttl: int | None = None) -> bool:
        """Serialize and store JSON value."""
        return await self.set(key, json.dumps(value), ttl)

    async def increment(self, key: str, amount: int = 1) -> int:
        """Atomically increment a counter."""
        if not await self._check_rate_limit():
            # Return approximate local value
            local = self._get_local(key)
            return (int(local) if local else 0) + amount

        try:
            session = await self._get_session()
            if not session:
                return amount

            full_key = f"{self.config.REDIS_COORDINATION_PREFIX}{key}"
            async with session.post("/incrby", json=[full_key, str(amount)]) as response:
                self._request_count += 1
                if response.status == 200:
                    data = await response.json()
                    result = data.get("result", amount)
                    self._set_local(key, str(result), 60)  # Cache counters for 60s
                    return int(result)
                return amount

        except Exception as e:
            logger.warning(f"Redis INCRBY error for {key}: {e}")
            return amount

    async def health_check(self) -> dict[str, Any]:
        """
        Perform health check on Redis connection.

        Returns:
            Health status dictionary
        """
        status = {
            "connected": False,
            "latency_ms": None,
            "requests_today": self._request_count,
            "daily_limit": self.config.RATE_LIMIT_REDIS_CALLS_PER_DAY,
            "usage_percent": round(
                self._request_count / self.config.RATE_LIMIT_REDIS_CALLS_PER_DAY * 100, 2
            ),
            "local_cache_size": len(self._local_cache),
        }

        if not self._enabled:
            status["status"] = "disabled"
            return status

        start_time = time.monotonic()
        try:
            session = await self._get_session()
            if session:
                async with session.get("/ping") as response:
                    latency = (time.monotonic() - start_time) * 1000
                    status.update(
                        {
                            "connected": response.status == 200,
                            "latency_ms": round(latency, 2),
                            "status": "healthy" if response.status == 200 else "unhealthy",
                        }
                    )
            else:
                status["status"] = "session_error"
        except Exception as e:
            status["status"] = f"error: {str(e)[:50]}"

        return status

    async def close(self) -> None:
        """Close the HTTP session."""
        if self._redis and not self._redis.closed:
            await self._redis.close()
            logger.info("UpstashRedisClient closed")
