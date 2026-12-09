# Maintainability Plan — verified review & execution order (2026-12-07)

**Status:** Batch 1 + Batch 2 **implemented locally** (not pushed); Batch 3–5 proposal, awaiting owner verdict
**Scope:** `Supremeai-bd/supremeai` (+ existing public-mirror contract)
**Inputs:** maintainability report + bloat/mirror-overlap report (both 2026-12-07) + local measurement
**Measurement base:** `d2541d7` (current `origin/main`) + this branch's working tree, `public-mirror/` included

---

## ০. সারমর্ম (বাংলায়)

দুটি রিপোর্টের **দিক সঠিক, কিছু তথ্য বাসি বা ভুল**। মাপার পর চিত্রটা বদলে যায়:

> **আসল সমস্যা "বড় ফাইল" বা "মিরর বড়" নয় —**
> **যে গার্ড, র্যাচেট আর মিরর-অটোমেশন ইতিমধ্যে লেখা আছে, সেগুলো হয় কেউ চালায় না, নয়তো ভাঙা অবস্থাতেও সবুজ দেখায়।**

মাপা প্রমাণ (সবগুলো নিচে বিস্তারিত):

1. `.importlinter` কনফিগ আছে, কিন্তু `lint-imports` **শূন্য** জায়গায় চলে → প্রথম চালাতেই **১টি contract BROKEN**।
2. `mirror_drift_guard.py` **৩টি আসল drift** পায় আর **exit 0** দেয় → PR-তে কখনো fail করে না।
3. `line_budget_guard.py` মাত্র **২টি** ফাইল বাজেট করে — দুটোই hotspot নয়; ৫টি আসল hotspot (২,০০০–৫,০১৯ লাইন) unbudgeted; `--check` কোথাও wired নয়।
4. `full-suite-baseline.json`-এ **১৭১টি known-red** টেস্ট → "সব টেস্ট পাস" এখন সত্য নয়।

তাই **প্রথম ব্যাচ = ৩টি ছোট, প্রমাণিত fix; refactoring তার পরে।**

---

## ১. প্রথম রিপোর্ট (maintainability) — যা মিলেছে, যা মেলেনি

| দাবি | রায় | মাপা প্রমাণ (`d2541d7`-এ পুনরায় মাপা) |
|---|---|---|
| বড় মডিউলগুলো আসল hotspot | ✅ | `continuous_agent_loop.py` 5,019 · `app.py` **4,864** · `config_classification.py` **3,342** · `frontend_compat.py` **2,278** · `guardian` **2,043** · `bridge.tools.ts` 2,215 |
| `_execute_chat_completion()` একাই বিশাল | ✅ | **১,০১৩ লাইন** (আমার মাপা; পরের রিপোর্টে ভুল করে ১,০৮৯ লেখা) |
| `config_classification.py` আসলে data | ✅ | ৩,৩২১ লাইনে মাত্র **৬টি** top-level definition → registry |
| Core root module 161-এ ratchet | ✅ | হুবহু **১৬১**; `CEILING=161`, দুই দিকেই enforce |
| নতুন audit framework/registry বানিয়ো না | ✅ **জোরালো সমর্থন** | `mirror_registry.json`, `run_all_guards.py`, `coverage_policy.yaml`, guardian baseline — সব আছে |
| "১১২ unreachable / 94.2%" | ⚠️ বাসি | আজ **১১৪ / 94.1%** (`#1857`-এ সরেছে) |
| "circular detection **নেই**" | ⚠️ আধা-সত্য | guardian-এ নেই **ঠিক**, কিন্তু cycle আগেই **filed**: `#892` (৬টি), `#1546`, `#1102` — greenfield নয় |
| "৬টি cycle" (`#892`) | ❌ ভুল | guardian-এর নিজের graph-এ Tarjan চালিয়ে পেলাম **১৬টি SCC, ১১৪টি মডিউল** — backlog ৩× বাসি (আমার আগের standalone scan ছিল ১৩/৯১; সেটা `dispatch`/`string` edge দেখত না) |
| ".importlinter boundary enforce করে" | ❌ ভুল | `lint-imports` **০** workflow, **০** roster entry-তে। প্রথম রান: **2 kept, 1 BROKEN** → এখন **৪টি contract, ৪ KEPT** |
| "public frontend hotspot ভাঙো" | ❌ scope ভুল | ওই ফাইলগুলো `supremeai-public`-এ, এই repo-তে নেই |
| "৩০টি layer violation (core→gateway)" | ❌ ভুল | production violation **০**। `from gateway`/`import gateway` grep (test বাদে) = **০**; "violation"গুলো `core.llm.llm_gateway` substring-এর ফল |
| "coverage 60.72/80.99/62.79" | ⚠️ ভুল সংখ্যা | gate enforce করে **43 / 60 / 38**; `release:` bar commented-out |

---

## ২. দ্বিতীয় রিপোর্ট (bloat + mirror) — যা মিলেছে, যা মেলেনি

### ২.১ যা হুবহু মিলেছে ✅

| মেট্রিক | রিপোর্ট | আমার মাপা |
|---|---|---|
| কোড ফাইল (mirror বাদে) | 3,672 | **3,686** |
| মোট লাইন | 783,492 | **782,086** |
| গড় ফাইল | 213.4 | **212.2** |
| ≥500 লাইন | 321 | **321** ✅ |
| ≥1,000 লাইন | 61 | **61** ✅ |
| ≥80L Python ফাংশন | 575 | **578** |
| ≥150L Python ফাংশন | 100 | **101** |
| `bridge.tools.ts` | 2,215 | **2,215** ✅ |
| `build_knowledge_cards()` | 1,680 | **1,680** ✅ |
| `AGENTS.md` diff limit | 1,00,000 char (~2,500 লাইন) | সত্যিই লেখা আছে (L50) |
| `src/server` 89–92 ফাইল | 89 | **92** |
| `functions/` | 79 ফাইল | **79** ✅ |
| `public-mirror` ওজন | 14.52 MB / 1,191 ফাইল | **14 MB / 1,182** |
| `package-lock.json` মিররে আছে | — | **527 KB** 👈 প্রমাণ |

### ২.২ যা ভুল বা অতিরঞ্জিত ❌

| দাবি | বাস্তব | কেন গুরুত্বপূর্ণ |
|---|---|---|
| "repo-র **২৭%** জায়গা নষ্ট" | 63 MB working-tree-এর 22%, কিন্তু **tracked bytes-এর 53%** (11.3 MB / 21.3 MB) | সংখ্যাটা কম নয়, **বেশি** — তবে ভিত্তিটা বলে দেওয়া দরকার |
| "`app.py` 4,767L, `_execute_chat_completion` 1,089L" | **4,452 / 1,013** |নিজের দেওয়া সংখ্যাই বদলে গেছে; snapshot বাসি |
| "`src/assets` 1.09 MB PNG/JPG (LFS pointer ঝামেলা)" | **44 KB** | বড় binary আসলে `src-tauri/icons/icon.icns` (705 KB) + `package-lock.json` (527 KB) |
| "প্রতি সপ্তাহে LFS pointer সমস্যা" | মিররে PNG/JPG/ICNS = **৬৪টি, ০.৭ MB** | LFS **আসল** সমস্যা, কিন্তু কারণ `.gitattributes`-এর `*.png`/`*.jpg` rule মিরর asset-কেও ধরে — scope বাড়ালে সমাধান, কিন্তু সমস্যাটা ২.৪ MB `src-tauri`-তে, `src/assets`-এ নয় |
| "`<150 ফাইল / <1 MB`-এ নামবে" | allowlist (`packages/contracts` + `src/contracts` + `knowledge-share`) = **১০০ ফাইল / ৫১২ KB** | সংখ্যাটা অর্জনযোগ্য — তবে scope বাড়ালে |
| "`src/assets`, `public/`, `e2e/` বাদ দিলে ~১৩.৫ MB সাশ্রয়" | ওগুলো加起来 মাত্র **১৩৪ KB** | **সবচেয়ে বড় ভুল।** আসল ওজন: `src/components` **4.1 MB**, `src-tauri` **1.7 MB**, `scripts` **532 KB**, `package-lock` **527 KB**। ওই তিনটা বাদ দিলে সাশ্রয় **~০.১ MB** |
| "`core-intake/` → auto-merge + delete" | মিরর একমুখী **বাইট-কপি**; committed `core-intake` পরের pull-এ মুছে যাবে | ভাঙা design — আগে sync scope-এ ওই path বাদ দিতে হবে |
| "`smart-pr-guard.mjs`-এ boundary detector" | ফাইলটা **public repo-তে** (মিররে আছে), কাজ করতে হবে **সেখানে** | monorepo-এ লিখলে পরের sync-এ overwrite হবে |

