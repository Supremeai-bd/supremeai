"""Atomic Redis sliding-window limiter (2026-12-07 audit P0).

বাংলা: আগের ``gateway.rate_limit.RedisSlidingWindowLimiter`` prune+count একটা
round-trip-এ আর ZADD আরেকটায় করত — ৫০টা concurrent request-এ limit=5 হলেও ৫০টাই
admit হত। এই test-গুলো প্রমাণ করে নতুন Lua path ও EVAL-নিষিদ্ধ Redis-এর MULTI/EXEC
fallback দুটোই concurrency-তে কখনো limit ছাড়ায় না।

The core tests use an in-process fake whose ``eval`` executes the script
semantics without yielding (exactly Redis' single-threaded script guarantee) and
whose pipeline yields between awaits, so a non-atomic implementation *would* race
here. When ``fakeredis[lua]`` is installed the real Lua source is executed too.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_GATEWAY_DIR = next(
    (
        p
        for p in Path(__file__).resolve().parents
        if (p / "main.py").is_file() and (p / "routing_policy.json").is_file()
    ),
    Path(__file__).resolve().parent.parent,
)
for p in (str(_GATEWAY_DIR), str(_GATEWAY_DIR.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest

from gateway.rate_limit import (
    _SLIDING_WINDOW_LUA,
    RedisSlidingWindowLimiter,
    _eval_unsupported,
)


class _FakeRedis:
    """Minimal async sorted-set Redis. ``eval`` is atomic; pipelines are MULTI."""

    def __init__(self, *, eval_error: Exception | None = None) -> None:
        self.z: dict[str, dict[str, float]] = {}
        self.ttl: dict[str, int] = {}
        self.eval_calls = 0
        self.eval_error = eval_error

    # ── primitive ops (sync helpers) ──
    def _prune(self, key: str, hi: float) -> None:
        zs = self.z.get(key, {})
        for m in [m for m, s in zs.items() if s <= hi]:
            del zs[m]

    def _oldest(self, key: str) -> list[tuple[str, float]]:
        zs = self.z.get(key, {})
        return sorted(zs.items(), key=lambda kv: kv[1])[:1]

    async def eval(self, script, numkeys, key, now, window, limit, member):
        self.eval_calls += 1
        if self.eval_error is not None:
            raise self.eval_error
        assert script == _SLIDING_WINDOW_LUA and numkeys == 1
        # no await inside: Redis runs a script without interleaving other commands
        self._prune(key, now - window)
        zs = self.z.setdefault(key, {})
        count, allowed = len(zs), 0
        if count < limit:
            zs[member] = now
            self.ttl[key] = window + 1
            count, allowed = count + 1, 1
        oldest = self._oldest(key)
        return [allowed, count, int(oldest[0][1]) if oldest else now]

    def pipeline(self, transaction: bool = True):
        assert transaction, "limiter must use MULTI/EXEC, never a plain pipeline"
        return _FakePipeline(self)

    async def zrem(self, key, member):
        await asyncio.sleep(0)
        self.z.get(key, {}).pop(member, None)

    async def zrange(self, key, start, end, withscores=False):
        await asyncio.sleep(0)
        return self._oldest(key)


class _FakePipeline:
    def __init__(self, r: _FakeRedis) -> None:
        self.r, self.ops = r, []

    def zremrangebyscore(self, key, lo, hi):
        self.ops.append(lambda: self.r._prune(key, hi))

    def zadd(self, key, mapping):
        self.ops.append(
            lambda: self.r.z.setdefault(key, {}).update(mapping) or len(mapping)
        )

    def zcard(self, key):
        self.ops.append(lambda: len(self.r.z.get(key, {})))

    def expire(self, key, seconds):
        self.ops.append(lambda: self.r.ttl.__setitem__(key, seconds) or True)

    async def execute(self):
        await asyncio.sleep(0)  # other coroutines run before the transaction …
        out = [op() for op in self.ops]  # … but MULTI/EXEC itself is indivisible
        await asyncio.sleep(0)
        return out


async def _burst(limiter: RedisSlidingWindowLimiter, n: int = 50, key: str = "k"):
    return await asyncio.gather(*(limiter.check(key) for _ in range(n)))


async def test_lua_path_never_over_admits_under_concurrency():
    r = _FakeRedis()
    lim = RedisSlidingWindowLimiter(60, 5, client=r, clock=lambda: 1000)
    res = await _burst(lim)
    assert sum(d.allowed for d in res) == 5
    assert [d.remaining for d in res if d.allowed] == [4, 3, 2, 1, 0]
    denied = [d for d in res if not d.allowed]
    assert all(
        d.remaining == 0 and d.retry_after_s == 60 and d.reset_epoch == 1060
        for d in denied
    )
    assert len(r.z["supremeai:rl:k"]) == 5, (
        "rejected requests must not consume window slots"
    )
    assert r.ttl["supremeai:rl:k"] == 61
    assert r.eval_calls == 50


async def test_window_slides_and_keys_are_independent():
    now = [1000]
    lim = RedisSlidingWindowLimiter(60, 2, client=_FakeRedis(), clock=lambda: now[0])
    assert [d.allowed for d in await _burst(lim, 3)] == [True, True, False]
    assert (await lim.check("other")).allowed, "per-key isolation"
    now[0] = 1059
    blocked = await lim.check("k")
    assert not blocked.allowed and blocked.retry_after_s == 1
    now[0] = 1060  # entries at score 1000 fall out at now - window
    fresh = await lim.check("k")
    assert fresh.allowed and fresh.remaining == 1


@pytest.mark.parametrize(
    "message",
    [
        "ERR unknown command 'EVAL'",
        "NOPERM this user has no permissions to run the 'eval' command",
        "ERR scripting is disabled",
    ],
)
async def test_transactional_fallback_when_eval_refused(message):
    r = _FakeRedis(eval_error=RuntimeError(message))
    lim = RedisSlidingWindowLimiter(60, 5, client=r, clock=lambda: 1000)
    res = await _burst(lim)
    assert sum(d.allowed for d in res) == 5
    assert len(r.z["supremeai:rl:k"]) == 5, "over-limit members are rolled back"
    assert r.eval_calls == 1, "EVAL refusal is remembered, not retried per request"
    denied = next(d for d in res if not d.allowed)
    assert denied.remaining == 0 and denied.retry_after_s == 60


async def test_transport_errors_are_not_masked_by_fallback():
    r = _FakeRedis(eval_error=ConnectionError("Connection reset by peer"))
    lim = RedisSlidingWindowLimiter(60, 5, client=r, clock=lambda: 1000)
    with pytest.raises(ConnectionError):
        await lim.check("k")
    assert lim._use_eval is True


def test_eval_unsupported_classification():
    assert _eval_unsupported(RuntimeError("ERR unknown command 'evalsha'"))
    assert not _eval_unsupported(TimeoutError("Timeout reading from socket"))
    # OOM must surface (fallback would hit the same wall and hide the incident)
    assert not _eval_unsupported(
        RuntimeError("OOM command not allowed when used memory > 'maxmemory'")
    )


async def test_real_lua_script_with_fakeredis():
    fakeredis = pytest.importorskip("fakeredis")
    pytest.importorskip("lupa")
    client = fakeredis.FakeAsyncRedis()
    now = [1000]
    lim = RedisSlidingWindowLimiter(
        60, 5, client=client, clock=lambda: now[0], prefix="t:"
    )
    res = await _burst(lim)
    assert sum(d.allowed for d in res) == 5
    assert lim._use_eval is True, "the real Lua must run, not the fallback"
    assert await client.zcard("t:k") == 5
    assert 0 < await client.ttl("t:k") <= 61
    now[0] = 1061
    assert (await lim.check("k")).allowed
