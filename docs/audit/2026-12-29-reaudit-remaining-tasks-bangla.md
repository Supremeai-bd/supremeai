# Re-audit: Current Main (`be4343e`) — অবশিষ্ট কাজের পূর্ণ তালিকা

**তারিখ:** ২০২৬-১২-২৯ · **ভিত্তি:** `origin/main@be4343e` · **আগের রিপোর্ট:** `docs/audit/2026-12-29-full-audit-vs-current-codebase-bangla.md`

## ০. Rebase অবস্থা (এই দফায় যা ঘটেছে)

- **PR #3041 MERGED** — squash merge `d6ee77e` (২০২৬-১২-২৯ ০৯:০৪ UTC), CI চেক: **19 SUCCESS / 1 NEUTRAL / 1 SKIPPED**। Head branch GitHub থেকে auto-delete হয়েছে।
- Main-এ এরপর আরও ১টি commit: **`be4343e` #3044 "contracts enum SSOT refactor"** (৩০ ফাইল, `gh api` দিয়ে যাচাই — local clone shallow বলে ইতিহাস diff সীমিত)।
- আমাদের সব fix main-এ আছে কি না marker দিয়ে নিশ্চিত করা হয়েছে: kill-switch, supervisor lease, `_tool_to_dict`, `p95_gauge_values`, per-process budget counter, resilience test — সব `origin/main`-এ উপস্থিত। lockfile ইচ্ছাকৃতভাবে core-এ নেই (Rule 10 — SSOT `supremeai-public`; §৬ সংশোধন দেখুন)।
- তাই "rebase" আলাদাভাবে লাগেনি — local branch `git reset --hard origin/main` দিয়ে main-এর সাথে identical করা হয়েছে। Push করার মতো ahead-commit নেই (শুধু এই রিপোর্টের docs commit ছাড়া)।
- **Current main-এ টেস্ট:** Python combo **139 passed** (আমাদের 137 + #3044-এর canonical_enums টেস্ট), edge-gateway **365 passed** + `tsc` clean → #3044 আমাদের অংশে regression আনেনি।

## ১. পদ্ধতি ও সীমা

- প্রতিটি আগের finding current code-এ grep/count/read দিয়ে পুনরায় যাচাই; unit tests এই sandbox-এ চালানো; public রেপোর typo `gh api` দিয়ে সরাসরি যাচাই।
- **সীমা:** sandbox-এ live Redis/Postgres/Supabase/Render নেই — live আচরণ (Upstash persistence, আসল MCP server connect, Render deploy) এখানে প্রমাণ করা যায়নি। সব যাচাই static + unit test + API ভিত্তিক।

## ২. আগের অডিটের finding-এর বর্তমান অবস্থা

| # | ক্যাটাগরি | এখন | প্রমাণ (current main) |
|---|---|---|---|
| ১ | Infra | **FIXED (এই PR)** | `render.yaml`-এ `supremeai-api-blue` service-এর **ভেতরেই** ৩টি duplicate key (`API_KEY_SIGNING_SECRET`, `STEALTH_WEBHOOK_SECRET`, `SUPREMEAI_MASTER_KEY`) — live (F: drive লাইন ৩৩–৩৭ ও ৭০–৭৮) যাচাইসহ নিশ্চিত; দ্বিতীয় occurrence গুলো এই PR-এ সরানো হয়েছে (সবই `sync: false`, মান অপরিবর্তিত; dup-check CLEAN)। |
| ২ | Release | **CLOSED (controlled)** | `VERSION` (2.5.19) `ops/ci/sync_versions.py` SSOT gate দ্বারা নিয়ন্ত্রিত — gate PASS, surfaces aligned। `v3.0.0-stable` ২০২৬-০৬-২৯-এর পুরনো commit-এর lightweight tag, সাম্প্রতিক release নয় — drift নয় (live সংশোধন §৬)। |
| ৩ | Database | OPEN (structural) | Alembic ৩৯ revisions; mega migration ১৯৩০+১৮৫৬ লাইন অপরিবর্তিত। Supabase ৩১ ফাইল / ১৮ CREATE-TABLE ফাইল / ১৯ RLS ফাইল। |
| ৪ | Cache | **OPEN** | `semantic_cache.py` আছে, কিন্তু `llm_gateway/completion.py` hot-path-এ cache wired নয় (`"cached": False` স্থির)। |
| ৫ | Reliability | **FIXED** | Kill-switch বাস্তব+persistent; failover/context/budget default ON; restore-verify automated nightly। (Manual drill বাকি — §৪ M1) |
| ৬ | AI Architecture | PARTIAL | Context/spill default ON (fixed)। কিন্তু আরও **~২১টি** feature gate একই default-OFF pattern-এ (§৪ P1-2 তালিকা)। LoRA/`BRAIN_MINILM` এখনো OFF। |
| ৭ | MCP | **FIXED** | Registry client এখন official SDK transport। তবে #3044-এর নতুন `capability_seam.py` একই default-OFF pattern কপি করেছে। |
| ৮ | Security | **FIXED** | Swarm admin-gated + `simulated:true`; mesh কমেন্ট সংশোধিত; webhook dedup fail-closed default `true`; pattern scan-এ real hardcoded secret পাওয়া যায়নি (শুধু `node_modules`-এর Cloudflare SDK doc-example key)। |
| ৯ | Performance | **FIXED** (1 অংশ বাকি) | Per-owner Redis limiter ✓; p95 gauge ✓; hybrid search wired ✓ — কিন্তু edge save-path embedding ভরে না বলে **vector leg নিষ্ক্রিয়** (§৪ P2-14)। |
| ১০ | Testing | IMPROVED | PR battery ৯২ এন্ট্রি (আমাদের +৮); edge 365 green; frontend ৩৫৩ ফাইল / ~২,১৭৬ it-লাইন। e2e মাত্র ৪ spec / ৫২২ লাইন — পাতলা (**OPEN**)। |
| ১১ | Architecture | OPEN (+) | Gateway এখনো দুই বড় app (`main.py` ১৬০২ + `service/app.py` ১৬৫৭ লাইন)। God files অপরিবর্তিত (`useChatStore.ts` ২,৭৫৭)। ইতিবাচক: #3044 contracts SSOT। |
| ১২ | Observability | **FIXED** | `/metrics` + Histogram আগে থেকেই ছিল; p95 gauge যোগ; supervisor lease যোগ; free-tier watch nightly-তে scheduled ✓। |
| ১৩ | Maintainability | OPEN | God files (উপরে); mega migrations; dual gateway apps। |
| ১৪ | Code Quality | **OPEN — সামান্য খারাপ** | `except Exception` **২,৮৫৮** (আগে ২,৮৪৬); BLE001 **২,০৫১** (আগে ২,০০২); pyproject config-set **১,২০৬** (আগে ১,১৯৭)। ভালো দিক: TODO/FIXME মাত্র ৫৮। |
| ১৫ | FinOps | **FIXED** | Budget degrade counter; downgrade default ON; free-tier monitors scheduled। |
| ১৬ | Governance | PARTIAL | Lease + honest simulated labels fixed। VERSION controlled (sync_versions.py gate PASS) ✓। |
| ১৭ | CI/CD | PARTIAL | Frozen installs fixed (edge `npm ci`; studio lockfile-aware)। Workflows ১৮ ফাইল / ৮,১৩৮ লাইন (বেড়েছে)। **mypy scoped strict wiring সম্পন্ন** (§৭ — ৭ ফাইল, mypy==1.14.1); gateway (~৪২২) ও llm_gateway (~৮৭) legacy strict errors scope-এর বাইরে burn-down-এ। Ruff fatal gate documented follow-up সহ অপরিবর্তিত। |
| ১৮ | Frontend | PARTIAL | jsx-a11y: **public-এ fixed** (PR #1375 merged — ১২টি core rule `error` level, ০ warning; live যাচাই); core mirror-এ এখনো sync হয়নি (config-এ a11y অনুপস্থিত) — 1-way sync-এ আসবে (Rule 10)। i18n প্রায় parity: en **১,৫৪৮** vs bn **১,৫৪৭** key — ঠিক **১টি key (`Example`) bn-এ নেই**। `html lang` runtime-এ বদলায় (`App.tsx:277`) — আগের অডিটের দাবি ভুল ছিল। |
| ১৯ | Cross-repo | **CLOSED** | Public রেপোর `security-scan.yml` সরাসরি যাচাই: `branches: [main]` — **typo কোথাও নেই**। Mirror sync চলমান। (একমাত্র বাকি: mirror `package-lock.json` main-এ নেই।) |
| ২০ | DR | PARTIAL | Nightly automated restore-verify job (CI service DB-তে) merged। **Manual production drill + RPO/RTO প্রমাণ এখনো বাকি** (M1)। |
| ২১ | Tiny Brain | OPEN | Distill pipeline আছে (`infra/tiny-brain-distill`: Colab notebook, scripts, traces; battery-তে ২টি টেস্ট)। কিন্তু `SUPREMEAI_BRAIN_MINILM_ENABLED` default OFF — train/evaluate/enable বাকি। |

## ৩. নতুন পর্যবেক্ষণ

1. **সংখ্যার drift:** তিনটি quality counter-ই সামান্য বেড়েছে (except ২,৮৪৬→২,৮৫৮; BLE001 ২,০০২→২,০৫১; config-set ১,১৯৭→১,২০৬)। Gate বন্ধ বলে নথিভুক্ত করা হয়েছে, কিন্তু burn-down শুরু না করলে drift চলতেই থাকবে।
2. **#3044-এর ভালো-খারাপ:** Contracts enum SSOT — divergence কমেছে (+)। কিন্তু নতুন `capability_seam.py` পুরনো "default OFF" pattern কপি করেছে — pattern-টাই এখনো canonical।
3. **Lockfile ইচ্ছাকৃতভাবে core-এ নেই:** Rule 10 (Frontend-SSOT = `supremeai-public`) অনুযায়ী private রেপো থেকে ইচ্ছাকৃতভাবে revert করা হয়েছিল — ভুলক্রমে বাদ পড়েনি। Lockfile public-এ আছে (৫৪৪,২৪৯ bytes, live যাচাই); 1-way mirror sync core-এ আনবে। Core-এ commit করা উচিত নয়।
4. **VERSION controlled (সংশোধিত):** `sync_versions.py` gate অনুযায়ী root `VERSION` = SSOT, mirror check-only; surfaces aligned (2.5.19, gate PASS)। `v3.0.0-stable` পুরনো lightweight tag — drift নয়।

## ৪. অবশিষ্ট কাজের পূর্ণ তালিকা

### P0 — এখনই (code, ছোট ও জরুরি)

1. **`render.yaml` dedupe** — `supremeai-api-blue`-এর envVars থেকে ৩টি duplicate key সরানো (`API_KEY_SIGNING_SECRET`, `STEALTH_WEBHOOK_SECRET`, `SUPREMEAI_MASTER_KEY`)। Deploy blueprint validation-এ ঝুঁকি। ✅ **এই PR-এ fix সম্পন্ন** (দ্বিতীয় occurrence গুলো সরানো; সবই `sync: false` বলে মানের কোনো পরিবর্তন নেই; dup-check script CLEAN)।

### P1 — code-fixable

2. **Default-OFF gate triage (~২১টি)** — একই pattern-এর বাকি gate গুলো: `SUPREMEAI_HOOKS_ENABLED`, `SUPREMEAI_LOOP_GUARD_ENABLED`, `SUPREMEAI_SKILL_CATALOG_ENABLED`, `SUPREMEAI_GAP_BASELINE_ENABLED`, `SUPREMEAI_REPO_MAP_ENABLED`, `SUPREMEAI_SESSION_CORPUS_ENABLED`, `SUPREMEAI_TS_REPO_MAP_ENABLED`, `SUPREMEAI_JOBS_ENABLED`, `SUPREMEAI_WORKSPACE_CONTEXT_ENABLED`, `SUPREMEAI_TELEMETRY_ENABLED`, `SUPREMEAI_PLAN_ACT_ENABLED`, `SUPREMEAI_SUBAGENTS_ENABLED`, `SUPREMEAI_CAPABILITY_SEAM_ENABLED`, `SUPREMEAI_PROFILES_ENABLED`, `SUPREMEAI_SANDBOX_RUNNER_ENABLED`, `SUPREMEAI_CREDENTIAL_SEAM_ENABLED`, `SUPREMEAI_BRAIN_MINILM_ENABLED`, `SUPREMEAI_SESSION_EVENTS_ENABLED`, `SUPREMEAI_RECIPES_ENABLED`, `SUPREMEAI_ATTACHMENTS_ENABLED`, `SUPREMEAI_SCHEMA_CATALOG_ENABLED` (+ `telemetry_redaction`/`write_only_vault` একই ধরনের)। Safety-critical (`SANDBOX_RUNNER`, `CREDENTIAL_SEAM`) OFF-ই থাক; feature গুলো আগের ৫টির মতো default-ON + explicit-off। **Owner সিদ্ধান্ত লাগবে কোনগুলো**, তারপর এক PR। ✅ **সম্পন্ন (§৭): ১৬টি default ON করা হয়েছে (loop_guard wired surface-সহ), ৫টি safety/artifact gate ইচ্ছাকৃত OFF রাখা হয়েছে।**
3. **mypy CI-তে চালু করা** — অন্তত scoped path-এ; অথবা pyproject comment সংশোধন (configured-but-not-run অবস্থা দূর করা)। ✅ **সম্পন্ন (§৭): scoped strict mypy (৭ ফাইল, mypy==1.14.1) ci-pr + unified-এ wiring হয়েছে; comment সত্য করা হয়েছে।**
4. ~~VERSION sync~~ — **বাতিল (live যাচাই):** `sync_versions.py` SSOT gate-এ VERSION controlled ও surfaces aligned (gate PASS); tag নিয়ে drift নয় (§৩-৪)।
5. ~~mirror lockfile commit~~ — **করবেন না:** Rule 10 অনুযায়ী lockfile-এর SSOT `supremeai-public` (live-এ আছে, ৫৪৪,২৪৯ bytes); core mirror-এ 1-way sync-এই আসবে। Local untracked copy (৫৪২KB) পুরনো — core-এ হাতে commit করা নিষেধ।
6. **i18n bn key** — `Example` key যোগ করতে হবে **`supremeai-public`-এ** (Frontend-SSOT, Rule 10); core mirror-এ হাতে edit করা যাবে না — sync-এ আসবে।
7. **BLE001 burn-down শুরু** — hot-path directories (gateway, stream, llm_gateway) থেকে; প্রতি directory gate ধাপে ধাপে (মোট ২,০৫১)।

### P2 — code-fixable (বড়/ধীর)

8. **LLM semantic cache wiring** — `cache/semantic_cache.py` ↔ `llm/llm_gateway/completion.py` সত্যিকারভাবে যুক্ত করা, অথবা dead code হিসেবে নথিভুক্ত/সরানো।
9. **Gateway dual-app consolidation** — `gateway/main.py` (১,৬০২) বনাম `gateway/service/app.py` (১,৬৫৭): কোনটা canonical, অন্যটার ভূমিকা স্পষ্ট করা।
10. **God-file split** — `useChatStore.ts` (২,৭৫৭), `tools/mcp/mcp_github_cicd.py` (১,৪৯৪), `configuration/config_validator.py` (১,৪৩৪); mega Alembic migrations-এর জন্য নতুন migration size cap policy।
11. ~~jsx-a11y burn-down~~ — **public-এ সম্পন্ন:** PR #1375 (merged) ১২টি core rule `error` level-এ তুলেছে; `eslint . --max-warnings=0`-এ ০ error/warning (live যাচাই)। Core mirror-এ শুধু 1-way sync বাকি।
12. **pyproject config-set burn-down** — ১,২০৬ violations (৮৭৭ auto-fixable): `--fix` PR, বাকি manual; তারপর CI gate-এ তোলা।
13. **`except Exception` hot-path audit** — মোট ২,৮৫৮; stream/gateway/llm পথ আগে।
14. **Edge memory embedding fill** — save-path-এ embedding যোগ (core-side async fill অথবা backfill script + schedule) যাতে hybrid search-এর vector leg সক্রিয় হয়। বর্তমানে edge `query_embedding: null` পাঠায় (FTS+recency চলছে)।
15. **`feature_flags` পরিষ্কার** — `mem0_enabled`/`graphiti_enabled`/`e2b_enabled`: হয় সত্যিকারের enable, নয় retire করে accessor সরানো।
16. **e2e সম্প্রসারণ** — ৪ spec/৫২২ লাইন → critical flows (chat streaming, memory MCP, admin gates) কভার করা।
17. **Tiny Brain চালু করা** — Colab train → `evaluate_adapter.py` → `SUPREMEAI_BRAIN_MINILM_ENABLED` চালু (pipeline ready, চালানো বাকি)।

### Manual / Admin (owner-এর হাতে)

- **M1. Production restore drill** — আসল backup থেকে একবার manual restore চালিয়ে প্রমাণ (table counts) সংরক্ষণ; RPO/RTO ঘোষণার আগে এটি জরুরি। Nightly automation আছে, manual drill নেই।
- **M2. Deploy পরিবেশে live যাচাই** — Upstash kill-switch persistence, Redis per-owner limiter, MCP SDK দিয়ে আসল server connect (এখানে fake দিয়ে যাচাই হয়েছে)।
- **M3. Flag triage সিদ্ধান্ত** — P1-2-এর কোন gate default ON হবে (owner decision, তারপর code)।
- **M4. Render deploy যাচাই** — P0-1 dedupe-এর পর blueprint sync সফল কি না দেখা।
- **M5. Release policy সিদ্ধান্ত** — VERSION source-of-truth কোনটা (ফাইল নাকি tag) এবং tagging cadence।
- **M6. CLOSED** — public রেপো `security-scan.yml` typo: সরাসরি যাচাই সম্পন্ন, কোনো কাজ নেই।

## ৫. সৎ সীমা

- Live service (Redis/Postgres/Render/Supabase) sandbox-এ নেই — deploy-time আচরণ প্রমাণিত নয়; সব যাচাই static analysis + unit tests + `gh api`।
- Local clone shallow — পুরো commit-history diff করা যায়নি; #3044-এর পরিধি `gh api` থেকে নেওয়া।
- i18n key গণনা regex-ভিত্তিক (TS object literal keys); runtime-এ missing key-এর fallback আচরণ আলাদা বিষয়।
- Ruff সংখ্যা local ruff version-এ গণনা; CI-এর pinned `ruff==0.14.14`-এ সামান্য ভিন্ন হতে পারে।

## ৬. Live verification সংশোধন (২০২৬-১২-২৯)

`F:\supremeai` + `F:\supremeai-public` (লাইভ কপি) এবং `gh api` দিয়ে এই রিপোর্টের দাবিগুলো যাচাই করে নিচের সংশোধনগুলো করা হয়েছে (উপরের §২/§৩/§৪-এর সংশ্লিষ্ট অংশ আপডেট করা হয়েছে):

- ✅ **P0-1 `render.yaml` dup — ১০০% সত্য** (লাইন ৩৩–৩৭ ও ৭০–৭৮): **এই PR-এ fix করা হয়েছে**।
- ✅ **P1-3 mypy workflow-এ নেই — সত্য**।
- ✅ P1-2 / P2 (flag triage, semantic cache wiring, BLE001/except burn-down, M1 restore drill) — সঠিক; ধাপে ধাপে করা হবে।
- ❌ **P1-5 lockfile**: core-এ commit করা যাবে না (Rule 10; ইচ্ছাকৃত revert ছিল, ভুলক্রমে বাদ পড়েনি)। Lockfile-এর SSOT `supremeai-public` (live-এ ৫৪৪,২৪৯ bytes আছে)।
- ❌ **P2-11 jsx-a11y 146 warnings**: outdated — `supremeai-public` PR #1375 merged; ১২টি core rule `error` level-এ, ০ error/warning (live `eslint.config.js` যাচাই)। Core mirror-এ sync বাকি।
- ⚠️ **P1-4 VERSION/tag**: সংশোধিত — VERSION `ops/ci/sync_versions.py` SSOT gate দ্বারা controlled (gate PASS, surfaces aligned); `v3.0.0-stable` ২০২৬-০৬-২৯-এর পুরনো commit-এর lightweight tag।
- ⚠️ **P1-6 i18n `Example`**: fix `supremeai-public`-এ করতে হবে (Frontend-SSOT), core mirror-এ নয়।
- 🔧 **Bonus fix:** validation-এ ধরা পড়া pre-existing failure — `apps/browser/url_policy.py` বনাম `apps/core/url_policy.py` import-order drift (শুধু `import logging` line 31↔33) byte-identical contract test ভাঙছিল; browser copy core-এর সাথে align করা হয়েছে (125 tests green)।

## ৭. P1 বাস্তবায়ন অবস্থা (২০২৬-১২-২৯ follow-up)

### P1-3 mypy — সম্পন্ন (scoped strict wiring)
- CI step যোগ: `ci-pr.yml` (checks job) + `unified-pipeline.yml` twin — `mypy==1.14.1`, config `apps/core/pyproject.toml` (strict), scope ৭ ফাইল: `llm/distributed_budget.py`, `brain/cloud_kill_switch.py`, `knowledge/context_compaction.py`, `url_policy.py` (core+browser, byte-identical বজায়), `ops/ci/check_opportunistic_audit.py`, `ops/ci/resolve_execution_tier.py` — সব clean।
- সাথে ছোট annotation fixes: cloud_kill_switch Any-return ×২, gateway main.py (handler return annotation, `_noop_attempt` Endpoint/bytes, status walrus), llm_gateway gateway/__init__ annotations, context_compaction dict generics, url_policy network tuple generics।
- **Scope-এর বাইরে (burn-down):** gateway strict ≈৪২২ errors (৫৭ ফাইল), llm_gateway ≈৮৭ — সংখ্যা কমলে scope বাড়বে। নতুন ফাইল scope-এ যোগ করলে একই config-এ clean প্রমাণ করতে হবে।

### P1-2 flag triage — সম্পন্ন (১৬ ON, ৫ OFF ইচ্ছাকৃত)
Importer যাচাইতে দেখা গেছে ২১টির মধ্যে ১৫টির production importer-ই নেই (dormant adoption library; `_feature_enabled()`-এর caller নেই) — flip করলে আজ runtime-এ পরিবর্তন নেই, কিন্তু ভবিষ্যৎ wiring-এ feature ON থাকবে (আগের ৫টির pattern)। Wired `loop_guard` (tool_loop surface) সত্যিকারের ON করা হয়েছে (repeat guard + লেখা 30s tool timeout default সহ)।

**Default ON করা (১৬):** loop_guard (module+surface), skill_catalog, hooks, gap_baseline, repo_map, session_corpus, ts_repo_map, jobs, workspace_context, plan_act, subagent_tree, profiles, session_events, recipes, attachments, schema_catalog।

**ইচ্ছাকৃত OFF রাখা (৫):**
- `SUPREMEAI_CAPABILITY_SEAM_ENABLED` — enforcement seam (#3044); retry_failover/ssot_provider-এ wired, semantics বদলাবে — dedicated rollout দরকার।
- `SUPREMEAI_SANDBOX_RUNNER_ENABLED` — code execution policy।
- `SUPREMEAI_CREDENTIAL_SEAM_ENABLED` (write_only_vault) — credential handling।
- `SUPREMEAI_BRAIN_MINILM_ENABLED` — trained adapter artifact ছাড়া অকার্যকর (P2-17)।
- `SUPREMEAI_TELEMETRY_ENABLED` — consent-based emission; redaction utility গুলো flag ছাড়াই usable।

টেস্ট: `test_adoption_wiring` আপডেট (loop_guard default + spill explicit-off; spill testটি আগের flip থেকে pre-existing ভাঙা ছিল), `test_resilience_flag_defaults`-এ loop_guard surface + dormant module assertions যোগ।

### P2 — পরবর্তী ধাপের নকশা-নোট (এই দফায় কোড নয়, সিদ্ধান্ত-নির্ভর)
- **P2-8 semantic cache:** `SemanticCache.get(prompt, task_type, user_id)` API-তে user scoping আছে, কিন্তু `completion.py`-তে wiring করলে return-shape reconstruction (cache string → gateway response shape), tenant+model+system+temperature scoping, streaming/tool-call exclusion, task-type exclusion (code/reasoning-এ similarity-cache ঝুঁকি) দরকার। ভুল wiring = নীরবে ভুল উত্তর। Dedicated design + fake-DB tests নিয়ে আলাদা PR প্রস্তাবিত।
- **P2-14 embedding fill:** edge save-path embedding ভরে না; core `embed_for_pgvector` (zero-cost) দিয়ে backfill script সম্ভব, কিন্তু schedule (nightly job + secrets) ও dry-run/apply নিরাপত্তা নকশা দরকার। Script + schedule আলাদা PR প্রস্তাবিত।
- **P2-13 except hot-path counts:** stream_chat_sse ৭, gateway main ৭, completion ১২, tool_loop ১, retry_failover ১ — মোটের (২,৮৫৮) বড় অংশ hot-path-এর বাইরে; burn-down hot-path থেকে শুরু করলে ঝুঁকি কম।
