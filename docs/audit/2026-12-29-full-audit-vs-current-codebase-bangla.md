# SupremeAI Full Audit (২১ ক্যাটাগরি) বনাম বর্তমান কোডবেস — তুলনা রিপোর্ট

**তারিখ:** ২০২৬-১২-২৯ · **ভাষা:** বাংলা (ব্যবহারকারীর অনুরোধ অনুযায়ী)
**অডিট রিপোর্ট:** `SupremeAI-Full-Audit-21-Categories-Bangla.pdf` (১৫ পৃষ্ঠা) — দাবি করা snapshot: core `a5777c82b302` (#3035, ২০২৬-১২-২৯ ০৮:১৮ +০৬) + public `00d11b5b4e75` (#1369)
**আমাদের বর্তমান কোড:** এই রেপো `supremeai`, HEAD `b245775` (#3038), branch `arena/4a5901f5-supremeai`
**পদ্ধতি:** অডিটের প্রতিটা বড় দাবি সরাসরি ফাইল খুলে / grep / line-count করে যাচাই করা হয়েছে (verify-before-trust — অডিট নিজেই এই নীতি দাবি করে)। লাইভ সার্ভিস প্রোব (Render/Supabase-এর live state) এই তুলনায় অন্তর্ভুক্ত নয় — সেটা শুধু কোড দিয়ে প্রমাণ করা যায় না।

---

## ১. সারসংক্ষেপ — মূল রায়

| প্রশ্ন | উত্তর |
|---|---|
| অডিটটা কি আমাদের বর্তমান কোডের সাথে মেলে? | **হ্যাঁ, মূলত মেলে।** হুবহু একই line-count মিলেছে এমন প্রমাণ: workflows মোট ৮,০২৭ লাইন, `apps/`-এ `except Exception` ২,৮৪৬, `finops/guard.py` ২৪১ লাইন, `useChatStore.ts` ২,৭৫৭ লাইন, e2e ৪ spec = ২৬৮ লাইন, frontend test ৩৫৬ ফাইল / ২,১৪৮ `it()`, mega-migration ১,৯৩০ + ১,৮৫৬ লাইন, DR runbook ৮১ লাইন — সবই অডিটের সংখ্যার সাথে একদম এক। অর্থাৎ অডিট যে snapshot থেকে লেখা, আমাদের HEAD (`#3038`) তার প্রায় একই কোড (#3035-এর পর মাত্র ~৩ PR-এর ব্যবধান; এই checkout-এ git history depth মাত্র ১, তাই commit-diff সরাসরি দেখা যায়নি)। |
| অডিটের স্কোরের গড় ঠিক আছে? | ✔ স্কোরবোর্ডের ২১টা স্কোর যোগ করে গড় = **৬.৮৯ → ৬.৯/১০** (অডিটের দাবি ৬.৯ ✔); ১–১৪ গড় ৬.৯৫→৭.০ ✔; ১৫–২১ গড় ৬.৭৭→৬.৮ ✔। |
| সব দাবি কি সত্যি? | ❌ না। **১৪টা ক্যাটাগরির মধ্যে বেশিরভাগ দাবি সত্যি**, কিন্তু অন্তত **৪টা জায়গায় অডিট ভুল / অতিরঞ্জিত** (নিচে §৫ দেখুন) এবং **ক্যাটাগরি ৮–১৪-এর বিস্তারিত বডিই PDF-তে নেই** — শুধু স্কোরবোর্ডে সংখ্যা আছে, প্রমাণ নেই। |
| P0 চারটার অবস্থা এখন কী? | ৪টার মধ্যে **৩টা এখনো হুবহু সত্যি** (kill-switch stub, admin swarm queue ungated, restore drill ০টা) এবং **১টা এই রেপো থেকে যাচাই করা যায় না** (public রেপোর `security-scan.yml`-এর typo — আমাদের `public-mirror/` কপিতে ফাইলটা **সঠিক** আছে)। |
| এই অডিট কি বিশ্বাস করে কাজ শুরু করা যায়? | **হ্যাঁ, তবে যাচাই করে।** P0/P1-এর কাজগুলো করার আগে প্রতিটা ফাইলের বর্তমান অবস্থা দেখে নেওয়াই নিরাপদ — কারণ অডিট নিজেই এক জায়গায় (V-7, finops guard) ভুল স্বীকার করেছে, এবং আমাদের যাচাইয়ে আরও ৪টা একই ধরনের surface-level ভুল পাওয়া গেছে। |

---

## ২. কাঠামোগত সমস্যা — PDF-তেই যা নেই

1. **ক্যাটাগরি ৮–১৪-এর বিস্তারিত অনুপস্থিত।** PDF-এর ১৫ পৃষ্ঠায় আছে: কভার + Executive Summary + স্কোরবোর্ড (পৃষ্ঠা ১–৩), ক্যাটাগরি ১–৭ (পৃষ্ঠা ৩–৮), ক্যাটাগরি ১৫–২১ (পৃষ্ঠা ৮–১৪), Top-Fix جدول + ৯০-দিনের প্ল্যান (পৃষ্ঠা ১৪–১৫)। ক্যাটাগরি ৭-এর পর সরাসরি Section B (ক্যাটাগরি ১৫) শুরু — **৮ Security (৭.৪), ৯ Performance (৬.৪), ১০ Testing (৭.৫), ১১ System Architecture (৭.০), ১২ Observability (৬.৫), ১৩ Maintainability (৬.৫), ১৪ Code Quality (৫.৫) — এই সাতটার কোনো প্রমাণ-ভিত্তিক বডি PDF-তে নেই**, শুধু স্কোরবোর্ডে সংখ্যা আর মাঝে মাঝে সারসংক্ষেপে খণ্ডিত উল্লেখ (যেমন except-count ২,৮৪৬, coverage ratchet, mypy/ruff, histogram)। ফলে এই সাতটা স্কোর **কোন প্রমাণের ভিত্তিতে দেওয়া, তা পাঠক যাচাই করতে পারবেন না**। "পূর্ণাঙ্গ ২১ ক্যাটাগরি" দাবির সাথে এটা মেলে না — আসলে বিস্তারিত আছে ১৪ ক্যাটাগরির।
2. **সব দাবি এই রেপো থেকে যাচাইযোগ্য নয়।** অডিট দুইটা রেপো মিলিয়ে লেখা (core + `supremeai-public`)। আমাদের হাতে আছে শুধু core রেপো + তার ভেতরের `public-mirror/` কপি (যা public রেপো থেকে sync করা, scope-সীমিত — mirror-এ workflow আছে ৮টা, অডিট public-এর জন্য দাবি করে ১২টা)। তাই public-নির্দিষ্ট দাবিগুলো (V-1 security-scan typo, `auto-release-tag.yml`-এর hardcoded `v2.5.4` fallback, mirror drift ১৬ ফাইল) **এখান থেকে প্রমাণ বা খণ্ডন — কোনোটাই করা যায় না**; public রেপোতে সরাসরি দেখতে হবে।

---

## ৩. সংখ্যাগত যাচাই (কভার পৃষ্ঠার দাবি বনাম আজকের মাপ)

| দাবি (অডিট) | আজ মাপা (এই রেপো, HEAD b245775) | রায় |
|---|---|---|
| Python ফাইল ৩,৭৮৩ | ৩,৭৯৫ (সব `.py`; গোনার পদ্ধতিতে সামান্য পার্থক্য) | ✔ প্রায় মেলে |
| Python LOC ৭,৬৫,৮০০ | ৭,৬০,৭৬৩ লাইন (সব `.py`) | ✔ প্রায় মেলে (−০.৭%, গোনার পদ্ধতি) |
| Python test ≈১৬,১৫৮ (`def test_`) | ১৬,৩৭২ | ✔ প্রায় মেলে |
| Frontend test ≈২,১৪৮ `it()` | `public-mirror/src`-এ ঠিক **২,১৪৮** `it()` + ৩৫৬ test ফাইল | ✔ **হুবহু মেলে** |
| Workflow ১৮ (core) / ১২ (public), মোট ৮,০২৭ YAML লাইন | core-এ ঠিক **১৮টা**, মোট **৮,০২৭ লাইন**; mirror-এ ৮টা (scope-সীমিত কপি) | ✔ core হুবহু মেলে; public-এর ১২ এই রেপোতে যাচাই অসম্ভব |
| MCP ৫১ tool-মডিউল / ~২২৩ tool | `infra/mcp-control-plane/src/tools/`-এ ঠিক **৫১ ফাইল**; registration grep-19এ `registerTool` ৩৫ + `server.tool(` ১৯৪ ≈ ২২৯ (পদ্ধতিভেদ) | ✔ মেলে |
| en↔bn i18n ১,৫৪৭/১,৫৪৭ key, শূন্য পার্থক্য | নিজে মেপে: en ১,৫৪৭, bn ১,৫৪৭, **পার্থক্য ০** | ✔ **হুবহু মেলে** |
| `apps/`-এ `except Exception` ২,৮৪৬ | নিজে grep: ঠিক **২,৮৪৬** | ✔ **হুবহু মেলে** |
| Coverage ratchet: overall ২৭.২%→৪৩, critical→৬০, important→৩৮ | `ops/ci/coverage_policy.yaml`-এ ramp-এর শেষ ধাপ ঠিক এগুলোই (overall locked 43, critical 60, important 38; measured baseline 27.20%) | ✔ মেলে |
| ci-pr.yml ১৫ job / ৯৮ step; unified-pipeline ১১ job / ৫৬২ লাইন | YAML parse: ci-pr ঠিক **১৫ job**, ~৯৬ step; unified ঠিক **১১ job**, ৫৬১ লাইন | ✔ মেলে |
| Alembic ৩৮ revision + ১ SQL, একক head `mcp_reg_0002` | `versions/`-এ ৩৯ `.py` ফাইল = ৩৮ revision + `__init__.py`, + `001_initial_schema.sql`; `mcp_reg_0002` revision আছে; merge migration ৩টা আছে (`6250e2a31d38`, `cb8d8501f289`, `h3i4j5k6l7m8`) | ✔ মেলে (single-head পুরোপুরি পুনঃপ্রমাণের জন্য tuple-form `down_revision` parse দরকার ছিল — অডিটের বর্ণনার সাথে সামঞ্জস্যপূর্ণ) |
| Supabase migration ৩১ ফাইল, ১৯ CREATE TABLE, ১৯ RLS | `infra/supabase/migrations/`-এ ঠিক ৩১ ফাইল; grep-এ ১৯ / ১৯ | ✔ হুবহু মেলে |
| Provider সংখ্যা ২২ | `_MODEL_KEY_MAP`-এ **২১টা key** (`apps/core/llm/llm_gateway/registry.py:16-42`; `gpt`/`openai`, `hf`/`huggingface` alias) | ≈ সামান্য পার্থক্য (alias গোনার পদ্ধতি) |

---

## ৪. ক্যাটাগরি-ভিত্তিক তুলনা (১–২১)

### ক্যাটাগরি ১–৭ ও ১৫–২১ (যেগুলোর বিস্তারিত PDF-তে আছে)

| # | ক্যাটাগরি (স্কোর) | অডিটের মূল দাবি | বর্তমান কোডে যাচাই | রায় |
|---|---|---|---|---|
| ১ | Infrastructure (৭.৫) | `render.yaml`-এ মাত্র ৩ সার্ভিস (api-blue L4, browser-live L87, mcp-blue L119), সব free + `autoDeploy: false`; registry-তে ~৮ সার্ভিস অর্থাৎ ৫টা IaC-এর বাইরে; api-blue-এ ৩টা env key duplicate; keepwarm ৬ URL, cron `*/10`; stale MCP Tower ঘটনা | হুবহু মেলে। `render.yaml`-এ ৩ সার্ভিসই; duplicate key: `SUPREMEAI_MASTER_KEY` (L35+L70), `API_KEY_SIGNING_SECRET` (L37+L72), `STEALTH_WEBHOOK_SECRET` (L33+L78); `config/service_registry.yaml` header-এ 3+3 blue/green + browser + brain = ৮ সার্ভিস; keepwarm `infra/cloudflare-render-keepwarm/wrangler.toml` cron `*/10`, `worker.js`-এ ৬ target (required মাত্র ২টা); `docs/audit/2026-12-23-mcp-tower-stale-deploy-audit.md` আছে | ✔ **সত্যি** |
| ২ | Release management (৭.০) | VERSION 2.5.19, CHANGELOG-এ শুধু `[Unreleased]`, git tag নেই; public auto-tag-এ hardcoded `v2.5.4` fallback | `VERSION` = `2.5.19` ✔; `CHANGELOG.md`-এ versioned section নেই, শুধু `[Unreleased]` (L7) ✔; এই checkout-এ tag ০টা (তবে clone depth ১ — tag-absence এর প্রমাণ দুর্বল); `auto-release-tag.yml` core/mirror কোনোখানেই নেই — public-নির্দিষ্ট, এখানে যাচাই অসম্ভব | ✔ core অংশ **সত্যি**; public অংশ যাচাইযোগ্য নয় |
| ৩ | Database (৭.৫) | ৩৮+১ migration, mega-migration ১,৯৩০ ও ১,৮৫৬ লাইন; দুই সমান্তরাল migration সিস্টেম (Alembic + Supabase SQL); nightly encrypted backup বাস্তব | Mega-migration দুটোই হুবহু একই লাইনসংখ্যা (`k1l2m3n4o5p6…` ১,৯৩০; `cfe7c95dbee2…` ১,৮৫৬); `ops/backup/pg_nightly_backup.py`-এ AES-256-CBC + PBKDF2 200,000 iter, raw dump artifact-এ যায় না | ✔ **সত্যি** |
| ৪ | Cache & scalability (৬.০) | L1/L2 cache আছে, কিন্তু distributed rate limiter env-opt-in; ডিফল্ট limiter per-process → blue/green-এ ২ replica-র আলাদা budget | ✔ হুবহু: `apps/gateway/service/cache.py` MultiTierResponseCache (L33), L1 size default ১০০০ (L22), ৫ Upstash tier (L24–29); `redis_rate_limit.py:80` `_env_flag("RATE_LIMIT_DISTRIBUTED")` ছাড়া চালুই হয় না; `apps/gateway/main.py:238` `build_key_limiters()` per-process `SlidingWindowLimiter` | ✔ **সত্যি** |
| ৫ | Backend reliability (৭.৫) | `/healthz`-এ SHA নেই (শুধু version), `/release`-এ আছে; auto-rollback opt-in; watchdog report-only | ✔: `apps/gateway/service/app.py` health_check payload-এ `version=resolve_version()` আছে, SHA নেই; `/release` আলাদা endpoint-এ SHA আছে; `_cd-deploy.yml:184,264` `vars.AUTO_ROLLBACK_ENABLED == 'true'` না হলে শুধু manual command; `_nightly-monitors.yml:80` watchdog `--report-only` | ✔ **সত্যি** |
| ৬ | AI architecture (৭.২) | ২২ provider key-pool, escalating cooldown; কিন্তু failover / context compaction / budget downgrade তিনটাই **default OFF**; hot-path-এ MagicMock নাম-চেক; cognitive_router keyword-ভিত্তিক | ✔ মূলত সত্যি: তিনটা flag-ই default OFF যাচাই করা (`retry_failover.py` FEATURE_FLAG env ছাড়া বন্ধ, `context_compaction.py` একই, `budget_router.py:82` `downgrade_enabled` default false); MagicMock চেক আছে — তবে ফাইলটা `apps/core/brain/model_router.py` (L135, L152, L175), অডিট জায়গায় জায়গায় শুধু `model_router.py` লিখেছে; `cognitive_router.py:46-47` ১৩-keyword list + `and then` regex ✔; provider key ২১টা (অডিট ২২) ≈ | ✔ **সত্যি** (ছোটখাটো সংখ্যা/পথের অস্পষ্টতা ছাড়া) |
| ৭ | MCP ecosystem (৭.৮) | ৫১ মডিউল/~২২৩ tool, দুই transport; core Python client নিজেই 'Mocking official MCP SDK' বলে স্বীকার করে; edge recall raw PostgREST, control-plane RPC hybrid — parity ফাঁক | ✔ হুবহু: `apps/core/mcp_runtime/mcp_client.py:33` `# Mocking official MCP SDK v2 behavior` মন্তব্য আছে; edge `infra/edge-gateway/src/routes/mcpMemory.ts:433` raw `memories?select=content…limit=500`; control-plane `memory.tools.ts`-এ `recall_memories` = RPC `match_memories` (hybrid vector+FTS+recency) | ✔ **সত্যি** |
| ১৫ | FinOps (৮.০) | `finops/guard.py` (২৪১ লাইন) বাস্তব ও প্রতি chat stream-এর আগে enforce করে; policy catalog তারিখযুক্ত; কিন্তু headroom blind spot (GH minutes, Render hours, Supabase egress) | ✔ হুবহু: guard ঠিক ২৪১ লাইন; `stream_chat_sse.py:45` import, `:424` `check()`, `:420` `record()` — wired; `config/free_tier_policy.json:4` `verified_on: 2026-12-03`; `distributed_budget.py:41-43` Redis unavailable হলে "permissive mode" (fail-open) — অডিটের দাবি সত্যি, যদিও একই জায়গায় বাংলা কমেন্ট বলে "fail-open না করে conservative fallback" — কোডের log message-এর সাথে কমেন্টের টানাপোড়েন লক্ষণীয় | ✔ **সত্যি** (অডিট প্রথমে guard "missing" ভেবেছিল, পরে V-7-এ নিজেই সংশোধন করেছে — সেটাও সৎ সিদ্ধান্ত) |
| ১৬ | Agent Governance & HITL (৬.৪) | kill-switch stub (শুধু success return), admin swarm queue ভুয়া + ungated; HITL engine বাস্তব; **MESH-3: submit/claim pre-auth, unauthenticated claim সম্ভব**; **supervisor-এ heartbeat/lease/kill কিছুই নেই** | kill-switch ✔ stub: `api/routes/cloud_mesh.py`-এ `# Integration logic with cloud load balancers or ParallelCloudRouter goes here` কমেন্টসহ শুধু `{"status":"success"…}` return; swarm queue ✔ ভুয়া+ungated: `admin_swarm_queue.py:24` `APIRouter(tags=[…])` কোনো `dependencies=` নেই, `_SWARM_WORKERS` hardcoded; mount `routers.py:528`-এ entry-তে `is_admin` key-ই নেই — আর `register_all_routers()`-এ `deps = [Depends(get_current_user_token)] if is_admin else None`, অর্থাৎ swarm endpoint পুরোপুরি unauthenticated। HITL engine ✔ (`services/hitl/engine.py:23` TTL 86400)। **বাকি দুটো দাবি ভুল — §৫ দেখুন।** | ⚠ **আংশিক** (সবচেয়ে গুরুত্বপূর্ণ দুটো P0 সত্যি, কিন্তু MESH-3 ও supervisor দাবি ভুল) |
| ১৭ | CI/CD efficiency (৬.০) | ci-pr.yml ১৫ job/৯৮ step, প্রতি PR ~৪৫–৭০ মিনিট (অনুমান, blind spot); unified-pipeline lean | ✔ গঠন মেলে: ১৫ job, ~৯৬ step, unified ১১ job/৫৬১ লাইন, মোট workflow ৮,০২৭ লাইন হুবহু। "৪৫–৭০ মিনিট" সংখ্যাটা অডিট নিজেই আনুমানিক বলেছে (billing API 403, মাপা হয়নি) — এটা কোড দিয়ে যাচাই অসম্ভব, live telemetry লাগবে | ✔ গঠন **সত্যি**; মিনিটের সংখ্যা অপ্রমাণিত অনুমান (অডিট স্বীকার করেছে) |
| ১৮ | Frontend UX/a11y (৬.৫) | multi-platform বাস্তব (Web/Tauri/VSCode); i18n parity নিখুঁত; **কিন্তু runtime-এ `html lang` বদলায় না**; jsx-a11y নেই; useChatStore ২,৭৫৭ লাইন monolith; e2e মাত্র ৪ spec | বেশিরভাগ ✔: useChatStore ঠিক ২,৭৫৭ লাইন; `public-mirror/eslint.config.js`-এ শুধু react-hooks plugin, jsx-a11y নেই; e2e ঠিক ৪ spec = ২৬৮ লাইন; mirror-এর unified-pipeline-এ build-web/desktop-windows/android-apk/vscode-vsix job আছে; **কিন্তু `html lang` দাবিটা ভুল — §৫ দেখুন** (`public-mirror/src/App.tsx:277`-এ `document.documentElement.lang = htmlLangFor(appLanguage)`) | ⚠ **আংশিক** (lang দাবি ভুল, বাকি সত্যি) |
| ১৯ | Cross-repo sync (৭.৫) | mirror ১-মুখী pull-only, drift পরিমাপত ১৬ ফাইল (~১ দিন lag) | Mechanism core-এ আছে (`ops/ops/public_mirror_sync.py`, `MIRROR_SCOPE` derive হয় এক source থেকে — docstring-এ "scope drift structurally impossible") ✔; কিন্তু "১৬ ফাইল differ" সংখ্যাটা public রেপোর HEAD-এর সাথে diff করে মাপা — public checkout এখানে নেই, তাই **সংখ্যাটা পুনঃমাপা যায়নি** | ⚠ mechanism সত্যি; drift সংখ্যা যাচাইযোগ্য নয় |
| ২০ | Data Protection & DR (৬.০) | RPO <২ মিনিট / RTO <১৫ মিনিট ঘোষিত, কিন্তু **restore drill জীবনে ০টা**; backup শুধু GH artifact, R2-তে যায় না | ✔ হুবহু: `docs/DISASTER_RECOVERY_RUNBOOK.md` ঠিক ৮১ লাইন, RPO/RTO টেবিল (L14–15), drill log-এ `_এখনো কোনো ড্রিল রেকর্ড হয়নি।_` (L81); `ops-maintenance.yml` db-backup job শুধু `upload-artifact` (retention 30) — R2 push step নেই, `pg_nightly_backup.py`-তেও R2 নেই | ✔ **সত্যি** (P0 restore drill এখনো বাকি) |
| ২১ | Tiny AI Brain (৭.০) | LoRA serving default OFF; deployed brain = ২৭৩ উদাহরণে প্রশিক্ষিত Naive Bayes; SFT corpus ১০০% success (334/0 failure); flywheel-এর write path credential-gated | ✔ হুবহু: `infra/hf-tiny-brain-space/app.py:37` `ENABLE_LORA_STAGE2 = os.getenv("TINY_BRAIN_ENABLE_LORA", "0")…`; `security_intent_training.jsonl` ঠিক ২৭৩ লাইন; `review_report.json`-এ `review_status: pending_owner_review`, `by_outcome: {success: 334}` (failure ০); `failure_traces.jsonl` ফাইলই ০ লাইন (খালি); `services/brain/main.py:138,277` write-token gate, না থাকলে `disabled_not_configured` | ✔ **সত্যি** |

### ক্যাটাগরি ৮–১৪ (বিস্তারিত PDF-তে নেই — শুধু স্কোরবোর্ড + ছড়ানো উল্লেখ)

| # | ক্যাটাগরি (স্কোর) | PDF-তে প্রমাণ আছে? | ছড়ানো দাবি যাচাই করে যা পাওয়া গেল |
|---|---|---|---|
| ৮ | Security (৭.৪) | ❌ নেই | একমাত্র নির্দিষ্ট P0 দাবি: public-এর `security-scan.yml` L10-এ `branches: ain]` typo (V-1) — **core/mirror থেকে যাচাই অসম্ভব; mirror কপিতে `branches: [main]` সঠিক আছে** (`public-mirror/.github/workflows/security-scan.yml:11`)। হয় typo-টা mirror sync-এর পর public-এ এসেছে, নয় অডিট ভুল পড়েছে — public রেপোতে দেখতে হবে। অন্য security প্রমাণগুলো (fail-closed 2FA, tower authz) অন্য ক্যাটাগরিতে বর্ণিত ও সত্যি পাওয়া গেছে। |
| ৯ | Performance (৬.৪) | ❌ নেই | P1 দাবি: "Prometheus histogram + /metrics-এ p95 যোগ করুন" — **অর্ধেক ভুল**: histogram ইতিমধ্যে আছে ও wired (`apps/gateway/metrics_exporter.py:52` `Histogram`, `apps/gateway/service/app.py:567-585` middleware + `/metrics` endpoint)। তবে সরাসরি p95 gauge নেই (PromQL দিয়ে bucket থেকে বের করতে হয়; prometheus_client না থাকলে fallback-এ bucket-ই নেই, শুধু sum/count) — এতটুকু সত্যি। "intelligent_cache completion hot path-এ নেই" — **সত্যি**: grep-এ reference শুধু `intelligent_cache_bridge.py` + `canonical_status.py`-তে, chat completion পথে নেই। |
| ১০ | Testing & QA (৭.৫) | ❌ নেই | Executive Summary-র ratchet সংখ্যা (overall→43, critical→60, important→38) `ops/ci/coverage_policy.yaml`-এর সাথে মেলে ✔; test সংখ্যা (১৬,৩৭২ def / ২,১৪৮ it) অডিটের কাছাকাছি ✔। এর বেশি যাচাইয়ের প্রমাণ PDF-তে নেই। |
| ১১ | System Architecture (৭.০) | ❌ নেই | প্রমাণহীন স্কোর — এই রেপো থেকে আলাদাভাবে খণ্ডন/সমর্থন করার মতো নির্দিষ্ট দাবি PDF-তে দেওয়াই হয়নি। |
| ১২ | Observability (৬.৫) | ❌ নেই | প্রমাণহীন স্কোর। (নিজে দেখা: gateway-এ `/metrics` + OTLP pusher wired আছে — `service/app.py:567` — যা ক্যাটাগরি ৯-এর দাবির অর্ধেককে ভুল প্রমাণ করে।) |
| ১৩ | Maintainability (৬.৫) | ❌ নেই | প্রমাণহীন স্কোর; তবে except-count ২,৮৪৬ (হুবহু সত্যি) এই ক্যাটাগরির পক্ষে একটি প্রমাণ হিসেবে Executive Summary-তে আছে। |
| ১৪ | Code Quality (৫.৫) | ❌ নেই | P1 দাবি: mypy হয় enforce করুন নয় মুছুন, ruff-এ F/I যোগ করুন — **সত্যি**: `apps/core/pyproject.toml:347`-এ mypy config আছে, কিন্তু কোনো workflow-এ mypy চালানো হয় না (grep ০ hit); CI-র ruff শুধু `--select E9,F63,F7,F82` (`ci-pr.yml:67,202`) — F401/I001 জাতীয় নিয়ম gate-এ নেই। এই ক্যাটাগরির ৫.৫ স্কোরের বাকি প্রমাণ PDF-তে নেই। |

---

## ৫. অডিটের ভুল — যেখানে অডিটের দাবি বর্তমান কোডে মিথ্যা বা অতিরঞ্জিত

অডিট বারবার "verify-before-trust" বলে, কিন্তু নিচের ৪ জায়গায় অডিটর নিজেই surface (কমেন্ট/শিম ফাইল/স্থির HTML) দেখে সিদ্ধান্ত নিয়েছেন, আসল কোড খোলেননি — ঠিক V-7-এ finops guard নিয়ে যে ভুল তিনি নিজে ধরে সংশোধন করেছিলেন, একই ধরনের ভুল:

1. **Supervisor-এ heartbeat নেই — ভুল।** অডিট: "`agent_supervisor.py`-তে heartbeat/lease/kill কিছুই নেই — leaseless"। বাস্তব: আসল ফাইল `apps/core/agents/runtime/agent_supervisor.py`-এ heartbeat ticker আছে (L246–263, ব্যাকগ্রাউন্ডে নিয়মিত `last_heartbeat` refresh) এবং dead-agent detection আছে (L388–412, heartbeat না এলে alert)। অডিট খুলেছে `apps/core/agent_supervisor.py` — যেটা মাত্র ৬ লাইনের import-alias শিম। **তবে আংশিক সত্যি:** ওই ফাইলে lease/kill শব্দ নেই — heartbeat আছে, lease নেই। অডিটের "কিছুই নেই" কথাটা ভুল; "lease-pattern নেই" বললে ঠিক হতো।
2. **MESH-3 pre-auth / unauthenticated claim সম্ভব — বর্তমান কোডে ভুল।** অডিট `mesh_tasks.py:127`-এর কমেন্ট ("pre-auth — task submit/claim প্রথম কল হতে পারে") পড়ে সিদ্ধান্ত নিয়েছে। কিন্তু একই ফাইলে router-এ `dependencies=[Depends(_verify_mesh_task_auth)]` আছে; `_verify_mesh_task_auth` fail-closed: token configure না করা থাকলে **500**, ভুল/অনুপস্থিত token হলে **401**; test bypass শুধু `ALLOW_TEST_AUTH_BYPASS` + `ENV=dev/test/local` দুটোই থাকলে (L41–47)। অর্থাৎ কমেন্টটা বিভ্রান্তিকর রয়ে গেছে, কিন্তু কোড unauthenticated claim বন্ধ করে রেখেছে। অডিটের P1 "MESH-3 বন্ধ করুন" কার্যত ইতিমধ্যে করা — শুধু কমেন্ট পরিষ্কার করা বাকি।
3. **Locale switch-এ runtime `html lang` বদলায় না — ভুল।** অডিট শুধু `index.html`-এর স্থির `lang="en"` দেখেছে। বাস্তব: `public-mirror/src/App.tsx:277`-এ `document.documentElement.lang = htmlLangFor(appLanguage)` (useEffect-এ, language বদলালে চলে), একই কাজ `useCustomerStore.ts`-এও আছে (L199, L688, L731) এবং test-এ assert-ও আছে (`useAppPreferencesStore.test.ts:110-113`)। অডিটের P2 সুপারিশের অর্ধেক (lang update) ইতিমধ্যে বাস্তবায়িত; শুধু CI-check যোগ করা বাকি থাকতে পারে।
4. **"Prometheus histogram যোগ করুন" (ক্যাটাগরি ৯, P1) — অর্ধেক ভুল/পুরনো।** Gateway-তে histogram ইতিমধ্যে আছে ও production পথে wired (`metrics_exporter.py` #1934, middleware `service/app.py:567-585`, `/metrics` endpoint, OTLP pusher)। যা সত্যি নেই তা হলো সরাসরি p95 লেবেলের gauge — এবং prometheus_client অনুপস্থিত থাকলে fallback মোডে percentile হিসাব করাই যায় না (sum/count ছাড়া কিছুই নেই)। সঠিক সুপারিশ হওয়া উচিত ছিল: "p95 query/gauge যোগ করুন, fallback-কেও bucketful করুন"।

**ক্রেডিট:** V-7-এ অডিটর নিজের finops guard ভুল ধরে সংশোধন করেছেন এবং সেটা স্বচ্ছভাবে রিপোর্টে লিখেছেন — আমাদের যাচাইয়ে সেটা সঠিক প্রমাণিত হয়েছে (২৪১ লাইন, `stream_chat_sse.py`-তে wired)। পদ্ধতিটা ভালো; সমস্যা হলো একই পদ্ধতি সব জায়গায় প্রয়োগ হয়নি।

---

## ৬. P0 চারটার বর্তমান অবস্থা (সিদ্ধান্ত নেওয়ার জন্য)

| P0 কাজ | এখন কোডে অবস্থা | করণীয় |
|---|---|---|
| public `security-scan.yml` trigger typo fix (`ain]` → `[main]`) | **এই রেপোতে প্রমাণ নেই**: `public-mirror/` কপিতে `branches: [main]` সঠিক। Public রেপোতে সরাসরি চেক করে fix করতে হবে (এক লাইন)। | Public রেপোতে যাচাই → প্রয়োজনে fix |
| kill-switch বাস্তব বাস্তবায়ন | ❌ **এখনো stub** — `cloud_mesh.py`-এ শুধু log + success return, কোনো traffic/flag পরিবর্তন নেই। তবে gateway-তে আসল kill-switch pattern আছে: `SUPREMEAI_AUTO_TOOLS=0` (`apps/gateway/service/chat_tool_loop.py:175`) — অডিটের পরামর্শমতো সেটাই persistent flag হিসেবে পুনর্ব্যবহারযোগ্য। | **এখনই করা দরকার (P0 সত্যি)** |
| admin_swarm_queue-এ admin gate / honest retirement | ❌ **এখনো ungated + ভুয়া ডেটা** — router-এ কোনো dependency নেই, mount entry-তে `is_admin` নেই (ফলে `register_all_routers` কোনো auth dependency-ই দেয় না), `_SWARM_WORKERS` hardcoded। | **এখনই করা দরকার (P0 সত্যি)** — `dependencies=[Depends(get_current_admin)]` যোগ বা endpoint retire |
| একটা restore drill execute + log-এ প্রমাণ | ❌ **এখনো ০টা** — runbook-এর drill log এখনো খালি; preflight/template (`ops/backup/drill_preflight.py`) আগের মতোই তৈরি। | **এখনই করা দরকার (P0 সত্যি)** — এটা execution debt, কোডের কাজ নয় |

---

## ৭. কোন দাবিগুলো এই রেপো থেকে যাচাই করা যায়নি (সতর্কতা)

নিচের দাবিগুলো মিথ্যা বলছি না — শুধু এই checkout-এ (core রেপো + mirror কপি) তাদের প্রমাণ/খণ্ডন করা অসম্ভব, কারণ উৎসই এখানে নেই:

- V-1: public রেপোর `security-scan.yml`-এ `branches: ain]` typo (mirror কপি সঠিক)।
- Public `auto-release-tag.yml`-এর hardcoded `v2.5.4` fallback (ফাইলটা core/mirror কোথাও নেই)।
- Public workflow সংখ্যা ১২ (mirror scope-এ আছে ৮টা)।
- Mirror drift "১৬ ফাইল differ / ~১ দিন lag" (public HEAD `00d11b5b` এখানে নেই)।
- প্রতি PR CI খরচ "~৪৫–৭০ মিনিট" (অডিট নিজেই অনুমান বলেছে; live billing telemetry লাগবে)।
- Live সার্ভিসের অবস্থা: Render-এ আসল deployed SHA কোনটা, Supabase PITR সত্যিই enabled কিনা, আসল replica সংখ্যা — এসব কোড-রেপোতে নেই, live probe / dashboard দিয়ে যাচাই করতে হবে।

---

## ৮. উপসংহার — বাংলায় সহজ সিদ্ধান্ত

1. **অডিটটা মূলত নির্ভরযোগ্য এবং আমাদের বর্তমান কোডের সাথে মেলে** — সংখ্যাগত প্রমাণ (৮,০২৭ / ২,৮৪৬ / ২৪১ / ২,৭৫৭ / ২,১৪৮ / ১,৫৪৭) একাধিক জায়গায় হুবহু মিলেছে, যা প্রমাণ করে অডিট আসল কোড থেকেই লেখা, কল্পনা থেকে নয়।
2. **কিন্তু "পূর্ণাঙ্গ" দাবিতে ঘাটতি আছে:** ক্যাটাগরি ৮–১৪-এর বিস্তারিত PDF-তে নেই (শুধু স্কোর), আর ৪টা জায়গায় অডিটের দাবি কোডে ভুল (supervisor heartbeat, MESH-3 auth, html lang, histogram) — অডিটর কমেন্ট/শিম দেখে সিদ্ধান্ত নিয়েছেন আসল ফাইল না খুলে।
3. **P0-এর ৩টা (kill-switch, swarm-queue gate, restore drill) এখনো পূর্ণ সত্যতা নিয়ে টিকে আছে** — এগুলো আগে করা উচিত; security-scan typo-টা public রেপোতে চেক করে নিলেই পরিষ্কার হবে।
4. **P1-এর মধ্যে যেগুলো কোডে সত্যি পাওয়া গেছে:** failover/context/budget default-OFF (তিনটাই), distributed rate limiter default-OFF, R2 backup নেই, automated restore-verify নেই, mypy CI-তে নেই, ruff শুধু fatal select, intelligent_cache hot-path-এ নেই, LoRA default off, failure-corpus খালি। এগুলো করা যায় — তবে করার আগে প্রতিটা ফাইল আরেকবার দেখে নেওয়া ভালো (এই রিপোর্টের §৪-এ লাইন নম্বরসহ প্রমাণ দেওয়া আছে)।
5. **সুপারিশ:** অডিটরকে ক্যাটাগরি ৮–১৪-এর বিস্তারিত বডি চেয়ে (বা নতুন অডিট চালিয়ে) স্কোরগুলোর প্রমাণ নেওয়া হোক; আর ভবিষ্যৎ অডিটে "alias/shim ফাইল" ও "বিভ্রান্তিকর কমেন্ট" দেখলে আসল implementation খোলার নিয়মটা §৫-এর ৪টা ভুল থেকে শেখা হোক।

---

*এই তুলনা রিপোর্টটি কোড-ভিত্তিক যাচাইয়ের উপর লেখা (HEAD `b245775`)। লাইভ production state (Render/Supabase-এর বর্তমান deployed অবস্থা, PITR enabled কিনা, CI minutes) এই রিপোর্টে অন্তর্ভুক্ত নয় — সেগুলো live probe ছাড়া প্রমাণ করা যায় না।*

---

## ৯. P0 ফিক্সের বাস্তবায়ন অবস্থা (২০২৬-১২-২৯, এই branch-এ করা কাজ)

অডিটের P0 চারটার মধ্যে এই রেপোতে যেগুলো করা সম্ভব, সেগুলো বাস্তবায়ন করা হয়েছে:

| P0 কাজ | করা হয়েছে | কীভাবে / কোথায় |
|---|---|---|
| kill-switch stub বাস্তব বাস্তবায়ন | ✔ করা হয়েছে | নতুন persistent store `apps/core/brain/cloud_kill_switch.py` (Upstash/Redis backend থাকলে restart-proof, TTL ছাড়া; না থাকলে in-process + `persisted:false` সৎ লেবেল; env seed `SUPREMEAI_KILLED_NODES`)। `ParallelCloudRouter` killed provider বাছাই থেকে বাদ দেয় (effective weight 0), health-check তাকে জাগাতে পারে না, সব provider killed হলে চুপিচুপি fallback না করে সৎ `RuntimeError`। Core chat entry (`stream_chat_sse._enforce_kill_switch`, দুই endpoint-এই) global kill / DEFCON 1-এ 503 দেয়। `cloud_mesh.py` নতুন করে লেখা: kill / restore / status endpoint, DEFCON level সত্যিই store হয় (1 = maintenance, chat 503), purge-cache আসল `invalidate()` করে সংখ্যা ফেরত দেয় (ব্যর্থ হলে 503), rotate-keys key-pool cooldown মুছে cursor reset করে (`registry.py`-তে নতুন `reset_provider_cooldowns`; সিক্রেট বদলায় না — response-এ স্পষ্ট লেখা)। |
| admin_swarm_queue-এ admin gate + সৎ লেবেল | ✔ করা হয়েছে | Router-এ `dependencies=[Depends(get_current_admin)]`, registry mount-এ `is_admin: True` (`routers.py`) — আগে দুটোর কোনোটাই ছিল না, তাই পুরোপুরি unauthenticated ছিল। ভুয়া ডেটা মুছে ফেলার বদলে অডিটের অনুমোদিত দ্বিতীয় পথ: প্রতিটা response-এ `simulated: true` + `data_source: "hardcoded_demo"` + বাংলা notice; মডিউল docstring-এর মিথ্যা "আসল… সরবরাহ করে" দাবি সৎ বিজ্ঞাপন দিয়ে বদলানো। আসল supervisor/presence/mesh state এই endpoint-এ wired করা হয়নি — সেটা ভবিষ্যৎ কাজ, লেবেলে সেটা বলা আছে। |
| restore drill execute + প্রমাণ | ⚠ Automation করা হয়েছে, manual prod drill এখনো বাকি | `drill_preflight.py --check` চালিয়ে PASS নিশ্চিত করা হয়েছে। নতুন `ops/backup/restore_verify.py`: encrypted nightly dump decrypt করে ephemeral Postgres-এ restore করে টেবিল মেপে evidence JSON লেখে; safety guard production DSN-কে decrypt-এর আগেই refuse করে (exit 2)। Nightly workflow-এ `db-restore-verify` job যোগ করা হয়েছে (`ops-maintenance.yml`, একই run-এর `db-backup` artifact → CI Postgres service → evidence artifact + failure alert)। **সৎ সীমা:** আসল production restore drill (Infisical secret + আসল artifact দিয়ে) এই sandbox থেকে করা যায়নি — সেটা owner-এর execution বাকি; automated nightly drill merge-এর পর থেকে প্রতিদিন চলবে। Runbook-এর drill log-এ ভুয়া entry যোগ করা হয়নি। |
| public `security-scan.yml` typo fix | ❓ এই রেপোতে অসম্ভব/অপ্রয়োজনীয় | `public-mirror/` কপিতে `branches: [main]` সঠিক আছে। Typo থাকলে সেটা public রেপোতে fix করতে হবে — core রেপো থেকে সেটা করা যায় না। |

**যাচাই (এই sandbox-এ চালানো):** নতুন/আপডেট টেস্ট `tests/test_cloud_kill_switch.py` (১৫), `tests/test_admin_swarm_queue.py` (৪, unauthenticated + simulated assert সহ), `tests/test_restore_verify_guard.py` (১৫, parametrize সহ) — combined run-এ `test_stream_terminal_failures.py` সহ **৪৪ passed** (standalone-ও pass; একবার apps/core conftest-এর import-time test-auth-bypass লিক ধরা পড়েছিল, টেস্টে settings patch করে ঠিক করা হয়েছে)। `tests/ci/test_nightly_ops_split.py` ২৮ passed, workflow validity guard OK (৩২ ফাইল), CI-select ruff (E9,F63,F7,F82) সব changed ফাইলে pass, drill preflight PASS। Multicloud-এর router assertions সরাসরি চালিয়ে pass; তবে full `test_multicloud.py` (পুরো `core.app` import করে) এই হালকা venv-এ ভারী dependency (asyncpg ইত্যাদি) না থাকায় collection-এই থেমেছে — আমার পরিবর্তনের সাথে সম্পর্কহীন, CI-তে lockfile deps সহ চলবে বলে আশা করা যায়, কিন্তু এখানে প্রমাণিত বলে দাবি করছি না।

**এখনো বাকি (এই কাজের বাইরে):** (১) manual production restore drill — owner, Infisical secret সহ; (২) public রেপোতে security-scan typo যাচাই/fix; (৩) merge + deploy-এর পর live-এ kill-switch persistence (Upstash backend) যাচাই; (৪) ক্যাটাগরি ৮–১৪-এর বিস্তারিত প্রমাণ অডিটরের কাছ থেকে নেওয়া। P1-এর বাকি আইটেমগুলো (failover/context/budget default-ON, distributed limiter default-ON, R2 backup push, MCP core client SDK, mypy/ruff নীতি, jsx-a11y, flywheel failure schedule) এই ধাপে করা হয়নি — প্রতিটার নিজের ঝুঁকি/আলোচনা আছে, এক PR-এ সব ঢোকানো হয়নি।
