# Cache Module Ownership & Reuse-Benefit Graph (#1487)

> একক সত্য: প্রোডাকশনে কে কী cache-রোল চালায় — AST import-walk evidence-ভিত্তিক
> (import-node analysis, function-level import সহ — grep-হিট নয়)। চুক্তি-টেস্ট:
> `core/tests/core/test_cache_metrics_ownership.py`।
> Snapshot: main `48534b8` · 2026-12-04 · agent paykaribazaronline

## ১. AST consumer inventory (production, non-test)

| মডিউল | প্রোডাকশন importer (AST-নির্দিষ্ট) | রোল | রায় |
|---|---|---|---|
| `core/intelligent_cache.py` | `core/services/auto_healer.py:611` (`get_cache`); semantic/predictive lazy-wire অভ্যন্তরীণ | general facade: L1 bounded (১০০০, FIFO) + Redis L2, circuit breaker, tier TTL, **single accounting owner** (`CacheStats`) | **মালিক** — রাখা হবে |
| `core/cache/multi_layer_cache.py` | `core/api/routes/chat.py:12`, `core/api/v1/telemetry.py:8`, `core/api/routes/admin_dashboard/endpoints_command.py:331`, `core/api/routes/admin.py:120` (`invalidate_session_cache`), `core/startup/agents.py:52` (`start_swarm_cache_invalidator`) | chat/session লেয়ার (L1 exact redis + L4 session TTLCache), layer-hit stats + tokens_saved, smart TTL, ErrorEvent invalidation | **distinct role — documented exception** (chat-session সারফেস vs general facade; consumer সারফেস আলাদা) |
| `core/cache/semantic_cache.py` | singleton `semantic_cache` — `core/intelligent_cache.py:331/344` (lazy, #1418 wire), `core/services/email/email_service.py:215`; ক্লাস `scripts/ops/verify_capabilities.py` | similarity strategy (ExperienceDatabase vector backend); **নিজের কোনো hit/miss counter নেই** — হিসাব IntelligentCache.stats-এ | **distinct role** — strategy হিসেবে রাখা |
| `core/cache/predictive_cache_engine.py` | `core/intelligent_cache.py:204` (`record_predictive_access` lazy wire), `core/api/routes/cache_predictions.py` | Markov next-key predictor | **distinct role** |
| `core/cache/redis_manager.py` | ২০+ production site (transport singleton: idempotency locks, rate-limit, health probes, browser `MultiLevelCache`) | redis **transport** — cache policy নয় | **infra** — consolidation scope-এর বাইরে |
| `core/cache/query_cache.py` | **শূন্য** (`core/optimization/performance_optimizer.py`-এর `self.query_cache` নিজস্ব `LRUCache` attr — এই মডিউল নয়; `scripts/refactor/superai_transform.py` legacy টুল) | Redis-only LLM query cache, নিজস্ব stats dict | **dead-in-production — DEPRECATED** (DeprecationWarning জারি; deletion owner-অনুমোদনের অপেক্ষায়) |
| `core/intelligent_cache_bridge.py` | **runtime importer শূন্য** — কিন্তু vocabulary `core/contracts/canonical_status.py` TaskType-এ canonicalized (#1037: legacy aliases `CODE/CHAT/BENGALI/...` এখানে সংজ্ঞিত, "zero call-site changes" চুক্তি) | token-compression + cache-key জেনারেটর (অবনত/অসক্রিয়), ভোকাবুলারি-হোস্ট (নিষ্ক্রিয়) | **ভোকাবুলারি-হোস্ট** — runtime-অংশ পরের slice-এ retirement candidate (TaskType চুক্তি অক্ষত রেখে) |

## ২. Reuse-benefit graph (কেন কোনো blind merge নয়)

- **IntelligentCache ↔ MultiLayerCache**: দুটোই L1+Redis layering করে, কিন্তু consumer সারফেস ভিন্ন — general facade (auto_healer) বনাম chat-session (chat/telemetry/admin/dashboard)। Merge করলে chat-লেয়ারের layer-hit stats (`exact/session/semantic/prefix_hits`), tokens_saved, smart-TTL, swarm invalidator ও ErrorEvent invalidation — সব facade-এ ঢোকাতে হয় = বড় blast-radius, বর্তমান evidence-এ reuse-লাভ < migration-ঝুঁকি। **Exception বজায়।**
- **SemanticCache ↔ IntelligentCache**: semantic ইতিমধ্যে facade-এ wired (#1418, lazy-import — import-time ExperienceDatabase eager-construction এড়াতে) এবং হিসাব facade-এই হয় → এটি consolidation নয়, ইতিমধ্যে একক-মালিকানা।
- **QueryCache**: ০ consumer → কোনো reuse-লাভ নেই; কেবল রক্ষণাবেক্ষণ-ব্যয় + দ্বিতীয় stats অভিধান (accounting fragmentation ঝুঁকি)। Deprecation-ই সঠিক প্রথম পাহারা।
- **Bridge**: ক্লাসগুলো অকার্যকর, তবে `canonical_status.TaskType` legacy-aliases এই মডিউলের পুরনো নাম বহন করে (উৎস-কমেন্ট ও #1037 প্রমাণ) — মুছলে ভোকাবুলারি-চুক্তি ভাঙে। আগে TaskType-alias-এর উৎস-স্থানান্তর দরকার (পরের slice)।

## ৩. একক accounting-owner চুক্তি (test-পিনড)

1. **IntelligentCache.stats** = একমাত্র জেনারেল-ফেসাড হিসাব (exact hit/miss/TTL-eviction, semantic hit-ও এখানে; `get_stats()`/`hit_rate` পাবলিক সারফেস)।
2. **MultiLayerCache.cache_stats** = chat-লেয়ার হিসাব এবং **telemetry/admin মেট্রিক্স-সারফেস কেবল এই owner-কেই পড়ে** (`get_cache_statistics` → `hit_rate_percentage`, `total_accesses`)।
3. **SemanticCache** নিজের কোনো counter রাখবে না (duplicate-accounting নিষিদ্ধ)।
4. নতুন কোনো মডিউল নিজস্ব hit/miss counter বানালে এই doc আপডেট + ownership test আপডেট বাধ্যতামূলক।

## ৪. ৭→৪ revised design (evidence-backed)

মূল লক্ষ্য ৭→৪; বর্তমান গাছে ৬ মডিউল (autocache_proxy ইতিমধ্যে retired, #1457)। Revised:

- **রাখা হবে (৪ রোল):** IntelligentCache (facade+accounting) · MultiLayerCache (chat/session) · SemanticCache (similarity strategy) · PredictiveCacheEngine (predictor)। redis_manager আলাদা infra স্তর (গণনার বাইরে)।
- **Retirement পাথ (২):** `query_cache.py` (এই PR-এ deprecated; owner-অনুমোদনে মুছে ৬→৫) → `intelligent_cache_bridge.py` runtime-অংশ (TaskType চুক্তি canonical_status-এ সরিয়ে নিয়ে ৫→৪)।
- **প্রত্যাখৃত:** এক PR-এ সব মিশিয়ে ফেলা — consumer প্রমাণ ছাড়া useful-code delete নিষিদ্ধ (#1487 checklist)।

## ৫. Tower semantic capacity (checklist item 5) — current evidence

`infrastructure/mcp-control-plane/src/lib/semantic_cache.ts`:
- `DEFAULT_MAX_ENTRIES = 20` (line 30) — historical **maxEntries=20 এখনও ডিফল্ট** ✓
- `SEMANTIC_CACHE_MAX_ENTRIES` env দিয়ে override; `topK() = Math.max(3, Math.min(10, maxEntries()))` (line 73) — topK clamp ৩–১০
- পিন-টেস্ট: `test_tower_semantic_capacity_default_is_20`। Deployment-ভাবে কী বসে তা আলাদা acceptance (source-presence ≠ live success — ইস্যুর ভাষ্য মেনে)।

## ৬. বিদ্যমান চুক্তি যেগুলো গ্রিন রাখতে হবে

- #1363: local-fallback TTL + একক hit/miss accounting (`_get_local`) — facade-লেভেল contract tests এখন আছে
- #1418: semantic wiring (lazy import + backfill-to-exact) — hit-path টেস্ট পিনড
- #1457: autocache_proxy retirement — পুনঃপ্রবর্তন নয়