### ২.৩ তিনটি গুরুত্বপূর্ণ counter-risk (রিপোর্টে নেই)

1. **মিরর = cross-repo duplicate শনাক্তকরণের একমাত্র উপায়।** `tests/test_cross_repo_duplicates.py` বাস্তব `supremeai-public`-এর সাথে `.ts`/`.tsx` তুলনা করে। mirror-এ **`src/**` আছে বলেই** `functions/_lib/a.ts`-এর মতো কপি ধরা পড়ে। `src/**` বাদ দিলে **ওই gate অন্ধ হয়ে যাবে**।
2. **`--allow-mass-delete` লাগবে।** `public_mirror_sync.py:127` — destination-এর >৫০% মুছতে চাইলে থামে। ১,১৮২ → ~১০০ ফাইল মানে **৯১% delete** → scope-change **প্রথম push-এ থেমে যাবে**। এটা ভালো safety rail, কিন্তু migrate করার সময় সচেতনভাবে handle করতে হবে।
3. **একই সাথে narrow + strict করা যাবে না।** `mirror_drift_guard --strict` যোগ করা আর scope ছোট করা **পৃথক PR** হতে হবে, নাহলে ৯০০+ ফাইলের "delete" আর ৩টি আসল drift একসাথে এলিয়ে যাবে।

---

## ৩. দ্বিতীয় রিপোর্টের anti-bloat প্রস্তাব — খুঁটিয়ে দেখা

| প্রস্তাব | রায় | কারণ / সমন্বয় |
|---|---|---|
| **New File Cap >300L → FAIL** | ✅ করো | সহজ, deterministic। তবে **migration** এর বাইরে রাখো |
| **New/modified function >60L → FAIL** | ⚠️ শুধু **modified**-এ | নতুন ফাইলে ঠিক আছে। কিন্তু ৫৭৮টি বিদ্যমান ≥80L ফাংশন — "modified" মানে ওগুলো ছুঁলেই fail। এটা ratchet, এককালীন cleanup নয়। **60L খুব কড়া**; ৮০-১০০L দিয়ে শুরু করো, নাহলে লোকজন guard bypass করতে শিখবে |
| **≥500L ফাইলে shrink-only ratchet** | ✅ **সেরা প্রস্তাব** | ৩২১টি ফাইল freeze, net growth নিষিদ্ধ। এটাই "১০ লাইনের কাজ ১০০ লাইন" ঠেকানোর আসল lever |
| **PR Net-LOC cap (+300 / bugfix +150)** | ⚠️ সাবধান | `#1834` নিজেই ছিল +1,042। একটা security fix-এ ১,০০০ লাইন লাগতে পারে। cap দরকার, কিন্তু **label-gated** (auto-reject নয়) — রিপোর্ট নিজেও `size:large-approved` বলে, সেটাই ঠিক |
| **`AGENTS.md` Conciseness Law** | ✅ | তবে মনে রাখো: **`AGENTS.md` generate হয়** `rules.yml` থেকে — হাতে লিখলে guard fail করবে। `generate_agents_md.py`-এর SSOT-এ বদলাতে হবে |
| **AI verifier-এ "৫০% কম লাইনে সম্ভব?" চেক** | ⚠️ LLM gate | গতবার-ই "sprawling layers"-এর মতো অস্পষ্ট মানদণ্ডে calibration ভেঙেছিল (`PROMPT_VERSION 2026-12-03.v2`)। **deterministic guard আগে, LLM পরে** — noisier-than-signal হয়ে যাবে |
| **Top-5 monolithic cleanup** | ⚠️ তালিকা ভুল | নিচে ২.৪ দেখো |

### ২.৪ যে "মনোলিথ" আসলে ভাঙা উচিত নয়

মাপা সবচেয়ে বড় ফাংশনগুলোর প্রথম তিনটি:

| ফাংশন | লাইন | আসলে কী | রায় |
|---|---|---|---|
| `k1l2m3n4o5p6…upgrade()` | 1,869 | Alembic migration | ❌ **ছোঁবে না** — historical, immutable |
| `cfe7c95dbee2…downgrade()` | 1,736 | Alembic migration | ❌ **ছোঁবে না** |
| `build_knowledge_cards()` | 1,680 | **১,৬৮৩টি string constant**, ৯৩৬ keyword arg → pure data | ❌ **ছোঁবে না** — ভাঙলে শুধু churn |
| `_execute_chat_completion()` | 1,013 | আসল orchestration | ✅ **প্রথম target** |
| `create_app()` | 894 | app composition | ⚠️ পরে, seam কঠিন |

অর্থাৎ "≥150L: ১০০টি ফাংশন" — এর একটা বড় অংশ **data বা migration**। Ratchet চালু করো, কিন্তু **cleanup list** হাতে বাছতে হবে। Migration-গুলো ratchet থেকে বাদ দাও, নাহলে rewrite করা migration লাল হবে।

---

## ৪. প্রস্তাবিত প্ল্যান — ৫টি ব্যাচ, প্রমাণ-গেটেড

ক্রম: **(risk removed) ÷ (lines changed)** — প্রতিটা ব্যাচ সবুজ হয়ে গেলেই পরেরটা।

### Batch 1 — যেসব গার্ড ইতিমধ্যে জানে, সেগুলোকে বলতে বাধ্য করো · P0 · ~১ দিন · **আগে এটা**

| # | কাজ | ঠিক কী করবেন |
|---|---|---|
| 1.1 | **`lint-imports` wired** | `requirements-dev.txt` install + `lint-imports` যোগ করো `run_all_guards.py`-এর real roster-এ (শুধু self-test নয়)। |
| 1.2 | **১টি broken contract সমাধান** | প্রমাণিত: production core **পরিষ্কার**। একমাত্র break = `core/tests/test_audit_regressions.py → gateway/tests/api/_route_introspection` (একটা test fixture)। fix = ওই exact pair-এর জন্য `ignore_imports` + কারণ। **আমি পরীক্ষা করে দেখেছি: ৩/৩ KEPT হয়।** contract প্রশস্ত করো না। |
| 1.3 | **৩টি নতুন contract** (শুধু যা আজই পাস করে) | `browser → core` (approved policy only); `infrastructure/mcp-control-plane` → core internals নিষিদ্ধ (আলাদা package, তাই stay that way)। সবুজ অবস্থায় land করবে বলে gate কখনো লাল থেকে শুরু হবে না। |
| 1.4 | **mirror drift = আসল gate** | `mirror_drift_guard.py --strict` + `run_all_guards.py`-এ যোগ। তারপর ৩টি drift fix করো বা `mirror_registry.json`-এ কারণসহ declare করো। **যে drift মেনে নিচ্ছ, সেটা ঘোষিত হতে হবে — শুধু ছাপা-উপেক্ষিত নয়।** |
| 1.5 | **৫টি আসল hotspot-এ shrink-only বাজেট** | `line_budget_guard.BUDGETS`-এ বর্তমান লাইন-সংখ্যায় ৫টি ফাইল, এবং `--check` (self-test নয়) roster-এ। এতে growth fail করবে, ছোট করা সম্ভব হবে। |

