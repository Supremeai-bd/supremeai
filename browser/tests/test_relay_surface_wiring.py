"""surface_controls wiring guards (browser/server.py) — #teach batch.

WHY THIS EXISTS
---------------
``browser/surface_controls.py`` চারটি runtime control (S1 concurrency, S2
affinity, S6 semantic cache, S8 quality scoring) ডেকে এসেছে যেগুলো আগে
শুধু import হতো, request-path-এ চলত না। owner লক্ষ্য: ফ্রি খরচে বেশি
লিমিট, দ্রুত রেসপন্স। এই টেস্টগুলো সেই wiring পিন করে:

  - ক্যাশ হিটে কোনো ইঞ্জিন ছোঁয়া হয় না (০ আপস্ট্রিম কল, তাৎক্ষণিক)।
  - শুধু ভালো উত্তর ক্যাশ হয়; refusal ক্যাশ হয় না, পরবর্তী ইঞ্জিনে যায়।
  - সব ইঞ্জিন refusal দিলে সৎ শেষ উত্তর পরিবেশিত হয়, কিন্তু uncached।
  - affinity পরিচিত session-এর ইঞ্জিন আগে দেয়।
  - concurrency limiter ইঞ্জিন কল ঘিরে ধরে (in-flight শেষে 0)।
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

# browser/ is a flat-layout service: server.py imports as a top-level module.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server as relay_server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


GOOD = "Bell patented the telephone in 1876."
REFUSAL = "As an AI language model, I cannot fulfill this request."


class FakeEngine:
    """Scripted engine: replies are strings (list-chunks ok) or Exceptions."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[str] = []

    async def ask(self, prompt, model=None):
        self.calls.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def ask_stream(self, prompt, model=None):
        self.calls.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        chunks = reply if isinstance(reply, list) else [reply]
        for chunk in chunks:
            yield chunk


