"""Web-surface runtime controls: concurrency (S1), affinity (S2), tenant isolation (S4),
response cache (S6), and quality scoring (S8).

Defaults are loaded from ``config/web_surfaces.yaml`` (H1 SSOT) when PyYAML is
available, with safe built-in fallbacks so the relay remains stdlib-importable.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator
import logging

logger = logging.getLogger(__name__)

_DEFAULT_CONCURRENCY: dict[str, int] = {"duck": 4, "gemini": 2}
_REFUSAL_MARKERS: tuple[str, ...] = (
    "i cannot fulfill this request",
    "as an ai language model",
    "access denied",
    "cloudflare",
    "captcha",
    "rate limit exceeded",
    # বাংলা (#teach): নির্দিষ্ট দীর্ঘ বাক্যাংশ রাখা হয়েছে — ছোট শব্দ
    # (যেমন শুধু "পারব না") সাধারণ উত্তরেও আসতে পারে, তাই সেগুলো নয়।
    "i cannot assist",
    "i can't assist",
    "i cannot help with",
    "unable to fulfill",
    "আমি এই অনুরোধ পূরণ করতে পারব না",
    "আমি সাহায্য করতে পারব না",
    "আমি তথ্য প্রদান করতে পারব না",
)


def load_surface_concurrency(config_path: Path | None = None) -> dict[str, int]:
    """Read per-engine max_concurrency from config/web_surfaces.yaml (H1)."""
    # বাংলা মন্তব্য: Docker flat layout (/app/surface_controls.py)-এ parents মাত্র ২টা (/app, /),
    # তাই parents[2] IndexError এড়াতে নিরাপদ ফলব্যাক ব্যবহার করা হয়েছে।
    parents = Path(__file__).resolve().parents
    repo_root = parents[2] if len(parents) > 2 else parents[-1]
    path = config_path or (repo_root / "config" / "web_surfaces.yaml")
    if not path.exists():
        return dict(_DEFAULT_CONCURRENCY)
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        surfaces = data.get("surfaces") or {}
        out: dict[str, int] = {}
        for name, spec in surfaces.items():
            if isinstance(spec, dict) and "max_concurrency" in spec:
                out[str(name)] = max(1, int(spec["max_concurrency"]))
        return out or dict(_DEFAULT_CONCURRENCY)
    except Exception as exc:
        logger.debug("surface_controls: concurrency config unreadable, using defaults")
        return dict(_DEFAULT_CONCURRENCY)


class EngineConcurrencyLimiter:
    """S1: Per-engine asyncio semaphore limiting concurrent in-flight requests."""

    def __init__(self, limits: dict[str, int] | None = None) -> None:
        self._limits = limits if limits is not None else load_surface_concurrency()
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._in_flight: dict[str, int] = {}

    def limit_for(self, engine: str) -> int:
        return self._limits.get(engine, 2)

    def in_flight(self, engine: str) -> int:
        return self._in_flight.get(engine, 0)

    def _sem(self, engine: str) -> asyncio.Semaphore:
        if engine not in self._semaphores:
            self._semaphores[engine] = asyncio.Semaphore(self.limit_for(engine))
        return self._semaphores[engine]

    @asynccontextmanager
    async def acquire(self, engine: str) -> AsyncIterator[None]:
        sem = self._sem(engine)
        await sem.acquire()
        self._in_flight[engine] = self._in_flight.get(engine, 0) + 1
        try:
            yield
        finally:
            self._in_flight[engine] = max(0, self._in_flight.get(engine, 1) - 1)
            sem.release()


class TenantSessionAffinity:
    """S2 + S4: Per-(tenant_id, session_id) engine affinity with TTL."""

    def __init__(self, ttl_s: float = 1800.0, max_entries: int = 2048) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, str], tuple[str, float]] = OrderedDict()

    def get(self, tenant_id: str, session_id: str, *, now: float | None = None) -> str | None:
        if not session_id:
            return None
        key = (tenant_id or "default", session_id)
        item = self._entries.get(key)
        if item is None:
            return None
        engine, expires_at = item
        ts = time.monotonic() if now is None else now
        if ts >= expires_at:
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return engine

    def set(self, tenant_id: str, session_id: str, engine: str, *, now: float | None = None) -> None:
        if not session_id or not engine:
            return
        key = (tenant_id or "default", session_id)
        ts = time.monotonic() if now is None else now
        self._entries[key] = (engine, ts + self._ttl_s)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)


class TenantSemanticCache:
    """S6 + S4: Tenant-isolated TTL response cache.

    ``sliding_refresh=True`` (#teach): হট এন্ট্রির TTL প্রতি hit-এ রিফ্রেশ হয় —
    বারবার জিজ্ঞাসিত ভালো উত্তর টিকে থাকে (বেশি ক্যাশ-হিট ⇒ কম কোটা)।
    ক্যাপ: ``max_ttl_multiple`` × ttl — স্ট্রিম/খবরের মতো প্রশ্নে সর্বোচ্চ
    ততক্ষণ স্টেল থাকতে পারে (ডিফল্ট 3×3০০s = ১৫ মিনিট)। ডিফল্ট off —
    hard-expiry চুক্তি (tests/test_web_surfaces_controls.py) অক্ষত থাকে।
    """

    def __init__(self, ttl_s: float = 300.0, max_entries: int = 1024, *,
                 sliding_refresh: bool = False, max_ttl_multiple: float = 3.0,
                 ttl_overrides: dict[str, float] | None = None) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._sliding = sliding_refresh
        self._max_multiple = max_ttl_multiple
        self._ttl_overrides = dict(ttl_overrides or {})
        self._entries: OrderedDict[str, tuple[str, float, float, float]] = OrderedDict()

    @staticmethod
    def make_key(tenant_id: str, model: str, prompt: str) -> str:
        norm_prompt = " ".join((prompt or "").strip().lower().split())
        digest = hashlib.sha256(f"{tenant_id or 'default'}|{model}|{norm_prompt}".encode("utf-8")).hexdigest()
        return digest

    def get(self, tenant_id: str, model: str, prompt: str, *, now: float | None = None) -> str | None:
        key = self.make_key(tenant_id, model, prompt)
        item = self._entries.get(key)
        if item is None:
            return None
        value, expires_at, created_at, entry_ttl = item
        ts = time.monotonic() if now is None else now
        if ts >= expires_at:
            self._entries.pop(key, None)
            return None
        if self._sliding:
            # হট এন্ট্রি টিকে থাকে — কিন্তু created_at + entry_ttl×multiple-এ হার্ড ক্যাপ।
            expires_at = min(ts + entry_ttl, created_at + entry_ttl * self._max_multiple)
            self._entries[key] = (value, expires_at, created_at, entry_ttl)
        self._entries.move_to_end(key)
        return value

    def set(self, tenant_id: str, model: str, prompt: str, response: str, *,
            now: float | None = None, ttl_s: float | None = None) -> None:
        if not response:
            return
        key = self.make_key(tenant_id, model, prompt)
        ts = time.monotonic() if now is None else now
        entry_ttl = ttl_s or self._ttl_overrides.get(model or "", self._ttl_s)
        self._entries[key] = (response, ts + entry_ttl, ts, entry_ttl)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)


_FRESH_MARKERS: tuple[str, ...] = (
    "খবর", "দাম", "আবহাওয়া", "আজকের", "এখনের", "লাইভ", "কত দাম",
    "news", "today", "latest", "breaking", "current price", "stock",
    "weather", "khobor", "dam koto",
)


def cache_ttl_for(prompt: str, *, default_s: float = 300.0, fresh_s: float = 60.0) -> float:
    """প্রম্পট-স্থিরতা অনুযায়ী TTL স্তর: সদ্য/খবরের মতো প্রশ্নে ছোট TTL।

    ভুল-মিলের দিক নিরাপদ: মার্কার পেলে শুধু TTL **ছোট** হয় (বেশি তাজা
    থাকে) — কখনো বড় নয়, তাই স্ট্যাল-ঝুঁকি বাড়ে না। সাবস্ট্রিং-মিল;
    ছোট শব্দের মিথ্যা মিল সহ্যযোগ্য (ফল নিরাপদ দিকেই)।
    """
    lowered = (prompt or "").lower()
    if any(marker in lowered for marker in _FRESH_MARKERS):
        return fresh_s
    return default_s


class SingleFlight:
    """S6+: একই (tenant, model, prompt)-এর সমসাময়িক কলে একটিই আপস্ট্রিম চলে —
    বাকিরা লিডারের ফল ভাগ করে নেয় (ফ্রি-টিয়ার কোটা বাঁচে, ফলোয়ার দ্রুত উত্তর পায়)।

    ক্যাশ-মতবাদ অনুযায়ী শুধু ভালো উত্তর শেয়ার হয় (ok=True); লিডার
    ব্যর্থ/refusal হলে ফলোয়ার নিজের ইঞ্জিন-লুপে যায়, কিছুই জমে না।

    SSE fan-out (#teach): লিডার প্রতিটি ডেল্টা publish() করে — subscribe()
    করা জয়েনাররা রিপ্লে + লাইভ ডেল্টা পায় (একই আপস্ট্রিম, বহু দর্শক)।
    """

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Future] = {}
        self._shares: dict[str, dict] = {}

    def join(self, key: str) -> asyncio.Future | None:
        """চলমান লিডার থাকলে তার future, না থাকলে None।"""
        return self._inflight.get(key)

    def begin(self, key: str) -> asyncio.Future:
        """লিডার হিসেবে future শুরু — একই কী-র পরের কল join করবে।"""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        self._shares[key] = {"replay": [], "subs": []}
        return fut

    def resolve(self, key: str, fut: asyncio.Future, value: str | None, ok: bool, *,
                clean: bool | None = None) -> None:
        """ফল ঘোষণা (idempotent — finally থেকে নিরাপদে ডাকা যায়)।

        ``clean`` স্ট্রিম-শেষের ধরন: True = পরিষ্কার done (soft উত্তরসহ),
        False = মাঝপথে ব্যর্থ। ডিফল্টে ok-এর সাথে মেলে।
        """
        if self._inflight.get(key) is fut:
            self._inflight.pop(key, None)
        if not fut.done():
            fut.set_result((value, ok))
        share = self._shares.pop(key, None)
        if share is not None:
            for queue in share["subs"]:
                queue.put_nowait(("end", ok if clean is None else clean))

    def publish(self, key: str, text: str, model: str = "supremeai-relay", meta: dict | None = None) -> None:
        """লিডারের একটি ডেল্টা — রিপ্লেতে জমে, লাইভ সাবস্ক্রাইবারে যায়।"""
        share = self._shares.get(key)
        if share is None:
            return
        item = ("delta", text, model, meta)
        share["replay"].append(item)
        for queue in share["subs"]:
            queue.put_nowait(item)

    def subscribe(self, key: str):
        """চলমান স্ট্রিমে যোগ: (রিপ্লে-কপি, লাইভ কিউ); না থাকলে None।"""
        share = self._shares.get(key)
        if share is None:
            return None
        queue: asyncio.Queue = asyncio.Queue()
        share["subs"].append(queue)
        return list(share["replay"]), queue


class EngineHealthTracker:
    """ইঞ্জিন সাফল্য-হার (EWMA) — অর্ডারিং-কী-তে latency/rate অনুপাত দেয়।

    ডিজাইন-মতবাদ: একটি সফল কলই স্বাস্থ্যের প্রমাণ ("a guess must not cool a
    healthy surface") — তাই ok-তে হার পূর্ণ 1.0 ফিরে; প্রতিটি ব্যর্থতা হারকে
    ``decay`` দিয়ে গুণ করে ধীরে নামায় (ডিফল্ট 0.3)। স্ট্রিক-গণনার বদলে
    মসৃণ হার — ব্যর্থতা বাড়লে ইঞ্জিন পরে যায়, সফল হলে সঙ্গে সঙ্গে আগে।
    """

    def __init__(self, decay: float = 0.3) -> None:
        self._decay = decay
        self._rates: dict[str, float] = {}

    def record(self, engine: str, ok: bool) -> None:
        if not engine:
            return
        if ok:
            self._rates[engine] = 1.0
        else:
            self._rates[engine] = self._rates.get(engine, 1.0) * self._decay

    def pass_rate(self, engine: str) -> float:
        return self._rates.get(engine, 1.0)


def score_response_quality(text: str, *, min_chars: int = 8) -> float:
    """S8: Return a quality score in [0.0, 1.0] for a web-engine response."""
    if not text or not text.strip():
        return 0.0
    cleaned = text.strip()
    if len(cleaned) < min_chars:
        return 0.2
    lowered = cleaned.lower()
    if any(marker in lowered for marker in _REFUSAL_MARKERS):
        return 0.3
    return 1.0