**Acceptance:** `lint-imports` সবুজ (৩/৩, ignore তালিকাভুক্ত) · `mirror_drift_guard --strict` exit 0, undeclared drift ০ · `line_budget_guard --check` exit 0, আর কোনো hotspot-এ +১ লাইন লিখলেই fail।

### Batch 2 — Cycle: guardian-এর ভেতরে মাপো, তারপর freeze · P0 · ~২–৩ দিন

`architecture_gap_guardian.py` already builds the graph (`1940 modules / 5248 edges`) — Tarjan ~৬০ লাইন, নতুন parser লাগবে না। `docs/generated/architecture_gap_map.json`-এ `cycles` key (নতুন registry ফাইল নয়), baseline `scripts/ops/architecture_gap_baseline.json`-এ যা আগেই আছে। `#892`-এর "৬" → মাপা **১৩**-এ সংশোধন; `#1546` re-scope (production violation ০ পাওয়া গেছে)।

### Batch 3 — Mirror: drift ঠিক করো, তারপর **আলাদা PR-তে** scope ছোট করো · P0 · ~২ দিন

- **3a (আগে):** ৩টি drift settle করো + `mirror_registry.json`-এ cross-repo pair classification (`intentional`/`lagging`/`unexplained`) সহ paired-SHA লিপিবদ্ধ করো। `unexplained` = fail।
- **3b (পরে, আলাদা PR):** `public_mirror_sync.py`-এ `MIRROR_SCOPE` allowlist। **অবশ্যই:** `src/**` পুরো বাদ দিলে cross-repo duplicate guard অন্ধ হবে — তাই হয় `src/**` রাখো, নয়তো ওই guard-কে live clone-এ সরাও। `--allow-mass-delete` লাগবে (৯১% delete)। `.gitattributes`-এ `public-mirror/**` exempt করো যাতে LFS pointer সমস্যা সত্যিই শেষ হয়।
- **3c:** one-way core-intake — **`supremeai-public`-এ** করতে হবে (monorepo-এ নয়), এবং `core-intake/` path sync scope-এর বাইরে রাখতে হবে, নাহলে নিজের delete-loop তৈরি হবে।

### Batch 4 — Anti-bloat guard, বাস্তবসম্মত থ্রেশহোল্ডে · P1 · ~২ দিন

Report-এর প্রস্তাব নিম্নরূপে সমন্বয়:
1. **New file > 300L** → fail (**migration বাদ**)
2. **Source-এ নতুন function > 80L** → fail (**60L নয়** — ৫৭৮টি বিদ্যমান ফাংশনে 60L দিলে সবাই bypass শিখবে)। **Migration function বাদ।**
3. **≥500L ফাইলে shrink-only ratchet** (৩২১টি) → `+added ≤ -deleted`। **এটাই প্রধান lever।**
4. **PR net-LOC** → label-gated (`size:large-approved`), hard-fail নয়
5. **Conciseness Law** → `rules.yml`-এর SSOT-এ, `AGENTS.md`-এ নয়
6. ✅ `ai_semantic_pr_verifier`-এ `duplication`/`dead-code` rule **আগেই আছে** — নতুন LLM চেক যোগ করার দরকার নেই

### Batch 5 — Hotspot extraction (Batch 1–4 সবুজ হলে) · P1

শুধু **প্রমাণিত আসল** তিনটি: `_execute_chat_completion()` (1,013L → `gateway/service/chat_completion.py`, `app_module._execute_chat_completion` alias রেখে — `test_capability_relay.py` ওটা patch করে); তারপর `continuous_agent_loop.py` (public CLI + JSON schema contract — facade বাধ্যতামূলক); তারপর `bridge.tools.ts` (2,215L)। Migrations ও `build_knowledge_cards()` **ছোঁবে না**।

---

## ৫. মাপা cycle ইনভেন্টরি (Batch 2 baseline)

> ⚠️ **সংশোধন:** নিচের ১৩/৯১ সংখ্যাটা আমার প্রথম standalone Python-parse থেকে এসেছিল, যেটা `dispatch`/`string` edge দেখত না। **authoritative সংখ্যা guardian-এর নিজের graph-এ ১৬ component / ১১৪ module** — §৯.৩ দেখো। তালিকাটা তবুও দরকারি, কারণ ধরনগুলো একই।

Tarjan SCC over `core, gateway, browser, scripts, skills` — 2,815 মডিউল, 5,764 edge → **১৩টি SCC, ৯১টি মডিউল** (standalone estimate)।

| # | আকার | সদস্য (হেড) | ধরন |
|---|---|---|---|
| 1 | **20** | `core.api.routes.admin_dashboard.*` (১৮ endpoint + package `__init__`) | যান্ত্রিক: endpoints করে `from . import router`, `__init__` করে সব endpoint import। **একটা `_router.py` extraction-এ ভাঙবে** |
| 2 | **16** | `core.api.dependencies`, `core.factory`, `core.services.living_engine`, `core.skill_manager` | Service-locator/DI জট — কঠিন |
| 3 | **14** | `core.api.routes.browser._*` | #১-এর মতোই যান্ত্রিক |
| 4 | **11** | `core.config`, `core.monitoring.logging`, `core.security.secret_vault` | Infra-kernel — সম্ভবত intentional; declared exception-এর প্রার্থী |
| 5–13 | 5,5,4,4,3,3,2,2,2 | `core.app/*`, telegram cluster, `gateway`/`frontend_compat`, `run_all_guards`/`run_guards` | #৮ আসল গন্ধ: ৯-লাইনের re-export ২,২৭৫-লাইন মডিউলের সাথে cycle বানাচ্ছে |

**#১ ও #৩ একই যান্ত্রিক প্যাটার্ন** — repo-র সবচেয়ে সস্তা ও সবচেয়ে দামি refactor। ৫,০১৯-লাইন স্ক্রিপ্টের চেয়ে অনেক আগে।

---

## ৬. মেট্রিক্স — সৎ baseline

| KPI | দ্বিতীয় রিপোর্ট | **এখন মাপা** | Target |
|---|---|---|---|
| Unreachable modules | ১১২ unclassified | **১১৪** | ০ *unclassified* (০ total নয়) |
| New dependency cycles | detection absent | **১৬ বিদ্যমান / ১১৪ মডিউল**; detection **এখন live**, baseline frozen | ০ নতুন, ০ growing ✅ **Batch 2 সম্পন্ন** |
| Enforced boundary contracts | ধরে নেওয়া enforced | **৪ enforced, ৪ KEPT** (roster-এ wired) | ✅ **Batch 1 সম্পন্ন** |
| Undeclared mirror drift | recheck দরকার | **০ drift, `--strict` roster-এ wired** | ✅ **Batch 1.4 সম্পন্ন** |
| Budgeted hotspot | none | **৫/৫, দুই-মুখী ratchet সহ** | ✅ **Batch 1.5 সম্পন্ন** |
| public-mirror ওজন | ১৪.৫২ MB / ১,১৯১ | **১৪ MB / ১,১৮২ (tracked-এর ৫৩%)** | scope ঠিক করে ~৫১২ KB |
| Core root modules | ১৬১ | **১৬১**, ratchet সবুজ | ≤১৬১ |
| Coverage enforced (pr) | ৬০.৭২/৮০.৯৯/৬২.৭৯ | **৪৩/৬০/৩৮**; release bar নেই | ইচ্ছাকৃতভাবে `release:` তোলো |
| ≥500L ফাইল | ৩২১ | **৩২১** | freeze, তারপর কমবে |
| Full-suite known-red | — | **১৭১** | শুধু কমবে |