@pytest.fixture()
def fresh(monkeypatch):
    """প্রতি টেস্টে নিয়ন্ত্রণ-সারফেস ও ইঞ্জিন-অবস্থা পরিষ্কার।"""
    for var in ("STEALTH_WEBHOOK_SECRET", "RENDER_SERVICE_NAME", "RENDER", "RENDER_ENV", "ENV"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(relay_server, "_answer_cache", relay_server.TenantSemanticCache(sliding_refresh=True))
    monkeypatch.setattr(relay_server, "_session_affinity", relay_server.TenantSessionAffinity())
    monkeypatch.setattr(relay_server, "_concurrency_limiter", relay_server.EngineConcurrencyLimiter())
    monkeypatch.setattr(relay_server, "_engine_latency", {"duck": 500.0, "gemini": 1500.0})
    monkeypatch.setattr(relay_server, "_engine_disabled", {})
    monkeypatch.setattr(relay_server, "_session_state", {})
    monkeypatch.setattr(relay_server, "_engine_health", relay_server.EngineHealthTracker())


def _body(content="who invented the telephone?", **extra):
    body = {
        "model": "duck-claude",
        "messages": [{"role": "user", "content": content}],
        "stream": False,
    }
    body.update(extra)
    return body


def _post(body):
    client = TestClient(relay_server.app)
    return client.post("/v1/chat/completions", json=body)


# --------------------------------------------------------------------------- #
# S6: semantic cache — ফ্রি + দ্রুত পুনরাবৃত্তি
# --------------------------------------------------------------------------- #
def test_cache_hit_never_touches_engines(fresh, monkeypatch):
    duck = FakeEngine([RuntimeError("must not be called")])
    gem = FakeEngine([RuntimeError("must not be called")])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", gem)
    relay_server._answer_cache.set("default", "duck-claude", "who invented the telephone?", GOOD)
    resp = _post(_body())
    assert resp.status_code == 200
    data = resp.json()
    assert data["choices"][0]["message"]["content"] == GOOD
    assert data["supremeai"]["tier"] == "Cache"
    assert duck.calls == [] and gem.calls == []


def test_good_reply_is_served_then_cached(fresh, monkeypatch):
    duck = FakeEngine([GOOD, RuntimeError("must not be called twice")])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    first = _post(_body())
    assert first.status_code == 200
    assert first.json()["choices"][0]["message"]["content"] == GOOD
    assert len(duck.calls) == 1
    second = _post(_body())
    assert second.status_code == 200
    assert second.json()["choices"][0]["message"]["content"] == GOOD
    # দ্বিতীয়বার ক্যাশ থেকে — duck আর ডাকা হয়নি।
    assert len(duck.calls) == 1


# --------------------------------------------------------------------------- #
# S8: refusal rotation — লিমিট-সুরক্ষা, সৎ শেষ আশ্রয়
# --------------------------------------------------------------------------- #
def test_refusal_rotates_to_next_engine_and_never_cached(fresh, monkeypatch):
    duck = FakeEngine([REFUSAL])
    gem = FakeEngine([GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", gem)
    resp = _post(_body())
    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == GOOD
    assert len(duck.calls) == 1 and len(gem.calls) == 1
    # refusal ক্যাশে যায়নি — ভালো উত্তরটাই ক্যাশে (পরের বার সেটাই দ্রুত আসবে)。
    cached = relay_server._answer_cache.get("default", "duck-claude", "who invented the telephone?")
    assert cached == GOOD


def test_all_refusals_serve_honest_reply_but_uncached(fresh, monkeypatch):
    duck = FakeEngine([REFUSAL])
    gem = FakeEngine(["Access denied"])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", gem)
    resp = _post(_body())
    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == "Access denied"
    # সৎ শেষ আশ্রয় — কিন্তু uncached, তাই পরের বার আবার ইঞ্জিন যায়।
    duck.replies.append(GOOD)
    gem.replies.append(GOOD)
    second = _post(_body())
    assert second.status_code == 200
    assert len(duck.calls) == 2


# --------------------------------------------------------------------------- #
# S2: affinity — পরিচিত session-এর ইঞ্জিন আগে (warm session/cookies)
# --------------------------------------------------------------------------- #
def test_affinity_prefers_previous_engine(fresh, monkeypatch):
    duck = FakeEngine([RuntimeError("must not be called first")])
    gem = FakeEngine([GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", gem)
    relay_server._session_affinity.set("default", "user-42", "gemini")
    resp = _post(_body(user="user-42"))
    assert resp.status_code == 200
    assert duck.calls == [] and len(gem.calls) == 1
    # ভালো উত্তর affinity-কে টিকিয়ে রাখে।
    assert relay_server._session_affinity.get("default", "user-42") == "gemini"


def test_served_engine_updates_affinity(fresh, monkeypatch):
    monkeypatch.setattr(relay_server, "duck_engine", FakeEngine([GOOD]))
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    resp = _post(_body(user="user-7"))
    assert resp.status_code == 200
    assert relay_server._session_affinity.get("default", "user-7") == "duck"


# --------------------------------------------------------------------------- #
# S1: concurrency limiter — ইঞ্জিন কল ঘিরে, শেষে সব in-flight শূন্য
# --------------------------------------------------------------------------- #
def test_concurrency_limiter_wraps_engine_calls(fresh, monkeypatch):
    duck = FakeEngine([GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    assert relay_server._concurrency_limiter.limit_for("duck") >= 1
    assert relay_server._concurrency_limiter.limit_for("gemini") >= 1
    resp = _post(_body())
    assert resp.status_code == 200
    assert relay_server._concurrency_limiter.in_flight("duck") == 0
    assert relay_server._concurrency_limiter.in_flight("gemini") == 0


# --------------------------------------------------------------------------- #
# SSE পথ — ক্যাশ হিট + সম্পূর্ণ উত্তর ক্যাশ
# --------------------------------------------------------------------------- #
def _collect_sse(prompt, model, user=""):
    async def _go():
        return [frame async for frame in relay_server.sse_completion(prompt, model, user)]

    return asyncio.run(_go())


def test_sse_cache_hit_returns_cached_frames(fresh, monkeypatch):
    monkeypatch.setattr(relay_server, "duck_engine", FakeEngine([RuntimeError("no")]))
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([RuntimeError("no")]))
    relay_server._answer_cache.set("default", "duck-claude", "hi there", GOOD)
    frames = _collect_sse("hi there", "duck-claude")
    joined = "".join(frames)
    assert GOOD in joined
    assert '"delivery": "cached"' in joined or '"delivery":"cached"' in joined
    assert frames[-1] == "data: [DONE]\n\n"


def test_sse_good_answer_is_cached_for_next_call(fresh, monkeypatch):
    duck = FakeEngine([["Hel", "lo ", "there."]])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    frames = _collect_sse("say hello", "duck-claude")
    assert frames[-1] == "data: [DONE]\n\n"
    # স্ট্রিম chunk আলাদা ফ্রেমে আসে — ক্যাশে সম্পূর্ণ উত্তর জমা হয়।
    cached = relay_server._answer_cache.get("default", "duck-claude", "say hello")
    assert cached == "Hello there."
    # পরের বার ক্যাশ থেকে — ইঞ্জিন আর ডাকা হয়নি; এক ফ্রেমেই সম্পূর্ণ।
    again = _collect_sse("say hello", "duck-claude")
    assert "Hello there." in "".join(again)
    assert len(duck.calls) == 1


# --------------------------------------------------------------------------- #
# S6+: SingleFlight — সমসাময়িক একই প্রশ্নে একটিই আপস্ট্রিম (ফ্রি-টিয়ার কোটা বাঁচে)
# --------------------------------------------------------------------------- #
class SlowEngine(FakeEngine):
    """ছোট বিলম্ব — সমসাময়িক কলগুলো সত্যিই ওভারল্যাপ করে।"""

    async def ask(self, prompt, model=None):
        await asyncio.sleep(0.05)
        return await super().ask(prompt, model)

    async def ask_stream(self, prompt, model=None):
        await asyncio.sleep(0.05)
        async for chunk in super().ask_stream(prompt, model):
            yield chunk


def _post_concurrent(bodies):
    """একই event-loop-এ সমসাময়িক POST (ASGI transport — সত্যিকারের concurrency)।"""
    async def _go():
        import httpx
        transport = httpx.ASGITransport(app=relay_server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            return await asyncio.gather(
                *(client.post("/v1/chat/completions", json=b) for b in bodies)
            )
    return asyncio.run(_go())


def test_single_flight_resolve_is_idempotent(fresh):
    async def _go():
        fut = relay_server._single_flight.begin("k")
        relay_server._single_flight.resolve("k", fut, GOOD, True)
        relay_server._single_flight.resolve("k", fut, None, False)  # finally-পুনরাবৃত্তি
        assert await fut == (GOOD, True)
        assert relay_server._single_flight.join("k") is None
    asyncio.run(_go())


def test_concurrent_identical_prompts_share_one_upstream_call(fresh, monkeypatch):
    duck = SlowEngine([GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    r1, r2 = _post_concurrent([_body(), _body()])
    assert r1.status_code == 200 and r2.status_code == 200
    contents = {r1.json()["choices"][0]["message"]["content"], r2.json()["choices"][0]["message"]["content"]}
    assert contents == {GOOD}
    assert len(duck.calls) == 1  # একটিই আপস্ট্রিম — বাকি জয়েনার ভাগ নিয়েছে


def test_joiner_runs_own_loop_when_leader_fails(fresh, monkeypatch):
    duck = SlowEngine([RuntimeError("upstream down"), GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))
    r_lead, r_join = _post_concurrent([_body(), _body()])
    # লিডার ব্যর্থ হলে জয়েনার নিজের ইঞ্জিন-লুপে যায় (কিছুই শেয়ার হয় না)।
    assert r_lead.status_code == 502
    assert r_join.status_code == 200
    assert r_join.json()["choices"][0]["message"]["content"] == GOOD
    assert len(duck.calls) == 2


def test_concurrent_sse_joiner_serves_joined_frames(fresh, monkeypatch):
    duck = SlowEngine([["Hel", "lo there."]])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))

    async def _consume(prompt):
        return [frame async for frame in relay_server.sse_completion(prompt, "duck-claude", "")]

    async def _go():
        return await asyncio.gather(_consume("same question"), _consume("same question"))

    leader_frames, follower_frames = asyncio.run(_go())
    assert len(duck.calls) == 1  # একটিই আপস্ট্রিম — উভয়ে সেই স্ট্রিম দেখেছে
    # লিডারের স্ট্রিম ফ্রেমজুড়ে ভাঙা — সঞ্চিত পূর্ণ উত্তরই প্রমাণ।
    assert relay_server._answer_cache.get("default", "duck-claude", "same question") == "Hello there."
    # SSE fan-out: জয়েনার লাইভ ডেল্টা ফ্রেম পায় (এক ফ্রেমে পুরো উত্তর নয়)।
    joined = "".join(follower_frames)
    assert "Hel" in joined and "lo there." in joined
    assert '"content": "Hel"' in joined or '"content":"Hel"' in joined
    assert '"delivery": "joined"' in joined or '"delivery":"joined"' in joined
    assert follower_frames[-1] == "data: [DONE]\n\n"


# --------------------------------------------------------------------------- #
# S8: বাংলা refusal-marker — ঘুরে যায় পরের ইঞ্জিনে, ক্যাশে যায় না
# --------------------------------------------------------------------------- #
def test_bangla_refusal_rotates_and_is_never_cached(fresh, monkeypatch):
    duck = FakeEngine(["আমি এই অনুরোধ পূরণ করতে পারব না।"])
    gem = FakeEngine([GOOD])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", gem)
    resp = _post(_body("একটি কঠিন অনুরোধ"))
    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["content"] == GOOD
    assert len(duck.calls) == 1 and len(gem.calls) == 1
    # refusal ক্যাশে যায়নি — জমেছে শুধু চূড়ান্ত ভালো উত্তর।
    assert relay_server._answer_cache.get("default", "duck-claude", "একটি কঠিন অনুরোধ") == GOOD


# --------------------------------------------------------------------------- #
# সুস্থ-ইঞ্জিন অর্ডারিং — হার্ড-ফেইল শেষে, ব্যর্থতা-স্ট্রিক পরে, তারপর দ্রুত
# --------------------------------------------------------------------------- #
def test_unhealthy_engine_sorts_last_but_stays_available(fresh, monkeypatch):
    relay_server.note_session("duck", "CHALLENGED", "HTTP 429")
    relay_server.note_session("duck", "CHALLENGED", "HTTP 429")
    order = relay_server.available_engines()
    assert order[-1] == "duck"  # হার্ড-ফেইল শেষে — কিন্তু বাদ পড়েনি
    # পরের সফল কল সব ফিরিয়ে আনে (স্ব-নিরাময়)।
    relay_server.note_session("duck", "OK")
    assert relay_server.available_engines()[0] == "duck"


def test_failure_streak_demotes_behind_healthy_engine(fresh, monkeypatch):
    relay_server.note_session("duck", "UNKNOWN", "boom")
    order = relay_server.available_engines()
    assert order.index("duck") > order.index("gemini")  # একান্ত ব্যর্থতায় পরে


# --------------------------------------------------------------------------- #
# SingleFlight fan-out: রিপ্লে + মাঝপথ-ব্যর্থতায় সৎ ত্রুটি-ফ্রেম
# --------------------------------------------------------------------------- #
def test_single_flight_publish_replays_to_late_subscriber(fresh):
    async def _go():
        sf = relay_server._single_flight
        fut = sf.begin("k")
        sf.publish("k", "Hel", "duck-x", {"engine": "dk"})
        sf.publish("k", "lo", "duck-x", None)
        replay, queue = sf.subscribe("k")
        assert replay == [("delta", "Hel", "duck-x", {"engine": "dk"}), ("delta", "lo", "duck-x", None)]
        sf.publish("k", "!", "duck-x", None)  # লাইভ কিউতে যায়
        assert queue.get_nowait() == ("delta", "!", "duck-x", None)
        sf.resolve("k", fut, "Hel" + "lo" + "!", True)
        assert queue.get_nowait() == ("end", True)
    asyncio.run(_go())


class ChunkyFailEngine(FakeEngine):
    """একটি চাঙ্ক দিয়ে তারপর মাঝপথে ভেঙে পড়ে।"""

    async def ask_stream(self, prompt, model=None):
        self.calls.append(prompt)
        yield "first chunk "
        raise RuntimeError("mid-stream crash")


def test_sse_joiner_committed_before_leader_crash_gets_error_frame(fresh, monkeypatch):
    duck = ChunkyFailEngine([])
    monkeypatch.setattr(relay_server, "duck_engine", duck)
    monkeypatch.setattr(relay_server, "relay_engine", FakeEngine([]))

    async def _consume(prompt):
        return [frame async for frame in relay_server.sse_completion(prompt, "duck-claude", "")]

    async def _go():
        return await asyncio.gather(_consume("crash question"), _consume("crash question"))

    leader_frames, follower_frames = asyncio.run(_go())
    joined = "".join(follower_frames)
    # জয়েনার একটি ডেল্টা পেয়ে কমিট করেছিল — তাই ইঞ্জিন না বদলে সৎ ত্রুটি-ফ্রেম।
    assert "first chunk" in joined
    assert "relay engine failed mid-stream" in joined
    assert follower_frames[-1] == "data: [DONE]\n\n"


# --------------------------------------------------------------------------- #
# সাফল্য-হার EWMA — ব্যর্থতায় ধীরক্ষয়, সফল কলে পূর্ণ পুনরুদ্ধার
# --------------------------------------------------------------------------- #
def test_engine_health_decays_on_failure_and_recovers_on_success(fresh):
    h = relay_server.EngineHealthTracker(decay=0.3)
    h.record("duck", False)
    h.record("duck", False)
    assert abs(h.pass_rate("duck") - 0.09) < 1e-9
    h.record("duck", True)
    assert h.pass_rate("duck") == 1.0  # সফল কলই স্বাস্থ্যের প্রমাণ
    assert h.pass_rate("gemini") == 1.0  # অরেকর্ড করা = অজানা, ঠান্ডা নয়


def test_ordering_blend_swaps_smoothly_with_failure_severity(fresh, monkeypatch):
    relay_server.note_session("duck", "UNKNOWN", "boom")
    relay_server.note_session("gemini", "UNKNOWN", "boom")
    assert relay_server.available_engines()[0] == "duck"  # সমান হার — দ্রুত আগে
    relay_server.note_session("duck", "UNKNOWN", "boom")  # duck-এর দ্বিতীয় ব্যর্থতা
    assert relay_server.available_engines()[0] == "gemini"  # মসৃণ অদলবদল


# --------------------------------------------------------------------------- #
# ক্যাশ TTL স্তরীকরণ — ফ্রেশ প্রশ্নে ছোট TTL, মডেল-ওভাররাইড
# --------------------------------------------------------------------------- #
def test_cache_ttl_for_marks_fresh_prompts_short(fresh):
    cache_ttl_for = relay_server.cache_ttl_for
    assert cache_ttl_for("who invented the telephone?") == 300.0
    assert cache_ttl_for("আজকের আবহাওয়া কেমন?") == 60.0
    assert cache_ttl_for("latest news about Dhaka") == 60.0
    # নিরাপদ দিক: মিথ্যা মিল শুধু TTL ছোট করে, বড় করে না।
    assert cache_ttl_for("a long stable explanation") == 300.0


def test_cache_fresh_prompt_entry_expires_earlier(fresh, monkeypatch):
    cache = relay_server.TenantSemanticCache(sliding_refresh=True)
    prompt = "today news summary"
    cache.set("default", "duck-claude", prompt, "fresh answer", now=10.0,
              ttl_s=relay_server.cache_ttl_for(prompt))
    cache.set("default", "duck-claude", "stable question", "stable answer", now=10.0,
              ttl_s=relay_server.cache_ttl_for("stable question"))
    assert cache.get("default", "duck-claude", prompt, now=75.0) is None  # 60s শেষ
    assert cache.get("default", "duck-claude", "stable question", now=75.0) == "stable answer"


def test_cache_model_ttl_overrides(fresh):
    cache = relay_server.TenantSemanticCache(ttl_overrides={"long-model": 600.0})
    cache.set("t", "long-model", "q", "resp", now=0.0)
    cache.set("t", "duck-claude", "q", "resp2", now=0.0)
    assert cache.get("t", "long-model", "q", now=301.0) == "resp"  # 600s টিকে
    assert cache.get("t", "duck-claude", "q", now=301.0) is None  # ডিফল্ট 300s
