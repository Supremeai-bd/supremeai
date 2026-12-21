"""core/tests/core/test_cache_metrics_ownership.py — metrics-ownership contract tests (#1487).

চুক্তি (CACHE_MODULE_OWNERSHIP.md-র একক সত্য):
  • IntelligentCache  = general facade এবং একমাত্র accounting owner
    (hits/misses/hit_rate/savings — semantic hit-ও এখানেই গোনা হয়; SemanticCache নিজে কোনো
    counter রাখে না — এই ফাইল সেটা পিন করে)।
  • MultiLayerCache   = chat/session লেয়ারের stats owner — telemetry/admin সারফেস
    (get_cache_metrics / endpoints_command) এই owner-কেই পড়ে।
  • QueryCache        = deprecation ঘোষিত (AST-ভেরিফাইড 0 production consumer)।
  • Tower semantic capacity = DEFAULT_MAX_ENTRIES 20 (SEMANTIC_CACHE_MAX_ENTRIES দিয়ে
    override; topK clamp 3–10) — historical maxEntries=20 দাবি current source দিয়ে যাচাই।

Offline: Redis সব জায়গায় fake; কোনো নেটওয়ার্ক নেই।
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import core.cache.multi_layer_cache as mlc
import core.cache.intelligent_cache as ic
from core.cache.multi_layer_cache import MultiLayerCache
from core.cache.intelligent_cache import CacheConfig, CacheTier, IntelligentCache

REPO_ROOT = Path(__file__).resolve().parents[4]
BRIDGE_ISSUE = 1487


@pytest.fixture(autouse=True)
def _stub_predictive(monkeypatch):
    """get() ভারী predictive engine import এড়াতে মক (আগের coverage suite-এর মতোই)।"""
    engine = AsyncMock()
    engine.cache_client = None
    engine.initialize = AsyncMock(return_value=None)
    engine.record_access = AsyncMock(return_value=None)
    fake = types.ModuleType("core.cache.predictive_cache_engine")
    fake.get_predictive_engine = lambda: engine
    monkeypatch.setitem(sys.modules, "core.cache.predictive_cache_engine", fake)
    yield engine


@pytest.fixture(autouse=True)
def _fresh_singletons():
    """Singleton state লিক রোধ — প্রতি টেস্টে পরিষ্কার অবস্থা।"""
    ic._cache_instance = None
    ic.IntelligentCache._instance = None
    with mlc._session_lock:
        mlc._session_cache.clear()
    yield
    ic._cache_instance = None
    ic.IntelligentCache._instance = None
    with mlc._session_lock:
        mlc._session_cache.clear()


@pytest.fixture
def cache():
    """Redis ছাড়া pure-local facade (L1 accounting চুক্তির মূল পথ)।"""
    with patch.object(IntelligentCache, "_initialize_redis"):
        c = IntelligentCache(config=CacheConfig(enabled=True))
    c._redis_client = None
    return c


# ── A. IntelligentCache = একমাত্র facade accounting owner ─────────────────────


async def test_get_or_compute_exact_hit_accounting(cache):
    """miss→compute→set, পরের কলে exact hit: ঠিক ১ miss + ১ hit + savings।"""
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return "v1"

    v1 = await cache.get_or_compute(key="k", compute_fn=compute, estimated_cost_usd=0.01)
    v2 = await cache.get_or_compute(key="k", compute_fn=compute, estimated_cost_usd=0.01)
    assert (v1, v2) == ("v1", "v1")
    assert calls["n"] == 1  # দ্বিতীয়বার compute হয়নি
    assert cache.stats.hits == 1 and cache.stats.misses == 1
    assert cache.stats.total_api_calls_avoided == 1
    assert cache.stats.total_savings_usd == pytest.approx(0.01)
    assert cache.stats.hit_rate == pytest.approx(0.5)  # property → 0..1 রেশিও


async def test_ttl_expiry_evicts_exactly_one_miss(cache):
    """TTL শেষে entry eviction + ঠিক এক অতিরিক্ত miss (#1363 চুক্তি facade-level)।"""
    await cache.set(key="exp", value="x", ttl=0.05, tier=CacheTier.WARM)
    assert cache._local_cache["exp"]["value"] == "x"
    await asyncio.sleep(0.06)
    got = await cache.get_or_compute(key="exp", compute_fn=lambda: _ret("fresh"))
    assert got == "fresh"
    # মেয়াদোত্তীর্ণ পুরনো entry lookup-সময়েই evict হয়েছে (ঠিক এক miss); fresh compute
    # তারপর WARM-tier TTL-এ re-set হয়েছে — value বদলে 'fresh' প্রমাণ করে replace হয়েছে
    assert cache._local_cache["exp"]["value"] == "fresh"
    assert cache.stats.misses == 1 and cache.stats.hits == 0


async def _ret(v):
    return v


async def test_semantic_hit_accounting_and_exact_backfill(cache, monkeypatch):
    """semantic hit = IntelligentCache.stats-এ গোনা হয়; backfill-এর পরে exact hit।"""
    sem_get = AsyncMock(return_value="sem-answer")
    sem_set = AsyncMock(return_value=None)
    fake = types.ModuleType("core.cache.semantic_cache")
    fake.semantic_cache = types.SimpleNamespace(get=sem_get, set=sem_set)
    monkeypatch.setitem(sys.modules, "core.cache.semantic_cache", fake)

    r1 = await cache.get_or_compute(
        key="k", compute_fn=lambda: _ret("fresh"),
        semantic_prompt="বাংলা মেলানো প্রম্পট", estimated_cost_usd=0.02,
    )
    assert r1 == "sem-answer"  # exact miss → semantic hit
    assert cache.stats.hits == 1 and cache.stats.misses == 1  # semantic hit-ও owner-এ গোনা
    assert cache.stats.total_api_calls_avoided == 1
    sem_get.assert_awaited_once()
    sem_set.assert_not_awaited()  # semantic HIT-পথে semantic store কল হয় না — backfill facade-এর নিজের set()
    assert "k" in cache._local_cache  # backfill exact key-তে (facade set)

    r2 = await cache.get_or_compute(
        key="k", compute_fn=lambda: _ret("fresh"), semantic_prompt="same"
    )
    assert r2 == "sem-answer"
    sem_get.assert_awaited_once()  # দ্বিতীয়বার semantic আদৌ জিজ্ঞাসা হয়নি (exact hit)
    assert cache.stats.hits == 2


def test_invalidate_pattern_counts_and_cascade(cache):
    """pattern invalidation: গণিত হয় কতগুলো key মুছল; '*' সব মুছে।"""
    for k in ("user:1", "user:2", "other:1"):
        cache._local_cache[k] = {"value": k, "expires_at": None}
    n = cache.invalidate("user:")
    assert n == 2 and set(cache._local_cache) == {"other:1"}
    n2 = cache.invalidate("*")
    assert n2 == 1 and not cache._local_cache


async def test_local_layer_bounded_eviction(cache, monkeypatch):
    """MEMLEAK-002 চুক্তি: set() আসল পথেই local layer bounded — সীমা ছাড়ালে পুরনো FIFO-evict।"""
    monkeypatch.setattr(cache, "_local_cache_max", 5)
    for i in range(7):
        await cache.set(key=f"k{i}", value=i)
    assert len(cache._local_cache) == 5
    assert "k0" not in cache._local_cache and "k1" not in cache._local_cache
    assert "k6" in cache._local_cache  # নতুনগুলো থাকে


def test_get_stats_is_the_owner_surface(cache):
    """get_stats() = accounting owner-এর পাবলিক সারফেস; to_dict() চুক্তি অক্ষত।"""
    cache.stats.hits, cache.stats.misses = 3, 1
    s = cache.get_stats()
    assert s["hits"] == 3 and s["misses"] == 1
    assert s["hit_rate"] == "75.00%"  # to_dict()-এর %-string ফরম্যাট
    assert s["total_savings_usd"] == 0.0
    assert s["local_cache_size"] == len(cache._local_cache)
    assert {"circuit_breaker_open", "enabled", "api_calls_avoided"} <= set(s)


# ── B. MultiLayerCache = chat/session লেয়ার stats owner (telemetry/admin সারফেস) ──


def _ml():
    m = MultiLayerCache()
    m._redis_cache = None
    return m


async def test_multi_layer_session_hit_miss_and_statistics_math():
    m = _ml()
    # redis নেই → session layer-ই পথ
    await m.set(prompt="প্রম্পট", response="উত্তর-টোকেন-পাঁচ", model_name="m", user_id="u1", session_id="s1")
    hit = await m.get(prompt="প্রম্পট", model_name="m", user_id="u1", session_id="s1")
    assert hit and hit["source"] == "L4_SESSION_CACHE"
    miss = await m.get(prompt="অন্য প্রম্পট", model_name="m", user_id="u1", session_id="s1")
    assert miss is None
    assert m.cache_stats["session_hits"] == 1 and m.cache_stats["misses"] == 1
    st = await m.get_cache_statistics()
    assert st["total_accesses"] == 2
    assert st["hit_rate_percentage"] == pytest.approx(50.0)
    assert st["local_cache_hits"] == 1 and st["local_cache_misses"] == 1
    assert st["tokens_saved"] > 0 and st["avg_tokens_saved_per_hit"]


def test_telemetry_and_admin_read_the_multi_layer_owner():
    """telemetry.get_cache_metrics ও endpoints_command সরাসরি MultiLayerCache owner-কেই পড়ে
    — মেট্রিক্স সারফেস অন্য কোথাও সরে গেলে এই চুক্তি ভাঙবে (source-contract)।"""
    tel = (REPO_ROOT / "apps/core/api/v1/telemetry.py").read_text(encoding="utf-8")
    assert "from core.cache.multi_layer_cache import multi_layer_cache" in tel
    assert "multi_layer_cache.get_cache_statistics()" in tel
    cmd = (REPO_ROOT / "apps/core/api/routes/admin_dashboard/endpoints_command.py").read_text(encoding="utf-8")
    assert "from core.cache.multi_layer_cache import multi_layer_cache" in cmd
    assert "get_cache_statistics()" in cmd


# ── C. SemanticCache = নিজের কোনো counter নেই — হিসাব IntelligentCache-ই করে ────


def test_semantic_cache_keeps_no_independent_counters():
    """semantic_cache.py-তে কোনো hits/misses counter নেই — accounting একমাত্র
    IntelligentCache.stats-এ (single-owner চুক্তি; duplicate accounting regression-নিষিদ্ধ)।"""
    src = (REPO_ROOT / "apps/core/cache/semantic_cache.py").read_text(encoding="utf-8")
    assert "self.stats" not in src
    assert 'stats["hits"]' not in src and "hits +=" not in src
    fac = (REPO_ROOT / "apps/core/cache/intelligent_cache.py").read_text(encoding="utf-8")
    assert "self.stats.hits += 1" in fac  # semantic hit-ও facade-এই গোনা হয়


# ── D. Tower semantic capacity — historical maxEntries=20 দাবির current evidence ──


def test_tower_semantic_capacity_default_is_20():
    """#1487 checklist: Tower semantic-cache capacity historical maxEntries=20 —
    বর্তমান source অনুযায়ী DEFAULT_MAX_ENTRIES=20 (env SEMANTIC_CACHE_MAX_ENTRIES
    override; topK clamp 3–10)।"""
    src = (REPO_ROOT / "infra/mcp-control-plane/src/lib/semantic_cache.ts").read_text(encoding="utf-8")
    assert "const DEFAULT_MAX_ENTRIES = 20;" in src
    assert "SEMANTIC_CACHE_MAX_ENTRIES" in src
    assert "Math.max(3, Math.min(10, maxEntries()))" in src


# ── E. QueryCache = deprecation ঘোষিত (0 production consumer, AST-ভেরিফায়েড) ────


# বাংলা (P1-১): এই টেস্টটি ইচ্ছাকৃতভাবে deprecated API ডাকে — তাই যে সতর্কতা
# এখানে জন্মায় সেটি "লুকানো deprecation" নয়, বরং পরীক্ষার বিষয়বস্তু।
@pytest.mark.filterwarnings("ignore:core.cache.query_cache:DeprecationWarning")
def test_query_cache_deprecation_declared():
    """query_cache module deprecation চুক্তি: get_cache() DeprecationWarning দেয়,
    আচরণ অপরিবর্তিত (বিদ্যমান coverage suite গ্রিন থাকবে)।"""
    import warnings

    import core.cache.query_cache as qc

    qc._global_cache = None
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        inst = qc.get_cache()
    assert any(issubclass(x.category, DeprecationWarning) for x in w)
    assert inst is qc.get_cache()  # singleton অক্ষত
    stats = inst.get_stats()
    assert {"hits", "misses", "hit_rate", "enabled"} <= set(stats)