---

## ৭. যা করব না

- নতুন audit framework, দ্বিতীয় module registry, নতুন CI workflow — না। মাপা প্রমাণ: বিদ্যমানগুলো **undersused**, missing নয়।
- সব বড় ফাইল একসাথে ভাঙা। `config_classification.py` = data; `frontend_compat.py` (১৪৬ def, max ২৩২L) = already fine-grained।
- **Alembic migration** rewrite। `upgrade()` ১,৮৬৯L / `downgrade()` ১,৭৩৬L — historical, immutable।
- `continuous_agent_loop.py`-এর CLI surface বদল — `api-schemas/instruction-envelope.schema.json` + `AGENT_LOOP_SPEC.md` ওটা mirror করে।
- `public-mirror` scope কমানো আর `--strict` চালু **একই PR-তে** — দুটো আলাদা।
- public-repo ফাইলে monorepo-তে কাজ (frontend hotspot, `smart-pr-guard.mjs`)।

---

## ৮. প্রথম তিনটি issue (আজই খোলার মতো)

1. **`lint-imports` roster-এ যোগ + ১টি broken contract fix** (1.1–1.3) — সবচেয়ে ছোট diff, যা একটা decorative config-কে আসল gate বানায়।
2. **`mirror_drift_guard --strict` roster-এ + ৩টি drift settle** (1.4)।
3. **৫টি আসল hotspot বর্তমান সাইজে budget, shrink-only** (1.5)।

তিনটাই একদিনের, কম-ঝুঁকির, আর প্রতিটা পরের refactoring-কে নিরাপদ করে। `docs/INDEX.md`-এর living backlog-এ attach হবে — নতুন plan ফাইল লাগবে না।

---

## ৯. বাস্তবায়ন রসিদ — Batch 1 + Batch 2 (লোকাল, push করা হয়নি)

**বেস:** `d2541d7` (বর্তমান `origin/main`)। কাজটা আলাদা করে দাঁড় করানো হয়েছে যাতে owner দেখে নিয়ে চাইলে আলাদা commit/PR করতে পারেন।

### ৯.১ যা বদলেছে — ফাইল ধরে ধরে

| ফাইল | কী হলো | কেন |
|---|---|---|
| `.importlinter` | `browser` root package হলো; contract 3-এ **২টি declared exception** (core.tests fixture + browser→gateway chain) সহ reason; **নতুন contract 4** (`browser` → core private নিষিদ্ধ) | কনফিগ decorative ছিল, আর `browser` root না থাকায় satellite boundary প্রকাশই করা যেত না |
| `scripts/ci/import_contract_guard.py` *(নতুন)* | শীর্ষ-স্তরের রোস্টার-বান্ধব wrapper; engine নেই → **exit 2** (fail-closed), `--allow-missing-engine` শুধু লোকাল | রোস্টার শুধু `python scripts/ci/*.py` entry নেয়, তাই `lint-imports`-কে সরাসরি রাখা যায় না |
| `scripts/ci/run_all_guards.py` | ৩টি নতুন entry: `import_contract_guard --check`, `mirror_drift_guard --self-test`, `mirror_drift_guard --strict`, `line_budget_guard --check` | ওগুলোই ছিল "missing call" |
| `.github/workflows/unified-pipeline.yml` | guard-deps step-এ `pip install 'import-linter==2.15'` | engine ছাড়া fail-closed gate মানে CI লাল হতো |
| `scripts/ci/mirror_drift_guard.py` | `BULKHEAD_TRIVIAL = {"__init__.py"}` বাদ; `--strict` এখন সত্যিই fail করে | একমাত্র "drift" ছিল `__init__.py` false positive (empty-string sha256 = `e3b0c44298fc`) |
| `scripts/ci/line_budget_guard.py` | ৫টি আসল hotspot + ২টি পুরোনো stale বাজেট নামানো (৩৫০→২৭১, ২৫০→২১২); নতুন `--check`; নতুন `stale_budgets()` | ratchet **দুই দিকে** কাজ করতে হবে, নাহলে বাজেট ধীরে ধীরে অর্থহীন হয় |
| `scripts/ci/architecture_gap_guardian.py` | iterative **Tarjan SCC** (`find_cycles`), `check_cycles`, `cycles_from_baseline`; `--check`-এ enforcement; JSON-এ `cycles` key; self-test-এ ৬টি নতুন case | cycle detection guardian-এর নিজের কাজ — নতুন tool/registry নয় |
| `scripts/ops/architecture_gap_baseline.json` | `known_cycles` (16 component) + `known_cycles_detail` (owner + reason) + `_cycles_measured` | freeze + owner, যাতে কোনো cycle অ-দায়িত্বশীল কারো নয় |
| `docs/generated/architecture_gap_map.json` / `.mmd` / `README.md` | regenerate | কমিটেড artifact **আগেই stale ছিল** (1906 vs 1907 module) — এখন সত্য |
| `tests/test_maintainability_guards.py` *(নতুন)* | ১৮টি regression test | গার্ড আবার decorative হয়ে গেলে টেস্ট লাল হবে |

### ৯.২ প্রমাণ — "এখন সত্যিই fail করে"

| প্রমাণ | আগে | এখন |
|---|---|---|
| `core → gateway` violation ইনজেক্ট | — | `import_contract_guard --check` → **rc=1**, `core.url_policy -> gateway.prompt_injection` ধরা পড়ে |
| engine অনুপস্থিত | চুপচাপ সবুজ | **rc=2** (fail-closed) |
| নতুন cycle ইনজেক্ট (`_cycle_probe` ↔ `url_policy`) | — | `guardian --check` → **rc=1**, `NEW cycle [2]` |
| hotspot-এ +১ লাইন | — | `line_budget_guard --check` → **rc=1** (`app.py` 4866 > 4864) |
| ফাইল ছোট হয়েছে, বাজেট নামানো হয়নি | — | `stale_budgets()` → fail (২টি pre-existing stale ধরা পড়েছিল) |
| `mirror_drift_guard --strict` | rc=0 (report-only) | **rc=0 with 0 drift** (false positive সরানোর পর) |
| পুরো রোস্টার | 119 | **122/122 exit 0** |

### ৯.৩ নতুন cycle ইনভেন্টরি (আগের ডকের ১৩/৯১ সংশোধিত)

guardian-এর নিজের graph-এ (1,907 module, 5,332 edge — `dispatch`/`string` edge সহ) মাপা:

| আকার | হেড | owner |
|---|---|---|
| 20 | `core.api.routes.admin_dashboard` | core-api |
| 16 | `core.api.dependencies` | core-domain |
| 14 | `core.api.routes.browser` | core-api |
| 13 | `core.config` | core-domain |
| 9 | `scripts.ci.bandit_sast_guard` | ci-guards |
| 8 | `core.api.routers` | core-api |
| 5 ×3 | social tools / `ai_auto_approver` / `ai_memory_write_guard` | mixed |
| 4 ×3, 3 ×3, 2 ×2 | বাকি | mixed |

**মোট ১৬ component / ১১৪ module।** আগের ডকে ১৩/৯১ লেখা ছিল — সেটা আমার standalone parser-এর সীমাবদ্ধতা (dispatcher/string edge দেখত না)। guardian-এর সংখ্যাই authoritative।

### ৯.৪ যা এখনো বাকি (ইচ্ছাকৃতভাবে বাদ)

- **Batch 1.3-এর ৫ম contract** (`infrastructure/mcp-control-plane` → core নিষিদ্ধ) — Python package নয়, তাই `.importlinter` dipole যায় (`Module 'infrastructure.mcp-control-plane.src' does not exist`)। দরকার হলে আলাদা TS-side check; **জোর করে ঢোকানো হয়নি**।
- **`prompt_injection.py` সরানো** (`gateway/` → `core/security/`) — declared exception দেওয়া হয়েছে, কিন্তু আসল fix ভিন্ন commit-এর কাজ (৫টি call site + baseline)।
- **Batch 3 (mirror scope)**, **Batch 4 (anti-bloat broadly)**, **Batch 5 (hotspot extraction)** — অপরিবর্তিত।

## ১০. বাস্তবায়ন রসিদ — Batch 4 (anti-bloat) · লোকাল, push করা হয়নি

### ১০.১ তিনটি নতুন ফাইল, কেন এত ভাগ

| ফাইল | লাইন | কাজ |
|---|---|---|
| `scripts/ci/code_diff_scope.py` | ~160 | git diff / untracked / exclusion scope — "কোন কোড বদলেছে" |
| `scripts/ci/new_code_budget_guard.py` | ~275 | নীতি: নতুন ফাইল ≤300L, নতুন ফাংশন ≤120L, monolith shrink-only |
| `scripts/ci/import_cycles.py` | ~120 | SCC (Tarjan) — guardian থেকে সরানো |

শেষ ফাইলটা দরকার হলো **কারণ গার্ডটা নিজের বিরুদ্ধেই fail করল**:

```
MONOLITH_GREW: 'scripts/ci/architecture_gap_guardian.py' 2043 -> 2227 lines
```

Batch 2-এর cycle detection গার্ডিয়ানে +১৮৪ লাইন যোগ করেছিল। প্রথম চেষ্টা —
SCC ব্লকটা `import_cycles.py`-তে সরানো (−১২৩), তারপর guardian-এর self-test-এর
cycle অংশ সরানো (−৩৬)। তাতেও +৬০ বাকি, কারণ delegation + baseline policy +
`--check` wiring আসল কোড। সেটা **ঘোষিত** করা হলো, লুকানো নয়।

### ১০.২ ঘোষিত বৃদ্ধি (declared exception) — কীভাবে কাজ করে

`DECLARED_GROWTH` dict-এ প্রতিটি entry = `(path, ceiling, reason)`:

- কারণ ফাঁকা হলে guard fail করে (`DECLARED_GROWTH_REASON_MISSING`)
- সীমা একটা **ratchet**: ফাইল ছোট হলে stale check fail করে
- সীমা উপরে তোলা মানে PR-এ দৃশ্যমান diff, চুপচাপ tolerance বাড়ানো নয়

এটাই `.importlinter`-এর `ignore_imports` প্যাটার্নের অনুরূপ — declared, justified,
visible exception।

### ১০.৩ যে সীমাটা ইচ্ছাকৃতভাবে নেওয়া হয়নি

Report চেয়েছিল **"modified function > 60L"**। নেওয়া হয়নি: ৫৭৮টি বিদ্যমান ফাংশন
ইতিমধ্যে ≥80L, তাই যেকোনো বড় ফাইলে যেকোনো edit-এ fail হবে → মানুষ bypass শিখবে।
বদলে **নতুন** ফাংশনে 120L। `test_new_code_guard_has_real_limits` এই সিদ্ধান্তটা
pin করে রাখে, যাতে ভবিষ্যতে কেউ "দরকারি" বোধে 60-এ নামিয়ে না দেয়।

### ১০.৪ প্রমাণ — গার্ডটা সত্যিই ধরে

| probe | ফলাফল |
|---|---|
| ৪০০ লাইনের untracked নতুন ফাইল | ❌ `NEW_FILE_TOO_LARGE` (rc=1) |
| untracked যোগ করার আগে | ✅ PASS — **এটা একটা আসল ফাঁক ছিল**, এখন বন্ধ |
| `app.py`-তে ৩০ লাইন padding | ❌ `MONOLITH_GREW` |
| monolith ছোট করা (900→500) | ✅ অনুমোদিত |
| নিজের ৩৯৭-লাইনের guard | ❌ `NEW_FILE_TOO_LARGE` → ফাইল split করা হয় |

Untracked gap-টা গুরুত্বপূর্ণ: agent-রা commit-এর আগে ফাইল রেখে যায়, আর CI শুধু
committed tree দেখে। এখন লোকাল `--check` আর CI — দুটোই একই কথা বলে।

### ১০.৫ ব্যর্থ-বন্ধ (fail-closed) আর wiring

- exit `0` clean · `1` violation · `2` base ref/operational error — **ইনফ্রা নয়**
- `run_all_guards.py`-তে `--self-test` (hermetic, 84th entry)
- PR lane-এ আলাদা step: `new_code_budget_guard.py --check` (base ref দরকার, তাই roster-এ নয়)
- `guard_inventory_register.json`-এ `code_diff_scope.py` library হিসেবে নথিভুক্ত, কারণ গার্ড নয়

### ১০.৬ যা এখনো বাকি

- **Batch 3 (mirror narrowing)** — owner decision, cross-repo
- **Batch 5 (hotspot extraction)** — `continuous_agent_loop.py` ५,০১৯ · `app.py` ৪,৮৬৪
- **PR net-LOC budget** — ইচ্ছাকৃতভাবে hard gate নয়, label policy

## ১১. Batch 5 — কেন এখনো শুরু করিনি (মাপা, অনুমান নয়)

Plan বলেছিল `_execute_chat_completion()` সরানোই প্রথম extraction। কোড মেপে দেখা:

| মাপ | মান |
|---|---|
| ফাংশনের দৈর্ঘ্য | **১,০৮৯ লাইন** (`app.py` ২,৫১৭–৩,৬০৫) |
| আলাদা নাম যা দরকার | **৬২টি** |
| `app.py`-এর নিজের scope থেকে | **২৩টি** (বাকি ৩৯টি stdlib/third-party) |
| ভেতরে থাকা `app.py`-র helper | ১৭টি (`_run_server_tool_loop`, `_forward_agent_request`, `_extract_user_id` …) |

অর্থাৎ এটা "একটা ফাংশন কাটা" নয় — এটা **১৭টি ফাংশন + ৬টি কনস্ট্যান্ট একসাথে
সরানো**, একটা ৫-level-deep control flow-এর ভেতর থেকে। আর সবচেয়ে বিপজ্জনক:

```python
_adaptive_routes = {"stealth-webhook": ..., "api-pool": ...}   # app.py:594
```

এটি **mutable** ─ route state যা রেকর্ড হয় (৭ জায়গায় `.record(...)`), অর্থাৎ
ফাংশনটা এর *ভেতরের* অবজেক্ট বদলায়। `from app import _adaptive_routes` করলে
একই dict শেয়ার হবে (ঠিক আছে), কিন্তু ভবিষ্যতে কেউ `app.py`-তে
`_adaptive_routes = {...}` (rebind) করলে extracted module পুরোনো dict ধরে রাখবে
এবং stealth/api-pool health নীরবে ভুল হয়ে যাবে। এটা একটা **latent bug**,
যেটা test ধরবে না যদি না test-টা rebind করে।

### ১১.১ বাধাটা প্রক্রিয়ার, ইচ্ছার নয়

নিজের প্রোটোকল ভাঙতে হয়েছিল — যেটা plan §৫-এ নিজেই লিখেছি: *"touched module-এ
নতুন SCC বানানো যাবে না"*। একটা ১,০৮৯-লাইন ফাংশনের ৪০% সরালে graph কিছুদিন
অস্থির থাকবে; কিন্তু সেই অস্থিরতা **শেষ state-এ** দেখা যাবে, মধ্যবর্তী commit-এ নয়।
তাই কাজটা এক commit-এই হতে হবে, ধাপে ধাপে নয়।

### ১১.২ এই কারণেই থেমেছি

`gateway/tests/` এখানে চালালে: **৯৩৬ passed, ১২৩ failed, ২৩৬ errors**। ব্যর্থতাগুলো
pre-existing (DB/secret নেই — `git diff` দেখলে বোঝা যায় আমি `gateway/`-তে
একটা লাইনও ছুঁইনি)। মানে **নিরাপত্তা-জাল অসম্পূর্ণ**। এই অবস্থায় ১,০৮৯ লাইনের
হট-পাথ সরানো মানে "সবুজ দেখাচ্ছে" আর "সত্যিই ঠিক আছে" — দুটো আলাদা কথা।
plan-এর নিজের নিয়ম: *"Batch 5 কেবল Batch 1–4 সবুজ হলে"* — সবুজ মানে CI-তে
সবুজ, এই sandbox-এ আংশিক সবুজ নয়।

### ১১.৩ যা করতে হবে (পরের টার্নের জন্য, প্রস্তুত)

1. একটা CI run-এ `gateway/tests` সম্পূর্ণ সবুজ হতে হবে — DB + secrets সহ
2. `_adaptive_routes`-কে **state holder object**-এ রূপান্তর (`_adaptive_routes.state`),
   সরানোর *আগে*, আলাদা commit-এ — rebind bug-টা তখনই অসম্ভব হয়ে যায়
3. তারপর ১৭টি helper + ৬টি const একসাথে `gateway/service/chat_completion.py`-তে
4. `app_module._execute_chat_completion` alias রাখা (দুটি test patch করে)
5. `line_budget_guard`-এ `app.py`-র budget নামানো (৪,৮৬৪ → ~৩,৮০০)

এটা একটা ফোকাসড PR-এর কাজ, একটা রাতের নয়।

## ১২. Batch 3b — mirror narrowing: মাপা বিশ্লেষণ, সিদ্ধান্ত আপনার

Plan বলেছিল `MIRROR_SCOPE` allowlist দিয়ে `src/**` বাদ দাও। মাপার পর দেখা গেল
**plan-এর সতর্কবার্তাটা এখন আর সত্য নয়**, কিন্তু tightening-এর যুক্তিটাও ভেঙে গেছে।

### ১২.১ মাপা বাস্তবতা

| info | মান |
|---|---|
| মোট | ১১.৪ MB / ১,১৯৮ ফাইল |
| `src/` | ৭৪৮ ফাইল · **৭.৮৭ MB (৬৯.২%)** |
| `src-tauri/` | ৯৫ ফাইল · ১.২৯ MB (১১.৪%) |
| `knowledge-share/` | ৯১ ফাইল · ০.২১ MB (১.৮%) |
| `scripts/`, `packages/`, `functions/` | ৪৫ + ৪১ + ৭৯ ফাইল · ~০.৯ MB |

### ১২.২ plan-এর ভয়টা আর প্রযোজ্য নয়

Plan লিখেছিল: *"`src/**` পুরো বাদ দিলে cross-repo duplicate guard অন্ধ হবে।"*
কিন্তু `detect_new_duplicates.py`-এ `public-mirror` শব্দটাই নেই — সে পাবলিক
রিপো **সরাসরি নেটওয়ার্ক থেকে** (`fetch_public_snapshot`) নামায়। কাজেই
`public-mirror/` ছোট হলে ওই গার্ড এক বাইটও কম দেখবে না। আজকের রানে সে
`supremeai-public` থেকে লাইভ ১,৫০৪-লাইন আর ১,৪৯৭-লাইনের দুটো নতুন ক্লোন ধরেছে।

### ১২.৩ কিন্তু tightening-এর যুক্তিটাও ভেঙে গেছে

প্রশ্নটা "৫৩% কমানো" নয়, বরং **"এই কপিটা আসলে কার জন্য?"**

- মনোরেপোর কোনো কোড `public-mirror/src/**` পড়ে না (grep: ০টি functional reference;
  শুধু দুটো কমেন্টে নাম আছে)।
- `packages/contracts/**` — আসল শেয়ার্ড চুক্তি — ইতিমধ্যেই আলাদা patch-lane-এ,
  `public-mirror`-এর বাইরে।
- রেজিস্ট্রি নিজেই বলে এটা "পূর্ণ ট্র্যাকড ট্রি-র হুবহু কপি — jscpd-এর বাইরে"।
  অর্থাৎ এর কাজ **দুটো**: (ক) জস্পিড-কে ডুপ্লিকেট গোনা থেকে বিরত রাখা,
  (খ) তুলনার জন্য একটা লোকাল প্রতিচ্ছবি রাখা।

৫৩% কমানো (= `src/**` বাদ) মানে (ক) পুরোটা হারানো — যে ফাইলগুলো বাদ যাবে সেগুলোই
সবচেয়ে বড় ডুপ্লিকেট (৭৪৮ ফাইল, ৬৯% বাইট)। এটা tightening নয়, **গার্ডের চোখ
বন্ধ করা**। অন্যদিকে কোনো কিছু না করা মানে ১১.৪ MB-এর একটা নিষ্ক্রিয় কপি বহন
চালিয়ে যাওয়া।

### ১২.৪ তাই যা করলাম

- ✅ **নিরাপদ অংশটা করা হয়েছে** — `.gitattributes` exemption (§১১-এর মতোই একই
  ধরনের ফাঁক: filter থাকলে mirror byte-সমান থাকতে পারে না)।
- ✅ **cross-repo pair শ্রেণিবিন্যাস** — ৫টি `debt`, ২০২৭-০৩-৩১ মেয়াদ, `--fail-unexplained`
  দিয়ে গেটেড।
- ⏸️ **scope narrowing — ইচ্ছাকৃতভাবে বাকি**, কারণ এটা একটা পণ্য-সিদ্ধান্ত:
  `public-mirror` কি (ক) full byte-mirror থাকবে, নাকি (খ) শুধু contract-subset
  (`packages/contracts/** + functions/**`) হয়ে যাবে? (খ) হলে jscpd-ignore
  যুক্তিটা আলাদাভাবে পুনর্গঠন করতে হবে, নাহলে ডুপ্লিকেট গোনা শুরু হয়ে যাবে।

**সুপারিশ:** (খ) — ১১.৪ MB → ~০.৫ MB, আর `src/**` মূলত ফ্রন্টএন্ড UI যা
মনোরেপো নিজে কখনো পড়ে না। কিন্তু এটা cross-repo চুক্তি বদলায়, তাই একতরফা
করিনি। `MIRROR_SCOPE` যোগ করার কাঁচা কোড নেই — ইচ্ছাকৃতভাবে, কারণ scope
ছাড়া যোগ করা মানে আগে থেকে একটা ভুল উত্তর বেক করা।

## ১৩. Batch 3b বাস্তবায়ন — scope এখন ঘোষিত, যাচাইযোগ্য, আর মাপা

§১২-তে সিদ্ধান্তটা ছিল: `src/**` বাদ দেওয়া মানে duplicate-guard-এর চোখ বন্ধ করা,
তাই একতরফা scope কমানো যাবে না। কিন্তু কিছু না করা মানে ১৮ MB-এর একটা নিষ্ক্রিয়
কপি বহন চালিয়ে যাওয়া। এই ধাপে সেই দুইয়ের মাঝের কাজটা করা হলো।

### ১৩.১ যা যোগ হলো

`scripts/ops/public_mirror_sync.py`-এ:

| নাম | কাজ |
|---|---|
| `MIRROR_SCOPE` | scope এখন কোডে **ঘোষিত**, লুকানো নেই। ডিফল্ট `("**",)` = অপরিবর্তিত আচরণ। |
| `in_scope(rel)` | এক ফাইল scope-ভেতরে কি না। |
| `scope_counts(files)` | মাপা প্রমাণ: `{in_scope, out_of_scope}` — বিশেষণ নয়, সংখ্যা। |
| `check` (scope-aware) | scope-এর বাইরের ফাইল আর drift হিসেবে গোনা হয় না। |

### ১৩.২ কেন এটাই নিরাপদ দিক

- **আচরণ অপরিবর্তিত**: ডিফল্ট scope পুরো ট্রি, তাই pull/push আগের মতোই।
  অর্থাৎ এই পরিবর্তন কোনো ফাইল মুছবে না।
- **কিন্তু scope এখন পরিমাপযোগ্য**: `check` চালালে আউটপুট বলে
  `scope: 1 pattern(s) | in_scope=1212 out_of_scope=0 of 1212 mirrored files`।
  কেউ scope টাইট করলে এই সংখ্যা এবং `drift: delete=N` সাথে সাথে বদলাবে।
- **শূন্য থেকে বেক করা হয়নি**: scope ছাড়া একটা ভুল উত্তর কোডে বসিয়ে দেওয়া হতো;
  এখন scope স্পষ্ট, আর টাইট করা একটা সচেতন, এক-লাইনের সিদ্ধান্ত।

### ১৩.৩ আসল সংখ্যা (2026-12-09, এই রিপো)

| scope | in | out (বাদ) |
|---|---|---|
| `("**",)` — এখন | ১,২১২ | ০ (০%) |
| `packages/** + functions/**` — প্রস্তাবিত | ১২০ | ১,০৯২ (**৯০.১%**) |

### ১৩.৪ যা এখনো বাকি — এবং কেন

`src/**` বাদ দেওয়া এখনো করা হয়নি, কারণ:

1. `detect_new_duplicates.build_ignores()` jscpd-ignore globe-টা
   `mirror_registry.json` → `public-mirror/**` থেকে নেয়। কপি ছোট করলে ignore-টা
   অর্থহীন হয়ে যায়, আর ৭৪৮টি src ফাইল হঠাৎ ডুপ্লিকেট হিসেবে গোনা শুরু করে।
   তাই scope আর ignore-glob **একসাথে** নামাতে হবে — একটা নতুন
   `decommission_wave` দিয়ে।
2. এটা cross-repo চুক্তি বদলায় (supremeai-public-এর সাথে), একতরফা করা যায় না।

**প্রস্তাব অপরিবর্তিত:** `packages/** + functions/**` (~০.৫ MB) — তবে দরকার
মিলে-যাওয়া wave + owner go/no-go।

### ১৩.৫ প্রমাণ — টেস্টগুলো সত্যিই fail করে

`tests/ci/test_public_mirror_sync.py`-এ ৬টি নতুন টেস্ট। মিউটেশন দিয়ে যাচাই:

| মিউটেশন | ফল |
|---|---|
| `MIRROR_SCOPE` চুপচাপ `("packages/**",)` করে দেওয়া | **৬টি টেস্ট fail** |
| `_matches()`-কে `fnmatch` দিয়ে বদলানো | **২টি টেস্ট fail** |

দ্বিতীয়টা বিশেষভাবে গুরুত্বপূর্ণ: `fnmatch`-এর `*` slash অতিক্রম করে, ফলে
`**/node_modules/**` top-level `node_modules/`-কে ধরতে পারে না — এই ভুলটা
প্রথম প্রয়াসেই হয়েছিল, আর এখন টেস্ট সেটা ধরে।

## ১৪. Batch 3c — বাকি پنجটি খাত বন্ধ (বাস্তবায়িত)

§১৩-এর পর যা "বাকি" বলে তালিকা করা হয়েছিল, তার পাঁচটিই এই ধাপে করা হলো —
প্রতিটির সাথে এমন প্রমাণ যেটা সত্যিই fail করতে পারে।

### ১৪.১ `prompt_injection.py` — declared exception নয়, আসল fix

`.importlinter`-এ একটা declared chain ছিল: `browser.runtime.content_screen ->
gateway.prompt_injection`। অর্থাৎ Contract 4 (browser → core internals নিষিদ্ধ)
একটা ছিদ্র দিয়ে "pass" করছিল।

প্ল্যানেই লেখা ছিল আসল fix: ফাইলটা `core/security/`-তে সরানো (৭২ লাইন,
stdlib-only, pure)। এখন:

- `gateway/prompt_injection.py` → `core/security/prompt_injection.py`
- ৬টি importer re-pointed (`browser/runtime/content_screen.py`,
  `gateway/service/epistemic_router.py`, `gateway/service/moderation.py`,
  `core/evaluation/swe_benchmark/ci_gate.py`, ২টি test)
- `.importlinter`-এর declared exception **তুলে দেওয়া হয়েছে** — এখন Contract 4
  সত্যিই পাস করে, কোনো ছিদ্র ছাড়া।

### ১৪.২ `mcp_audit_events` — টেবিল ছিল, writer ছিল না

এটাই ছিল সবচেয়ে গুরুতর। মডেল, alembic migration, hash-chain verifier — সব
ছিল, কিন্তু `MCPAuditChainStore.append()` **শুধু নিজের unit test থেকেই** ডাকা হতো।
অর্থাৎ "tamper-evident audit chain" একটা ফাঁকা টেবিল নিখুঁতভাবে verify করছিল।

এখন `core/mcp_audit.py`-এর `log()` (যে path দিয়ে প্রতিটি MCP tool call যায়)
চেইনে append করে — তিন স্তরে: file log, Supabase rollup, আর **authoritative**
hash chain। চেইন write কখনো tool call ভাঙে না, কিন্তু **চুপচাপও ব্যর্থ হয় না**
(প্রথমবার WARNING, পরে debug — যাতে DB ডাউন থাকলে log flood না হয়)।

**এই কাজটা একটা লুকানো bug উন্মোচন করেছে:** chain-এ append হলো read-then-write
(আগের `entry_hash` পড়ে তার উপর hash বানানো), আর কোনো lock ছিল না। মাপা: ৫টি
concurrent append → **২টি row, দুটোই `prev_hash=""`** — চেইন forked, অর্থাৎ
tamper-evidence একেবারেই নষ্ট। per-tenant `asyncio.Lock` যোগ করা হয়েছে;
এখন ৫টি append → ৫টি row, একটাই genesis।

### ১৪.৩ `mcp-control-plane → core` — Contract 5, যা শুধু কাগজে ছিল

`.importlinter` এটা দেখতে পায় না (আলাদা TS package)। নতুন
`scripts/ci/mcp_boundary_guard.py`: TS/JS import, require, dynamic import,
`@core/` alias — সব পথে `core/`-গামী import খোঁজে। মন্তব্য ও স্ট্রিং অটুট থাকে
(একটা naive `//` stripper `https://…/core/z`-এর পরের আসল import গিলে ফেলত —
সেটার নিজস্ব test আছে)। `run_all_guards`-এ wired, `--self-test` সহ।

**আজকের মাপ: ১৯২টি ফাইল, ০ লঙ্ঘন।** planted import দিয়ে প্রমাণিত: **rc=1**।

### ১৪.৪ `/mcp` principal — আসল ছিদ্রটা revocation-এ ছিল

তালিকায় ছিল "initialize-এ principal live re-read"। যাচাই করে দেখা গেল
initialize **ঠিকই** live credential দিয়ে resolve করে। কিন্তু সেশন চলাকালীন
যে re-read হতো সেটা ছিল:

```ts
getClient(id) ?? cachedClient      // ← এখানেই ছিদ্র
```

`getClient` revoke হওয়া row-ও ফেরত দিত, তাই `??` একটা **revoked client-কে
পুনরুজ্জীবিত** করত। মানে: registry বলছে "revoked", অথচ SSE/`/mcp` সেশন তার
পুরোনো role নিয়ে চলছে — ঠিক যে fail-closed আচরণ Contract #48 দাবি করে, তার
উল্টো। `getClient(id, { strict: true })` যোগ করা হয়েছে (status + expiry
predicate), আর দুই call site-ই strict।

### ১৪.৫ PR net-LOC — "policy" বলতে কোথাও মানতে হবে

§১০.৬-এ সিদ্ধান্ত ছিল: hard gate নয়, label policy। কিন্তু কোনো লেবেল-লজিক
ছিল না, তাই ওটা শুধু দলিল ছিল। এখন `pr_github_status_labels.py`-এ:

- `pr_net_loc()` — **net** (additions − deletions), missing data = unknown ≠ zero
- `LARGE_PR_NET_LOC_THRESHOLD = 400`
- বড় PR `hold:owner-review`-এ যায় — **ব্লক হয় না**, কিন্তু চুপচাপ merge-ও হয় না

বড় refactor যেটা কোড সরায় কিন্তু বাড়ায় না (net 0) শাস্তি পায় না।

### ১৪.৬ প্রমাণ — প্রতিটি mutation ধরা পড়ে

| mutation | ফল |
|---|---|
| `prompt_injection` কে `gateway/`-এ ফেরত | `import_contract_guard` লাল (declared exception আর নেই) |
| `log()` থেকে chain append সরানো | **৪টি** sink test fail |
| per-tenant lock সরানো | **৩টি** test fail (forked chain) |
| `getClient` strict mode সরানো | TS `AssertionError: strict must refuse a pending client` |

### ১৪.৭ রসিদ

`run_all_guards --jobs 4` → **137/137** (আগে ১৩৫; +২ নতুন boundary guard)।
Python test ৮৩ pass, TS `test:client_registry` pass, `tsc --noEmit` clean।

`test_parity_guard` main-এ আগে থেকেই লাল ছিল (`gemini_embedding.py`-এর test
ছিল না) — ধরা পড়ল, ঠিক হলো।

## ১৫. W9 — mirror সংকোচন: ১৮ MB → ১.৩ MB (৮৭% কম)

§১৩.৪-এ যা "owner go/no-go ছাড়া বাকি" ছিল, সেটাই এখন সম্পন্ন। owner (user)
এই session-এ স্পষ্ট **"go"** দিয়েছেন।

### ১৫.১ সিদ্ধান্ত — শুধু contract নয়, docs সহ

প্রাথমিক প্রস্তাব ছিল `packages/** + functions/**` (১২০ ফাইল)। বাস্তবে প্রয়োগ
করতে গিয়ে একটা জিনিস ধরা পড়ল যা আগের মাপে ছিল না:

**মনোরেপোর doc index এই mirror-এর ভেতরে ২১টি লিংক করে।**
`docs/master_docs/DOCUMENTATION_MASTER_INDEX.md` → `../../public-mirror/…`
(README, SECURITY, CONTRIBUTING, docs/*.md, examples/, .github template)।

শুধু `packages+functions` রাখলে `docs_link_integrity_guard` **২১টি নতুন dead
link** নিয়ে লাল হয় — যাচাই করা। তাই scope বাড়িয়ে পূর্ণ *public surface* রাখা হলো:

| রাখা হলো | ফাইল |
|---|---|
| `packages/**` | ৪১ |
| `functions/**` | ৭৯ |
| `docs/**` | ১১ |
| `.github/**` | ১০ |
| `examples/**` | ৭ |
| root `*.md` (README, SECURITY, …) | ৮ |
| **মোট** | **১৫৬** (১,২১২ → ১৫৬) |

বাদ: `src/` ৭৬১ · `src-tauri/` ৯৫ · `knowledge-share/` ৯১ · `scripts/` ৪৫ ·
`supabase/` ১৯ · `public/` ১৬ ইত্যাদি।

### ১৫.২ lock-step — কেন consumer গ্লোব অপরিবর্তিত

scope আর ignore-glob একসাথে নামাতে হবে (§১৩.৪)। কিন্তু `consumer` গ্লোবটাকে
`public-mirror/{packages,functions}/**` করার চেষ্টা **দুই জায়গায় ভাঙে**:

1. `build_ignores()` কমা দিয়ে join করে, আর jscpd `--ignore`-ও কমা দিয়ে ভাগ করে —
   তাই `{packages` আর `functions}` আলাদা গ্লোব হয়ে যায় (যাচাই করা)।
2. `mirror_drift_guard._expand()` brace expansion জানে না।

তাই `consumer` = `public-mirror/**` **রাখা হয়েছে**। সেটা একটা বৈধ একক গ্লোব এবং
রাখা tree-কেই ঠিকঠাক ঢাকে। lock-step এখন **tree-level**: tree = scope, আর
ignore-glob = tree। ভবিষ্যতে আরও ছোট করতে হলে দুটোই আবার একসাথে নামবে।

### ১৫.৩ যা ভেঙেছিল এবং ঠিক হলো

`tests/ci/test_public_mirror_sync.py`-এর fixture একটা synthetic `src/app.ts` +
root `run.sh` + root `icon.png` ব্যবহার করত — অর্থাৎ **এখন scope-এর বাইরের পথ**।
fixture-গুলো আসল mirror পথে সরানো হলো (`packages/contracts/app.ts`,
`functions/run.sh`, `examples/icon.png`)।

`test_full_scope_is_still_the_default` মুছে `test_shipped_scope_is_the_contract_surface`
আসছে — tripwire এখন **দুই দিকেই** কাজ করে: scope চুপচাপ চওড়া হলে, আর চুপচাপ
আরও সরু হলে।

### ১৫.৪ প্রমাণ

| mutation | ফল |
|---|---|
| scope আবার `("**",)` করা | **৩টি** টেস্ট fail |
| `MIRROR_ROOT_FILES` খালি করা | **৫টি** টেস্ট fail |

`run_all_guards --jobs 4` → **137/137** · mirror scope ২১টি টেস্ট pass ·
docs link ৮৪৯ অটুট · `mirror_drift_guard --strict` OK।

### ১৫.৫ যা এখনো সত্যি

mirror **এখনো একটা কপি** — শুধু ছোট। `push` দিক এখনও `public-mirror/`-এর রাখা
ফাইলগুলো supremeai-public-এ ফেরত পাঠাতে পারে; ওই দিকটা অপরিবর্তিত।
