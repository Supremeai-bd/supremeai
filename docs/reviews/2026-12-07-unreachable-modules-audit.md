# Unreachable মডিউল অডিট: প্রতিটা ফাইলের রায় (২০২৬-১২-০৭)

> **প্রশ্ন:** যে ~২০% মডিউল কোনো লাইভ entrypoint থেকে চলে না, সেগুলো কী? চালালে উপকার হবে, নাকি অপ্রয়োজনীয়?
> উপকারী হলে আমাদের কাছে কি এর চেয়ে ভালো বিকল্প আগেই আছে, নাকি এটাই সেরা?
>
> **Base:** `main` @ `e391c8a` · **Branch:** `arena/d98d066c-supremeai` · **টুল:** `scripts/ci/architecture_gap_guardian.py` + এই অডিটের রেফারেন্স/সাদৃশ্য বিশ্লেষণ

## ১. সারসংক্ষেপ

| ধাপ | Unreachable |
|---|---|
| README-তে লেখা পুরনো সংখ্যা | 449 |
| বর্তমান base-এ guardian আবার চালিয়ে | 446 |
| **guardian-এর বাগ ঠিক করার পর (এই branch-এ)** | **437** |

**Guardian বাগ:** package-এর `__init__.py`-তে `from .config import X` থাকলে guardian সেটাকে `browser.runtime.config`-এর বদলে `browser.config` হিসেবে resolve করত।
ফলে `__init__` থেকে re-export হওয়া ৯টা লাইভ মডিউল ভুলভাবে "unreachable" দেখাত: `browser.runtime.{config, content_pruner, cookie_bridge, infinite_scanner, semantic_extractor, session_manager, stealth_profile}` আর `browser.ghost_tower.{auto_login, gemini_web_engine}`।
বাগটা ঠিক করা হয়েছে, self-test-এ নতুন case যোগ হয়েছে, আর generated map ও README নতুন করে লেখা হয়েছে।

### ৪৩৭টা মডিউলের রায়

| রায় | মানে | মডিউল | লাইন |
|---|---|---:|---:|
| 🔵 Wire করুন | উপকারী, আর এর চেয়ে ভালো বিকল্প রেপোতে নেই। CI/শিডিউল/রানটাইমে যুক্ত করুন। | 16 | 3,896 |
| 🟢 আসলে লাইভ | Import graph-এ আগে দেখা যেত না, কিন্তু pre-commit, git hook, shell script, constitution বা SKILL.md entry এটা চালায় (বা এমন মডিউলের dependency)। guardian এখন এগুলো চেনে। | 20 | 7,355 |
| 🟡 ম্যানুয়াল টুল | অপারেটর বা agent দরকারের সময় হাতে চালায় (backup, vault, login, codegen)। রাখুন, runbook-এ লিখে রাখুন। | 35 | 10,567 |
| 🟠 ডুপ্লিকেট | উপকারী কাজ, কিন্তু একই কাজ ইতিমধ্যে লাইভ কোনো টুল বা মডিউল করছে। লাইভটা রাখুন, এটা মুছুন বা তাতে মার্জ করুন। | 213 | 69,985 |
| 🔴 মুছুন | অপ্রয়োজনীয়: deprecated shim, এককালীন মাইগ্রেশন, retired প্ল্যাটফর্ম (Firestore/studio/frontend), ভাঙা পাথ বা কেউ ব্যবহার করে না। | 118 | 31,288 |
| 🟣 রেফারেন্স স্পেক | Executable spec বা উদাহরণ; আসল বাস্তবায়ন অন্য জায়গায় (যেমন TS MCP Tower)। tests/fixtures বা examples-এ সরান, নয়তো মুছুন। | 10 | 2,812 |
| ⚪ প্যাকেজ মার্কার | খালি `__init__.py`। আলাদা সিদ্ধান্ত লাগে না; child module-গুলোর ভাগ্য অনুযায়ী চলবে। | 25 | 44 |
| **মোট** | | **437** | **125,947** |

**মূল কথা:** 331টা মডিউল (101,273 লাইন, unreachable কোডের 80%) নিরাপদে সরানোর প্রার্থী।
এগুলোর কাজ হয় লাইভ কোনো টুল আগেই করছে, নয়তো আর দরকার নেই।
মাত্র **16টা** মডিউল সত্যিকারের অনন্য মূল্য দেয়। এগুলো wire করা উচিত।
আর **20টা** আসলে লাইভ (এর ২টা ব্যাচ ৫-এ ধরা পড়েছে, §১৫); আগে guardian তাদের dispatcher (pre-commit, `.githooks`, `*.sh`, constitution, SKILL.md) দেখত না। এই branch-এ সেটা ঠিক করা হয়েছে।

> **হালনাগাদ (ব্যাচ ১):** এই branch-এ 59টা মডিউল (15,387 লাইন) মুছে ফেলা হয়েছে; এর মধ্যে ২টা খালি package marker (`scripts/docs/__init__.py`, `scripts/tenant/__init__.py`)। পূর্ণ তালিকায় এগুলো ~~কাটা~~ ✂️ চিহ্নিত, আর CSV-তে `status=removed_batch1`। মোছার পর guardian অনুযায়ী unreachable **437 থেকে 378**। বিস্তারিত ১০ নম্বর অংশে।
>
> **হালনাগাদ (ব্যাচ ২–৭):** ব্যাচ ২-এ আরও 31টা (§১২), ব্যাচ ৩-এ 54টা (§১৩), ব্যাচ ৪-এ 35টা (§১৪), ব্যাচ ৫-এ 49টা (§১৫), ব্যাচ ৬-এ 18টা (§১৬) আর ব্যাচ ৭-এ 48টা (§১৭) মডিউল মোছা হয়েছে। এখন unreachable **112** (শুরুতে ছিল 437; §১৮–§২০-এ guard wire হয়েছে)। CSV-তে `status=removed_batch2/3/4/5/6/7`
>
> **হালনাগাদ (ব্যাচ ৮):** DEL তালিকার ১২টা পুনর্যাচাই — ৪টা মোছা, ৮টার আসল caller পাওয়ায় রাখা; `injection_canaries` runtime self-check হিসেবে wire (§২২)। unreachable এখন **101**।
>
> **হালনাগাদ (ব্যাচ ৯):** ৩০টা DUP পুনর্যাচাই — ৬টা মোছা (+৩টা marker), ৭টা আসলে লাইভ; `gateway/agents` drift ratchet অবসর (§২৩)। unreachable এখন **91**।।

## ২. কীভাবে মাপা হয়েছে

1. **Reachability:** guardian-এর import graph (import + router-mount string + importlib + CI/Makefile dispatch)।
2. **লুকানো ব্যবহার:** প্রতিটা ফাইলের নাম ও পাথ পুরো রেপোতে word-boundary দিয়ে খোঁজা হয়েছে, যেমন workflows, `.githooks`, `.pre-commit-config.yaml`, `*.sh`, TS, `rules.yml`, টেস্ট আর ডক। শুধু baseline বা inventory JSON-এ নাম থাকলে সেটাকে ব্যবহার ধরা হয়নি।
3. **বিকল্প খোঁজা:** প্রতিটা unreachable মডিউলের identifier আর docstring-এর TF-IDF সাদৃশ্য সব **reachable** মডিউলের সাথে, আর unreachable মডিউলগুলোর নিজেদের মধ্যেও মাপা হয়েছে। সাদৃশ্য ≥0.6 হলে normalized কোড diff দেখা হয়েছে (যেমন `gateway.routes.commandcenter` আর `core.api.routes.commandcenter` 100% একই)।
4. **ভাঙা কি না:** লেগেসি `backend/` পাথের উল্লেখ গোনা হয়েছে; deprecated/shim চিহ্ন আর অনুপস্থিত ফাইল (`secrets_registry.yaml`, `architecture-rules.yml`, `docs/plans/`, `STATUS.md` …) যাচাই করা হয়েছে।
5. **চালিয়ে দেখা:** সব WIRE প্রার্থী `--help`, `--self-test` বা আসল রান দিয়ে পরীক্ষা করা হয়েছে (নিচের টেবিলে প্রমাণ)।
6. প্রতিটা বিকল্পের নাম স্ক্রিপ্ট দিয়ে যাচাই করা: সেটা রেপোতে আছে আর **reachable**। ব্যতিক্রম শুধু তখন, যখন বিকল্পটা নিজেই রাখার মতো (WIRE/MANUAL/LIVE) মডিউল।

## ৩. 🔵 Wire করুন: উপকারী, আর এটাই সেরা বিকল্প

| অগ্রাধিকার | ফাইল | কেন উপকারী | কীভাবে wire করবেন | প্রমাণ |
|---|---|---|---|---|
| P1 | `scripts/ci/check_mcp_policy_parity.py` | TS Tower বনাম Python MCP policy drift ধরে। চালিয়ে PASS (151 combo, 63 tool) — দুই জায়গায় policy থাকায় দরকারি | infrastructure/mcp-control-plane বা core/config/mcp_policy_schema.json বদলালে CI-তে চালান | চালানো হয়েছে → PASS (151 combo, 63 tool) — ✅ wired: unified-pipeline Tower step (offline, PR #1814) |
| P1 | `scripts/ci/coverage_cache_keys.py` | per-group coverage cache keys — coverage_quality_gate-এর সাথী | coverage_quality_gate-এর সাথে একসাথে wire করুন | `--help` চলে; টেস্ট আছে — ⏸️ স্থগিত: নিজের docstring বলে কেউ consume করে না, `--all` retired planner চায় — coverage job না এলে DEL |
| P1 | `scripts/ci/coverage_quality_gate.py` | CI-তে এখন কোনো coverage মাপা হয় না (--cov নেই); এই tiered gate সেই ঘাটতি পূরণ করে | full-suite job-এ pytest --cov + এই gate চালান | `--help` চলে; core/tests/scripts/test_coverage_quality_gate.py আছে — ⏸️ স্থগিত: CI-তে কোনো --cov রান নেই; আগে nightly full-suite coverage job ও threshold পুনঃমাপ লাগবে |
| P1 | `scripts/ci/tenant_negative_battery.py` | tenant isolation negative-test battery — multi-tenant নিরাপত্তার জন্য গুরুত্বপূর্ণ, live alternative নেই | staging-এর বিপরীতে ops-maintenance-এ সাপ্তাহিক চালান | চলে; `SUPREMEAI_API_URL` + `CUSTOMER_TOKEN` env লাগে — ✅ wired: ops-maintenance `access-control-probes` arm (staging-only) |
| P1 | `scripts/security/idor_runtime_matrix.py` | IDOR/BOLA runtime matrix — static bola_idor_detector-এর runtime পরিপূরক; বিকল্প নেই | staging-এর বিপরীতে tenant_negative_battery-এর সাথে সাপ্তাহিক চালান | চলে; `IDOR_*` env (দুটো test user) লাগে — ✅ wired: ops-maintenance `access-control-probes` arm (staging-only) |
| P2 | `gateway/model_churn_gate.py` | model bump-এ token খরচ >30% বাড়লে ব্লক করে; baseline JSON আছে, টেস্ট আছে, কিন্তু CI-তে চলে না | gateway/model_registry.json বদলালে unified-pipeline-এ চালান | `--help` চলে; `gateway/model_churn_baseline.json` আছে; tests/test_model_churn_gate.py আছে |
| P2 | `scripts/backup/drill_preflight.py` | backup/restore drill preflight (Wave 0.2) — DR runbook-এর ঘাটতি পূরণ করে | db-backup.yml-এর পরে মাসিক restore-drill job হিসেবে চালান | `--self-test` PASS |
| P2 | `scripts/ci/audit_definition_shadowing.py` | একই নামের def দুবার থাকলে ধরে (runtime-এ শেষটাই চলে, বাগ লুকিয়ে থাকে)। চালিয়ে ১১টা আসল finding পাওয়া গেছে, লাইভ admin_sovereignty_guard-এও | DEFAULT_ROOTS-এ backend→core/gateway/browser ঠিক করে lint job-এ ratchet হিসেবে চালান | চালানো হয়েছে → 11 finding (backend/ root না থাকায় শুধু scripts/ স্ক্যান হয়েছে) |
| P2 | `scripts/ci/check_hardcoded_deployment_config.py` | hardcoded deployment URL/ID ধরে। চালিয়ে দেখা গেছে এখনই violation আছে (যেমন examples/*.py-তে onrender.com URL), কিন্তু CI-তে চলে না | unified-pipeline fast-lint-এ যোগ করুন | চালানো হয়েছে → exit 1, এখনই violation আছে |
| P2 | `scripts/deploy/rollback_rehearsal_preflight.py` | rollback rehearsal preflight (Wave 0.6) — rollback lane কখনো মহড়া হয় না | মাসিক ops-maintenance-এ drill_preflight-এর সাথে চালান | `--self-test` PASS |
| P2 | `scripts/eval/cost_per_task.py` | সফল task প্রতি খরচ — free-tier লক্ষ্য মাপার মূল KPI; বিকল্প নেই | evals/golden/run_eval.py-এর পরে nightly রিপোর্টে যোগ করুন | `--self-test` PASS |
| P3 | `browser/runtime/injection_canaries.py` | prompt-injection canary corpus; content_screen এটাকে নথিতে উল্লেখ করে কিন্তু import করে না | browser.runtime.content_screen-এর self-check/টেস্টে import করুন | tests/test_browser_injection_canary.py আছে |
| P3 | `scripts/db/validate_retrieval.py` | retrieval gold-set validation — RAG মানের রিগ্রেশন ধরবে; বিকল্প নেই | evals/golden-এর পাশে nightly চালান | চলে; `psycopg2-binary` লাগে |
| P3 | `scripts/eval/feedback_to_eval.py` | user feedback → sanitized eval case — eval সেট বাড়ানোর একমাত্র পাইপলাইন | সাপ্তাহিক চালিয়ে evals/golden-এ PR খুলুন | `--self-test` PASS |
| P3 | `scripts/ops/zero_cost_capacity_probe.py` | একটা ফ্রি অ্যাকাউন্টে কত ক্ষমতা আছে মাপে — রেপোর মূলমন্ত্রের (free-tier জয়) সাথে সরাসরি মেলে | monitoring.free_tier_watch-এর পাশে সাপ্তাহিক চালান | `--self-test` 11/11 PASS, `--check` চলে |
| P3 | `scripts/scout/run_scout.py` | Ecosystem Scout দৈনিক discovery CLI — core.ecosystem_scout লাইভ কিন্তু চালানোর trigger নেই | ops-maintenance-এ দৈনিক schedule যোগ করুন | চালানো হয়েছে (mock mode) → 2টি recommendation |

## ৪. 🟢 আসলে লাইভ (guardian-এর false positive)

এগুলো মুছবেন না। **এই branch-এ guardian ঠিক করা হয়েছে:** এখন `.pre-commit-config.yaml`, `.githooks/*`, `.github/constitution/rules.yml` আর প্রতিটা skill-এর `SKILL.md`-এর `entry:` লাইভ caller হিসেবে গণ্য হয়। `*.sh` intermediate caller: কোনো লাইভ caller ডাকলে তবেই তার টার্গেট লাইভ। ফলে নিচের ১৮টার সবগুলো এখন reachable। ব্যাচ ৫-এ আরও ২টা যোগ হয়েছে (`from <namespace package> import <submodule>` ফিক্স, §১৫)।

> **রায় সংশোধন:** guardian-এর প্রমাণ দিয়ে আবার যাচাই করতে গিয়ে আগের ১২টা রায় বদলেছে। ৪টা DEL/DUP আসলে লাইভ মডিউলের dependency (`gh_label_ensure`, `group_taxonomy`, `issue_fingerprint`, `mirror_parent_linker`)। আর আগে LIVE বলা ৮টার কোনো আসল caller পাওয়া যায়নি, শুধু মন্তব্যে উল্লেখ: ৫টা MANUAL, `merge_train_rollup` আর `devops/_audit` DEL (rules.yml নিজেই প্রথমটাকে dead বলে), `maintenance/create_issue` DUP।

| ফাইল | কে চালায় |
|---|---|
| `scripts/agents/acquire_role_slot.py` | constitution boot step + session_boot.sh এটা চালায় (agent protocol) |
| `scripts/agents/create_issue.py` | Unified issue creator — constitution gates/template_gate এটাকে canonical বলে |
| `scripts/agents/gh_label_ensure.py` | লাইভ scripts/agents/create_issue.py এটা import করে (constitution-নির্দেশিত issue creator-এর dependency) |
| `scripts/agents/group_taxonomy.py` | লাইভ create_issue.py ও create_group_issue.py এটা import করে |
| `scripts/agents/issue_fingerprint.py` | লাইভ create_issue.py এটা import করে (duplicate-issue fingerprint) |
| `scripts/agents/task_contract_schema.py` | constitution rules.yml-এর task contract schema SSOT |
| `scripts/ci/check_ci_failures.py` | pre-commit ও .githooks/pre-push এটা চালায় |
| `scripts/ci/claim_lease.py` | rules.yml অনুযায়ী claim lease core (Tower watchdog এর সাথে) |
| `scripts/ci/cleanup_stale_branches.py` | rules.yml: branch ডিলিট কেবল এই fail-closed পথে |
| `scripts/ci/create_cross_repo_patch.py` | cross-repo patch helper — rules.yml ও .githooks/pre-push নির্দেশ দেয় |
| `scripts/ci/create_group_issue.py` | rules.yml: group issue এই template দিয়েই বানাতে হবে |
| `scripts/ci/issue_queue_manager.py` | atomic_claim.sh (agent claim protocol) এটা চালায় |
| `scripts/ci/mark_branch_state.py` | rules.yml-এর branch state manager_script |
| `scripts/ci/mirror_parent_linker.py` | লাইভ create_group_issue.py এটা import করে |
| `scripts/ci/scan_secret_logs.py` | pre-commit hook এটা চালায় (browser runtime secret log scan) |
| `scripts/git/auto_sync_main.py` | atomic_claim.sh এটা চালায় (branch drift prevention) |
| `scripts/advanced_analysis/duplicate_logic_detector.py` | লাইভ `scripts/ci/detect_new_duplicates.py` ফাংশনের ভেতরে import করে (ব্যাচ ৫-এর guardian ফিক্স) |
| `scripts/advanced_analysis/importer_graph.py` | লাইভ `duplicate_logic_detector.py` এটা import করে |
| `skills/agent-cadence-dispatcher/scripts/dispatch.py` | skill-এর entry script — skill runtime/agent চালায় (import graph-এ দেখা যায় না) |
| `skills/ai-knowledge-acquisition/scripts/validate_record.py` | skill-এর entry script — skill runtime/agent চালায় (import graph-এ দেখা যায় না) |

## ৫. 🟡 ম্যানুয়াল টুল: রাখুন

| ফাইল | কাজ | পদক্ষেপ |
|---|---|---|
| `browser/ghost_tower/check_cookies_status.py` | লাইভ Gemini web engine-এর cookie স্বাস্থ্য যাচাই (টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন |
| `browser/ghost_tower/ghost_bridge_server.py` | Windows লঞ্চার `browser/ghost_tower/start_gemini_web_chat.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |
| `browser/ghost_tower/launch_manual_login.py` | এককালীন ইন্টারঅ্যাক্টিভ Google login (session refresh-এ লাগে, টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন |
| `browser/ghost_tower/login_helper.py` | Windows লঞ্চার `browser/ghost_tower/1_login_to_gemini.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |
| `browser/ghost_tower/multi_ai_sso_runner.py` | Windows লঞ্চার `browser/ghost_tower/2_login_to_multi_ai.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |
| `browser/ghost_tower/sync_cookies_to_infisical.py` | cookie → Infisical vault export (টেস্ট আছে); session ঘোরাতে লাগে | অপারেটর CLI; চাইলে ops-maintenance-এ schedule |
| `browser/scripts/webbotauth/probe.py` | IETF Web Bot Auth explorer probe (12টি টেস্ট); গবেষণা-লেন | অপারেটর/গবেষণা CLI হিসেবে রাখুন |
| `scripts/agents/agent_identity.py` | agent identity CLI (টেস্ট আছে); rules.yml-এ শুধু মন্তব্যে উল্লেখ | রাখুন; constitution-এ সরাসরি কমান্ড হিসেবে লিখলে guardian লাইভ দেখবে |
| `scripts/agents/credential_manager.py` | scoped JIT credential manager (টেস্ট আছে); agent session-এ হাতে চালানো | অপারেটর/agent CLI হিসেবে রাখুন; dynamic_credential_broker এর সাথে মিলিয়ে ফেলুন |
| `scripts/agents/heartbeat_ping.py` | agent-side heartbeat CLI; শুধু heartbeat_ping.sh (নিজেও অব্যবহৃত) আর মন্তব্যে উল্লেখ | রাখুন; session_boot.sh থেকে ডাকলে লাইভ হবে |
| `scripts/agents/rules_breaker.py` | Red-team/pentest স্ক্যানার (টেস্ট আছে) — মাঝে মাঝে হাতে চালানোর মতো | চাইলে সাপ্তাহিক ops-maintenance-এ যোগ করুন |
| `scripts/audit/system_deep_scan.py` | read-only deep audit scanner (evidence generator) | রাখুন; dated কপিগুলো মুছুন |
| `scripts/audit/system_defect_scan.py` | read-only deep audit scanner (evidence generator) | রাখুন; dated কপিগুলো মুছুন |
| `scripts/bridge/bridge_intake.py` | Bridge v1 intake লাইব্রেরি (টেস্ট import করে); rules.yml-এ শুধু মন্তব্যে উল্লেখ | owner নিশ্চিত করুন কে চালায়; না হলে DEL |
| `scripts/ci/generate_gateway_keys.py` | gateway client key pool তৈরি (টেস্ট আছে) — দরকার হলে হাতে চালানো | অপারেটর CLI হিসেবে রাখুন |
| `scripts/ci/generate_mcp_policy.py` | MCP policy codegen (schema → TS + Python) — schema বদলালে চালাতে হয় | রাখুন; check_mcp_policy_parity CI-তে wire হলে drift ধরা পড়বে |
| `scripts/ci/mcp_registry_publisher.py` | Official MCP Registry-তে publish (টেস্ট আছে) — রিলিজের সময় হাতে | রিলিজ runbook-এ যোগ করুন |
| `scripts/ci/plan_duplicate_refactors.py` | duplicate refactor প্ল্যান জেনারেটর — রিফ্যাক্টর সেশনে কাজের | duplication_guard রিপোর্টের পাশে রাখুন |
| `scripts/db/verify_pgvector.py` | pgvector extension/table যাচাই — DB সেটআপ/মাইগ্রেশনের পরে | DR runbook-এ যোগ করুন |
| `scripts/fixes/fix_sync_supabase_await.py` | AST-ভিত্তিক safe codemod (`await` sync Supabase bug) | রাখুন — একই bug ফিরলে কাজে লাগবে |
| `scripts/knowledge/augment_curriculum_data.py` | Tiny Core Brain curriculum ডেটা প্রস্তুতি (টেস্ট আছে) | মডেল ট্রেনিং সেশনে চালান |
| `scripts/knowledge/convert_curriculum_to_jsonl.py` | Tiny Core Brain curriculum ডেটা প্রস্তুতি (টেস্ট আছে) | মডেল ট্রেনিং সেশনে চালান |
| `scripts/knowledge/ingest_project_docs.py` | project-docs → knowledge ingest (r2, guardian-clean); ops/ কপির সাথে 82% মিল | এটাই রাখুন; scripts/ops/ingest_project_docs.py মুছুন |
| `scripts/maintenance/reindex_ai_memory_embeddings.py` | hash-fallback embedding re-index — embedding মডেল বদলালে লাগে | রাখুন; DB runbook-এ উল্লেখ করুন |
| `scripts/operations/operational_truth_db.py` | Operational Truth DB helper + Tower bridge (slot.tools.ts এটাকে consumer বলে) | একটা CLI-তে একত্র করে রাখুন |
| `scripts/operations/tower_db_bridge.py` | Operational Truth DB helper + Tower bridge (slot.tools.ts এটাকে consumer বলে) | একটা CLI-তে একত্র করে রাখুন |
| `scripts/ops/free_route_policy_tool.py` | SUPREMEAI_FREE_ROUTE_POLICY entry তৈরির অপারেটর টুল — docs/runbooks/web_surfaces.md-এ নথিভুক্ত, এর টেস্ট CI-তে চলে | রাখুন (runbook টুল) |
| `scripts/ops/resource_scraping/scrape.py` | awesome-list scraper SSOT — resource catalog রিফ্রেশে লাগে | রাখুন; resource_collection/* এর বদলে এটাই |
| `scripts/ops/update_cors_hosts.py` | ৩টা Render service-এর CORS/hosts API দিয়ে আপডেট — নতুন domain যোগে লাগে | অপারেটর CLI হিসেবে রাখুন |
| `scripts/pre_push_hook.py` | setup_git_hooks.py-এর ইনস্টল করা pre_push_shared.sh এটা চালায় — তাই হাতে ইনস্টলের উপর নির্ভরশীল | রাখুন; .githooks/pre-push-এর সাথে একীভূত করার কথা ভাবুন |
| `scripts/security/delete_vault_stale_keys.py` | Infisical stale key cleanup | অপারেটর CLI; ops/ duplicate কপি মুছুন |
| `scripts/security/generate_secrets.py` | খালি .env entry-তে secure secret বসায় — নতুন dev setup-এ কাজের | CONTRIBUTING.md-এ উল্লেখ করুন |
| `scripts/security/repair_and_federate_cloudflare.py` | Cloudflare permission repair/federation — অ্যাকাউন্ট সেটআপে লাগে (টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন |
| `scripts/setup_git_hooks.py` | ডেভেলপার একবার হাতে চালিয়ে pre_push_shared.sh hook ইনস্টল করে; কোনো automated caller নেই | CONTRIBUTING-এ উল্লেখ করুন |
| `scripts/supremeai_toolkit/plan_guard.py` | duplicate-plan scanner — নতুন plan যোগের সময় কাজে লাগে | রাখুন; ops.scan_duplicate_plans মুছুন |

## ৬. 🟠 ডুপ্লিকেট: কোন লাইভ বিকল্প আগেই আছে

সবচেয়ে বড় ডুপ্লিকেট গুচ্ছ (প্রথম বিকল্প অনুযায়ী):

| ভালো বিকল্প (রাখুন) | যেগুলো সরানো যায় | লাইন |
|---|---|---:|
| scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check | `scripts/monitoring/capacity_planner.py`, `scripts/monitoring/cost_analyzer.py`, `scripts/monitoring/sla_tracker.py` | 2,314 |
| scripts.ops.feature_parity_sentinel | `scripts/advanced_analysis/api_contract_diff.py`, `scripts/audit/generate_route_consumer_inventory.py`, `scripts/ci/generate_route_client_inventory.py` | 2,268 |
| scripts.ci.merge_gate + ci.pr_queue_consolidation + ci.sync_pr_queue_labels | `scripts/ci/smart_priority_merger.py` | 1,899 |
| scripts.ci.architecture_gap_guardian | ~~`scripts/advanced_analysis/importer_graph.py`~~ (আসলে লাইভ, §১৫), `scripts/audit/find_dead_modules.py` | 1,516 |
| scripts.ci.check_database_schema + core.db_schema_gate | `scripts/advanced_analysis/db_model_drift_checker.py` | 1,453 |
| scripts.advanced_analysis.duplicate_detector + ci.detect_new_duplicates | ~~`scripts/advanced_analysis/duplicate_logic_detector.py`~~ (আসলে লাইভ, §১৫) | 1,303 |
| scripts.ci.sync_to_public_repo + ops.public_mirror_sync | `scripts/ci/federation_satellite_sync.py` | 1,299 |
| scripts.ci.satellite_ci_sentinel | `scripts/ci/federation_ci_watchdog.py` | 1,257 |
| scripts.ops.detect_silent_errors + ci.silent_exception_ratchet | `scripts/advanced_analysis/error_handling_consistency_checker.py` | 1,240 |
| scripts.backup.pg_nightly_backup + db-backup.yml | `scripts/backup/superai_backup_manager.py` | 1,215 |
| scripts.ci.check_migration_safety | `scripts/advanced_analysis/migration_safety_diff.py` | 1,213 |
| scripts.ci.timeout_policy_guard | `scripts/advanced_analysis/endpoint_timeout_auditor.py`, `scripts/ci/audit_resilience_boundaries.py` | 1,196 |
| scripts.ci.contract_codegen_guard + ci.schema_contract | `scripts/advanced_analysis/pydantic_schema_consistency_checker.py` | 1,169 |
| scripts.ci.check_config_control_plane + ci.validate_config_registry | `scripts/advanced_analysis/config_single_source_enforcer.py` | 1,120 |
| scripts.ops.teldrive_upload + ops.git_history_backup | `scripts/backup/backup_telegram.py` | 1,087 |
| scripts.ci.contract_fuzz_guard + ci.openapi_breaking_guard | `scripts/testing/api_contract_validator.py` | 1,074 |
| scripts.quality.self_audit_scan | `scripts/devops/generate_modular_audits.py`, `scripts/devops/run_local_audit.py` | 1,063 |
| scripts.ci.architecture_gap_guardian + ops.wiring_atlas | `scripts/ops/audit_isolated_components.py`, `scripts/ops/audit_isolated_modules_and_capabilities.py`, `scripts/ops/audit_module_wiring.py`, `scripts/ops/audit_underutilized_capabilities.py` | 1,054 |
| scripts.ci.validate_config_registry + core.configuration.config_validator | `scripts/devops/config/cli.py`, `scripts/devops/config/models.py`, `scripts/devops/config/rules.py`, `scripts/devops/config/validators.py` | 1,044 |
| Makefile targets | `scripts/supremeai_toolkit/__main__.py`, `scripts/supremeai_toolkit/cli.py`, `scripts/supremeai_toolkit/harvest.py`, `scripts/supremeai_toolkit/reusability_audit.py`, `scripts/supremeai_toolkit/standalone_check.py` | 1,044 |
| scripts.ci.bump_candidate_probe + ci.py_dep_cve_guard | `scripts/advanced_analysis/dependency_freshness_radar.py` | 1,019 |
| scripts.ci.architecture_gap_guardian + security.find_dead_code | `scripts/advanced_analysis/dead_code_verified_finder.py` | 1,016 |
| scripts.ci.validate_config_registry + ci.generate_env_example --check | `scripts/advanced_analysis/env_var_reconciler.py` | 989 |
| scripts.ci.architecture_gap_guardian (cycle detection সেখানে যোগ করুন) + .importlinter | `scripts/advanced_analysis/circular_import_mapper.py` | 981 |
| scripts.testing.performance_benchmark + scripts/k6 | `scripts/benchmark/superai_load_tester.py` | 945 |
| scripts.ci.run_all_guards + ci.pr_preflight_guard | `scripts/ops/pre_merge_guard.py` | 923 |
| scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation | `scripts/security/auto_secret_rotate.py`, `scripts/security/secrets_rotation_manager.py`, `scripts/security/verify_token_rotation.py` | 891 |
| core.tools.resource_catalog | `scripts/core_engine/multicatalog_search.py`, `scripts/core_engine/tool_ranker.py` | 858 |
| scripts.ops.feature_parity_sentinel + ops.wiring_atlas | `scripts/advanced_analysis/orphan_route_finder.py` | 811 |
| scripts.ops.send_alert | `scripts/maintenance/notify.py`, `scripts/testing/alert_manager.py` | 791 |

_পুরো তালিকা নিচের ৮ নম্বর অংশে।_

## ৭. 🔴 মুছুন: অপ্রয়োজনীয় হওয়ার মূল কারণ

| কারণ | উদাহরণ |
|---|---|
| নিজেই DEPRECATED/shim/tombstone | `scripts/agents/loop_cadence.py`, `scripts/ci/check_required_secrets.py`, `scripts/bots/auto_alert_bot.py`, `browser/browser_session_manager.py` |
| Retired প্ল্যাটফর্ম (Firestore, studio frontend, knip, GitLab, Render CI) | `scripts/backup/auto_firestore_backup.py`, `scripts/ci/check_studio_size_budget.py`, `scripts/ci/knip_ratchet_gate.py`, `scripts/ops/gitlab_mirror_sync.py` |
| এককালীন মাইগ্রেশন, কাজ শেষ | `scripts/migrate_logging_imports.py`, `scripts/ci/migrate_svc_id.py`, `scripts/ci/retire_ops_mirrors.py`, `scripts/ci/probe_live_status_453.py` |
| ভাঙা: যে ফাইল বা ফোল্ডারের উপর নির্ভর করে সেটা আর নেই | `scripts/ci/enforce_circle_boundaries.py` (backend/core/circles), `scripts/governance/lint_plans.py` (docs/plans), `scripts/quality/docs_drift_check.py` (STATUS.md) |
| পুরনো তারিখের snapshot কপি | `scripts/ops/audit/system_deep_scan_2026_09_15.py`, `scripts/ops/audit/system_defect_scan_2026_09_16.py` |
| রেপোর সাথে যুক্ত নয় এমন সাধারণ টেমপ্লেট বা simulated ডেটা | `scripts/security/audit_log_analyzer.py`, `scripts/monitoring/superai_cpu_monitor.py`, `scripts/i18n/rtl_support_checker.py` |

## ৮. পূর্ণ তালিকা: ৪৩৭টা মডিউলের প্রতিটার রায়

কলাম: **টেস্ট** = কোনো টেস্ট ফাইল এটা উল্লেখ করে · **backend/** = পুরনো `backend/` লেআউটের উল্লেখ কতবার (বেশি হলে ভাঙা থাকার সম্ভাবনা বেশি)।
একই তথ্য CSV-তেও আছে: [`2026-12-07-unreachable-modules-audit.csv`](./2026-12-07-unreachable-modules-audit.csv)।


### `browser/` (2টা: 🟠 ডুপ্লিকেট 1, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 1 | `browser/browser_session_manager.py` | 9 | 🔴 মুছুন | পুরনো re-export shim; আসল SSOT core-এ চলে গেছে | core.browser_session_manager |  |  |
| 2 | ~~`browser/playwright_manager.py`~~ ✂️ | 104 | 🟠 ডুপ্লিকেট | core.playwright_manager-এর হুবহু কপি (99% মিল) | core.playwright_manager |  |  |

### `browser/gateway/` (2টা: 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 3 | `browser/gateway/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | খালি package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 4 | `browser/gateway/prompt_injection.py` | 8 | 🔴 মুছুন | 8 লাইনের re-export shim, কোনো কোড বা টেস্ট import করে না | gateway.prompt_injection (live) |  |  |

### `browser/ghost_tower/` (9টা: 🟡 ম্যানুয়াল টুল 3, 🟠 ডুপ্লিকেট 5, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 5 | ~~`browser/ghost_tower/browser_auth.py`~~ ✂️ | 5 | 🔴 মুছুন | শুধু `import *` facade, কেউ import করে না | browser.ghost_tower (auto_login/login_helper সরাসরি) |  |  |
| 6 | `browser/ghost_tower/check_cookies_status.py` | 108 | 🟡 ম্যানুয়াল টুল | লাইভ Gemini web engine-এর cookie স্বাস্থ্য যাচাই (টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন | ✅ |  |
| 7 | ~~`browser/ghost_tower/check_status.py`~~ ✂️ | 55 | 🟠 ডুপ্লিকেট | check_cookies_status-এর পুরনো, ছোট ভার্সন | browser.ghost_tower.check_cookies_status |  |  |
| 8 | ~~`browser/ghost_tower/cookie_sync_scheduler.py`~~ ✂️ | 91 | 🟠 ডুপ্লিকেট | শুধু sleep-loop wrapper; শিডিউলিং cron/workflow-এর কাজ | browser.ghost_tower.sync_cookies_to_infisical + ops-maintenance schedule |  |  |
| 9 | `browser/ghost_tower/ghost_bridge_server.py` | 381 | 🟡 ম্যানুয়াল টুল | Windows লঞ্চার `browser/ghost_tower/start_gemini_web_chat.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |  |  |
| 10 | `browser/ghost_tower/launch_manual_login.py` | 65 | 🟡 ম্যানুয়াল টুল | এককালীন ইন্টারঅ্যাক্টিভ Google login (session refresh-এ লাগে, টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন | ✅ |  |
| 11 | `browser/ghost_tower/login_helper.py` | 81 | 🟡 ম্যানুয়াল টুল | Windows লঞ্চার `browser/ghost_tower/1_login_to_gemini.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |  |  |
| 12 | `browser/ghost_tower/multi_ai_sso_runner.py` | 382 | 🟡 ম্যানুয়াল টুল | Windows লঞ্চার `browser/ghost_tower/2_login_to_multi_ai.bat` দিয়ে অপারেটর হাতে চালায় (লোকাল ব্রাউজার লগইন) | রাখুন; runbook-এ লিখে রাখুন |  |  |
| 13 | `browser/ghost_tower/sync_cookies_to_infisical.py` | 209 | 🟡 ম্যানুয়াল টুল | cookie → Infisical vault export (টেস্ট আছে); session ঘোরাতে লাগে | অপারেটর CLI; চাইলে ops-maintenance-এ schedule | ✅ |  |

### `browser/runtime/` (1টা: 🔵 Wire করুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 14 | `browser/runtime/injection_canaries.py` | 175 | 🔵 Wire করুন | prompt-injection canary corpus; content_screen এটাকে নথিতে উল্লেখ করে কিন্তু import করে না | browser.runtime.content_screen-এর self-check/টেস্টে import করুন | ✅ |  |

### `browser/scripts/` (1টা: 🟡 ম্যানুয়াল টুল 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 15 | `browser/scripts/webbotauth/probe.py` | 693 | 🟡 ম্যানুয়াল টুল | IETF Web Bot Auth explorer probe (12টি টেস্ট); গবেষণা-লেন | অপারেটর/গবেষণা CLI হিসেবে রাখুন | ✅ |  |

### `gateway/` (5টা: 🔵 Wire করুন 1, 🟠 ডুপ্লিকেট 2, 🔴 মুছুন 1, 🟣 রেফারেন্স স্পেক 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 16 | ~~`gateway/capability_router.py`~~ ✂️ | 116 | 🟠 ডুপ্লিকেট | gateway.main-এ hook আছে কিন্তু কেউ inject করে না; লাইভ app অন্য pool/arbiter ব্যবহার করে | gateway.service.pool + gateway.service.route_arbiter | ✅ |  |
| 17 | `gateway/gateway_shield_reference.py` | 234 | 🟣 রেফারেন্স স্পেক | Rules 18-22-এর executable spec; আসল gateway অন্যত্র লাইভ | gateway.service.app (টেস্ট রাখতে চাইলে tests/fixtures-এ সরান) | ✅ |  |
| 18 | `gateway/model_churn_gate.py` | 215 | 🔵 Wire করুন | model bump-এ token খরচ >30% বাড়লে ব্লক করে; baseline JSON আছে, টেস্ট আছে, কিন্তু CI-তে চলে না | gateway/model_registry.json বদলালে unified-pipeline-এ চালান | ✅ |  |
| 19 | ~~`gateway/run_local_gateway.py`~~ ✂️ | 26 | 🔴 মুছুন | লোকাল-only launcher, 127.0.0.1-এ বাঁধা, .env.secrets পড়ে | Dockerfile CMD: infisical_bootstrap + gateway.service.app |  |  |
| 20 | ~~`gateway/serve.py`~~ ✂️ | 98 | 🟠 ডুপ্লিকেট | #336-এর পুরনো ASGI entrypoint; production এখন gateway.service.app | gateway.service.app (Dockerfile CMD) | ✅ |  |

### `gateway/agents/` (15টা: 🟠 ডুপ্লিকেট 12, 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 21 | `gateway/agents/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | খালি package marker | child module-এর সাথে সিদ্ধান্ত | ✅ |  |
| 22 | ~~`gateway/agents/external_agents/__init__.py`~~ ✂️ | 13 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 23 | ~~`gateway/agents/external_agents/channels/__init__.py`~~ ✂️ | 7 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 24 | ~~`gateway/agents/external_agents/contracts/__init__.py`~~ ✂️ | 17 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 25 | ~~`gateway/agents/external_agents/control/__init__.py`~~ ✂️ | 17 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 26 | ~~`gateway/agents/external_agents/control/job_api.py`~~ ✂️ | 160 | 🟠 ডুপ্লিকেট | core-এর হুবহু কপি (98% মিল) | core.external_agents.control.job_api |  |  |
| 27 | ~~`gateway/agents/external_agents/control/router.py`~~ ✂️ | 204 | 🟠 ডুপ্লিকেট | core.external_agents mirror; core.api.routes-এর external agents router লাইভ | core.external_agents.control (core router) | ✅ |  |
| 28 | ~~`gateway/agents/external_agents/control/state_manager.py`~~ ✂️ | 419 | 🟠 ডুপ্লিকেট | core-এর হুবহু কপি (100% মিল) | core.external_agents.control.state_manager |  |  |
| 29 | ~~`gateway/agents/external_agents/providers/__init__.py`~~ ✂️ | 11 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 30 | ~~`gateway/agents/external_agents/verification/__init__.py`~~ ✂️ | 22 | 🟠 ডুপ্লিকেট | core.external_agents-এর পুরনো mirror (backend/ যুগের কপি) | core.external_agents.* |  |  |
| 31 | ~~`gateway/agents/external_agents/verification/pr_manager.py`~~ ✂️ | 228 | 🟠 ডুপ্লিকেট | core-এর হুবহু কপি (100% মিল) | core.external_agents.verification.pr_manager |  |  |
| 32 | `gateway/agents/runner/agent_runner.py` | 706 | 🟠 ডুপ্লিকেট | 8-step runner-এর পুরনো 705-লাইন ভার্সন; core-এ 1120-লাইনের নতুন ভার্সন আছে | core.runner.agent_runner | ✅ |  |
| 33 | ~~`gateway/agents/runner_service.py`~~ ✂️ | 264 | 🔴 মুছুন | পুরনো runner-এর জন্য আলাদা microservice; deploy target নেই | core.worker / core.services.worker |  |  |
| 34 | `gateway/agents/workers/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | খালি package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 35 | `gateway/agents/workers/synaptic_dream.py` | 184 | 🟠 ডুপ্লিকেট | core-এর হুবহু কপি (99% মিল) | core.workers.synaptic_dream |  | 1 |

### `gateway/contracts/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 36 | `gateway/contracts/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | খালি package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `gateway/routes/` (3টা: 🟠 ডুপ্লিকেট 3)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 37 | ~~`gateway/routes/admin_dashboard/__init__.py`~~ ✂️ | 528 | 🟠 ডুপ্লিকেট | core.api.routes.admin_dashboard-এর কপি (99% মিল) | core.api.routes.admin_dashboard |  |  |
| 38 | ~~`gateway/routes/browser/__init__.py`~~ ✂️ | 276 | 🟠 ডুপ্লিকেট | core.api.routes.browser-এর কপি (99% মিল) | core.api.routes.browser |  |  |
| 39 | ~~`gateway/routes/commandcenter/__init__.py`~~ ✂️ | 181 | 🟠 ডুপ্লিকেট | core.api.routes.commandcenter-এর হুবহু কপি | core.api.routes.commandcenter |  |  |

### `gateway/service/` (1টা: 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 40 | ~~`gateway/service/router.py`~~ ✂️ | 4 | 🔴 মুছুন | ৪ লাইনের registry, কেউ import করে না | gateway.service.providers | ✅ |  |

### `scripts/` (3টা: 🟢 আসলে লাইভ 2, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 41 | ~~`scripts/migrate_logging_imports.py`~~ ✂️ | 37 | 🔴 মুছুন | এককালীন logging import migration — কাজ শেষ | — |  | 1 |
| 42 | `scripts/pre_push_hook.py` | 12 | 🟡 ম্যানুয়াল টুল | setup_git_hooks.py-এর ইনস্টল করা pre_push_shared.sh এটা চালায় — তাই হাতে ইনস্টলের উপর নির্ভরশীল | রাখুন; .githooks/pre-push-এর সাথে একীভূত করার কথা ভাবুন |  |  |
| 43 | `scripts/setup_git_hooks.py` | 29 | 🟡 ম্যানুয়াল টুল | ডেভেলপার একবার হাতে চালিয়ে pre_push_shared.sh hook ইনস্টল করে; কোনো automated caller নেই | CONTRIBUTING-এ উল্লেখ করুন |  |  |

### `scripts/advanced_analysis/` (19টা: 🟢 আসলে লাইভ 2, 🟠 ডুপ্লিকেট 15, 🔴 মুছুন 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 44 | ~~`scripts/advanced_analysis/agent_capability_registry_sync.py`~~ ✂️ | 994 | 🔴 মুছুন | registry sync-এর কাজ core.agent_registry + slot drift check করে; ব্যবহারকারী নেই | core.agent_registry |  | 10 |
| 45 | ~~`scripts/advanced_analysis/api_contract_diff.py`~~ ✂️ | 1244 | 🟠 ডুপ্লিকেট | frontend↔backend contract diff; frontend এখন public repo-তে | scripts.ops.feature_parity_sentinel |  | 1 |
| 46 | ~~`scripts/advanced_analysis/bengali_i18n_completeness_checker.py`~~ ✂️ | 762 | 🟠 ডুপ্লিকেট | বাংলা i18n গ্যাপ চেকার | scripts.ci.check_i18n_keys |  | 1 |
| 47 | ~~`scripts/advanced_analysis/circular_import_mapper.py`~~ ✂️ | 981 | 🟠 ডুপ্লিকেট | circular import ম্যাপ; import graph ইতিমধ্যে guardian বানায় | scripts.ci.architecture_gap_guardian (cycle detection সেখানে যোগ করুন) + .importlinter |  | 2 |
| 48 | ~~`scripts/advanced_analysis/config_single_source_enforcer.py`~~ ✂️ | 1120 | 🟠 ডুপ্লিকেট | config single-source enforcement | scripts.ci.check_config_control_plane + ci.validate_config_registry |  | 3 |
| 49 | ~~`scripts/advanced_analysis/db_model_drift_checker.py`~~ ✂️ | 1453 | 🟠 ডুপ্লিকেট | DB model vs migration drift | scripts.ci.check_database_schema + core.db_schema_gate |  | 2 |
| 50 | ~~`scripts/advanced_analysis/dead_code_verified_finder.py`~~ ✂️ | 1016 | 🟠 ডুপ্লিকেট | নিজেই DEPRECATED চিহ্নিত dead-code finder | scripts.ci.architecture_gap_guardian + security.find_dead_code |  | 1 |
| 51 | ~~`scripts/advanced_analysis/dependency_freshness_radar.py`~~ ✂️ | 1019 | 🟠 ডুপ্লিকেট | dependency freshness | scripts.ci.bump_candidate_probe + ci.py_dep_cve_guard |  | 3 |
| 52 | `scripts/advanced_analysis/duplicate_logic_detector.py` | 1303 | 🟢 আসলে লাইভ | detect_new_duplicates-এর lazy import | রাখুন (§১৫) | ✅ | 1 |
| 53 | ~~`scripts/advanced_analysis/endpoint_timeout_auditor.py`~~ ✂️ | 1036 | 🟠 ডুপ্লিকেট | endpoint timeout audit | scripts.ci.timeout_policy_guard |  | 2 |
| 54 | ~~`scripts/advanced_analysis/env_var_reconciler.py`~~ ✂️ | 989 | 🟠 ডুপ্লিকেট | env var reconciliation | scripts.ci.validate_config_registry + ci.generate_env_example --check | ✅ | 1 |
| 55 | ~~`scripts/advanced_analysis/error_handling_consistency_checker.py`~~ ✂️ | 1240 | 🟠 ডুপ্লিকেট | error handling consistency | scripts.ops.detect_silent_errors + ci.silent_exception_ratchet | ✅ | 1 |
| 56 | `scripts/advanced_analysis/hardcode_config_scanner.py` | 279 | 🟠 ডুপ্লিকেট | hardcoded config স্ক্যান | scripts.ci.check_config_control_plane |  | 2 |
| 57 | `scripts/advanced_analysis/importer_graph.py` | 1036 | 🟢 আসলে লাইভ | duplicate_logic_detector-এর dependency | রাখুন (§১৫) |  | 2 |
| 58 | ~~`scripts/advanced_analysis/llm_cost_projector.py`~~ ✂️ | 1185 | 🔴 মুছুন | স্ট্যাটিক কোড থেকে আনুমানিক LLM খরচ — আসল খরচ runtime-এ মাপা হয় | core.cost_guard + scripts/eval/cost_per_task.py | ✅ | 1 |
| 59 | ~~`scripts/advanced_analysis/migration_safety_diff.py`~~ ✂️ | 1213 | 🟠 ডুপ্লিকেট | migration safety diff | scripts.ci.check_migration_safety | ✅ | 1 |
| 60 | ~~`scripts/advanced_analysis/orphan_route_finder.py`~~ ✂️ | 811 | 🟠 ডুপ্লিকেট | orphan route finder | scripts.ops.feature_parity_sentinel + ops.wiring_atlas |  | 1 |
| 61 | ~~`scripts/advanced_analysis/pydantic_schema_consistency_checker.py`~~ ✂️ | 1169 | 🟠 ডুপ্লিকেট | pydantic schema consistency | scripts.ci.contract_codegen_guard + ci.schema_contract | ✅ | 1 |
| 62 | ~~`scripts/advanced_analysis/secret_rotation_reminder.py`~~ ✂️ | 735 | 🟠 ডুপ্লিকেট | secret rotation reminder | scripts.ci.secret_hygiene_guard |  |  |

### `scripts/agents/` (50টা: 🟢 আসলে লাইভ 5, 🟡 ম্যানুয়াল টুল 2, 🟠 ডুপ্লিকেট 21, 🔴 মুছুন 21, 🟣 রেফারেন্স স্পেক 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 63 | ~~`scripts/agents/a2a_messaging_bus.py`~~ ✂️ | 266 | 🔴 মুছুন | A2A wakeup bus; Tower mailbox আগেই আছে, কেউ চালায় না | core.agent_mailbox + core.api.routes.mesh_mailbox | ✅ |  |
| 64 | `scripts/agents/acquire_role_slot.py` | 515 | 🟢 আসলে লাইভ | constitution boot step + session_boot.sh এটা চালায় (agent protocol) | guardian-এ .sh/constitution dispatcher যোগ করুন | ✅ |  |
| 65 | ~~`scripts/agents/agent_dashboard.py`~~ ✂️ | 575 | 🔴 মুছুন | টার্মিনাল ড্যাশবোর্ড; Admin dashboard/mission control লাইভ | scripts.ci.mission_control_status + core.api.routes.admin_dashboard | ✅ |  |
| 66 | `scripts/agents/agent_identity.py` | 919 | 🟡 ম্যানুয়াল টুল | agent identity CLI (টেস্ট আছে); rules.yml-এ শুধু মন্তব্যে উল্লেখ | রাখুন; constitution-এ সরাসরি কমান্ড হিসেবে লিখলে guardian লাইভ দেখবে | ✅ |  |
| 67 | ~~`scripts/agents/agent_trace.py`~~ ✂️ | 440 | 🔴 মুছুন | trace→eval→learning v1; continuous loop + solution memory এটা ঢেকে দিয়েছে | scripts.agents.agent_solution_memory + agents.continuous_agent_loop | ✅ |  |
| 68 | `scripts/agents/automation_watchdog.py` | 295 | 🟠 ডুপ্লিকেট | automation watchdog | scripts.ci.schedule_watchdog + ci.pipeline_failure_register | ✅ |  |
| 69 | ~~`scripts/agents/capability_lookup.py`~~ ✂️ | 116 | 🟠 ডুপ্লিকেট | capability lookup | core.ecosystem_scout.gap_analyzer + core.capability_discovery |  |  |
| 70 | `scripts/agents/check_slot_registry_drift.py` | 229 | 🟠 ডুপ্লিকেট | slot registry drift | core.agent_registry + MCP Tower slot tools |  | 1 |
| 71 | ~~`scripts/agents/claim_ttl_expirer.py`~~ ✂️ | 220 | 🟠 ডুপ্লিকেট | claim TTL expiry; Tower claim-expiry watchdog এটা করে (rules.yml-এ superseded লেখা) | MCP Tower claim-expiry watchdog + ops-maintenance 'Reconcile issue claims' | ✅ |  |
| 72 | ~~`scripts/agents/context_graph_resolver.py`~~ ✂️ | 561 | 🔴 মুছুন | knowledge graph token-diet (S13); কেউ চালায় না | scripts.agents.smart_context_selector + ci.sync_graph_to_memory |  |  |
| 73 | `scripts/agents/create_blocker_issue.py` | 351 | 🟠 ডুপ্লিকেট | create_issue.py-তে একীভূত হয়েছে (#2841) | scripts.agents.create_issue --type blocker |  |  |
| 74 | ~~`scripts/agents/create_discovery_issue.py`~~ ✂️ | 385 | 🟠 ডুপ্লিকেট | create_issue.py-তে একীভূত হয়েছে (#2841) | scripts.agents.create_issue --type discovery | ✅ |  |
| 75 | `scripts/agents/create_issue.py` | 876 | 🟢 আসলে লাইভ | Unified issue creator — constitution gates/template_gate এটাকে canonical বলে | guardian-এ constitution dispatcher যোগ করুন | ✅ |  |
| 76 | `scripts/agents/credential_bootstrap.py` | 251 | 🟠 ডুপ্লিকেট | fresh agent-এর vault.env বানায় | scripts.runtime.infisical_bootstrap |  |  |
| 77 | `scripts/agents/credential_manager.py` | 621 | 🟡 ম্যানুয়াল টুল | scoped JIT credential manager (টেস্ট আছে); agent session-এ হাতে চালানো | অপারেটর/agent CLI হিসেবে রাখুন; dynamic_credential_broker এর সাথে মিলিয়ে ফেলুন | ✅ |  |
| 78 | ~~`scripts/agents/dispatch_browser_task.py`~~ ✂️ | 250 | 🔴 মুছুন | IPC bridge CLI; browser কাজ এখন Tower/browser satellite API দিয়ে | core.api.routes.browser |  |  |
| 79 | `scripts/agents/dispatch_task_all_agents.py` | 163 | 🔴 মুছুন | সব agent-কে START_TASK পাঠায় — anti-stampede নীতির বিরোধী | scripts.agents.continuous_agent_loop (queue-driven) |  | 1 |
| 80 | ~~`scripts/agents/dynamic_credential_broker.py`~~ ✂️ | 274 | 🟠 ডুপ্লিকেট | credential_manager-এর সাথে একই কাজ | scripts.agents.credential_manager |  |  |
| 81 | ~~`scripts/agents/dynamic_naming.py`~~ ✂️ | 247 | 🟠 ডুপ্লিকেট | branch/PR নাম বানানো | scripts.agents.continuous_agent_loop / Tower bridge naming |  |  |
| 82 | ~~`scripts/agents/ecosystem_learning.py`~~ ✂️ | 156 | 🔴 মুছুন | ecosystem learning loop (#3187) — v1, কেউ চালায় না | core.ecosystem_scout + scripts/scout |  |  |
| 83 | `scripts/agents/ecosystem_scout_reference.py` | 745 | 🟣 রেফারেন্স স্পেক | S10 Scout agent-এর reference implementation | core.ecosystem_scout (আসল) + agents.scout_extractor |  |  |
| 84 | ~~`scripts/agents/execution_bridge.py`~~ ✂️ | 174 | 🔴 মুছুন | task envelope execution bridge (plan draft) | core.runner.agent_runner |  |  |
| 85 | ~~`scripts/agents/execution_executor.py`~~ ✂️ | 157 | 🔴 মুছুন | task envelope execution bridge (plan draft) | core.runner.agent_runner |  |  |
| 86 | ~~`scripts/agents/genai_export.py`~~ ✂️ | 251 | 🟠 ডুপ্লিকেট | GenAI semconv export | core.observability.telemetry |  |  |
| 87 | `scripts/agents/gh_label_ensure.py` | 137 | 🟢 আসলে লাইভ | লাইভ scripts/agents/create_issue.py এটা import করে (constitution-নির্দেশিত issue creator-এর dependency) | রাখুন; আগের DEL রায় ভুল ছিল |  |  |
| 88 | `scripts/agents/group_taxonomy.py` | 323 | 🟢 আসলে লাইভ | লাইভ create_issue.py ও create_group_issue.py এটা import করে | রাখুন; আগের DEL রায় ভুল ছিল |  |  |
| 89 | `scripts/agents/heartbeat_ping.py` | 232 | 🟡 ম্যানুয়াল টুল | agent-side heartbeat CLI; শুধু heartbeat_ping.sh (নিজেও অব্যবহৃত) আর মন্তব্যে উল্লেখ | রাখুন; session_boot.sh থেকে ডাকলে লাইভ হবে |  |  |
| 90 | `scripts/agents/incident_fingerprint.py` | 202 | 🟠 ডুপ্লিকেট | incident fingerprint | core.failure_fingerprint | ✅ |  |
| 91 | ~~`scripts/agents/inventory_lint.py`~~ ✂️ | 310 | 🔴 মুছুন | capability inventory lint, CI-তে নেই | scripts.ci.guard_inventory |  | 3 |
| 92 | `scripts/agents/issue_fingerprint.py` | 275 | 🟢 আসলে লাইভ | লাইভ create_issue.py এটা import করে (duplicate-issue fingerprint) | রাখুন; আগের DUP রায় ভুল ছিল |  |  |
| 93 | ~~`scripts/agents/issue_revalidator.py`~~ ✂️ | 308 | 🔴 মুছুন | issue revalidator — চালানো হয় না | scripts.ci.closure_live_state_gate |  |  |
| 94 | ~~`scripts/agents/learning_feedback.py`~~ ✂️ | 143 | 🔴 মুছুন | learning feedback (plan draft) | scripts.agents.agent_solution_memory |  |  |
| 95 | ~~`scripts/agents/loop_cadence.py`~~ ✂️ | 20 | 🔴 মুছুন | নিজেই DEPRECATED tombstone (#3573) | scripts.agents.continuous_agent_loop |  |  |
| 96 | ~~`scripts/agents/loop_common.py`~~ ✂️ | 69 | 🔴 মুছুন | loop helper, কেউ import করে না | scripts.agents.loop_v1 |  |  |
| 97 | ~~`scripts/agents/mcp_presence_tracker.py`~~ ✂️ | 117 | 🟠 ডুপ্লিকেট | MCP presence tracker | MCP Tower presence/heartbeat (TS) |  |  |
| 98 | ~~`scripts/agents/pr_lifecycle_guard.py`~~ ✂️ | 489 | 🟠 ডুপ্লিকেট | PR lifecycle guard | scripts.ci.pr_preflight_guard + ci.pr_landing_age_guard | ✅ |  |
| 99 | ~~`scripts/agents/priority_queue_ledger.py`~~ ✂️ | 336 | 🟠 ডুপ্লিকেট | priority queue ledger | scripts.ci.sync_pr_queue_labels + ci.pr_queue_consolidation |  |  |
| 100 | `scripts/agents/role_registry.py` | 246 | 🟠 ডুপ্লিকেট | role registry | scripts.agents.role_trigger_matrix |  |  |
| 101 | ~~`scripts/agents/router.py`~~ ✂️ | 104 | 🔴 মুছুন | autonomy router compatibility shim | core.ai_routing | ✅ |  |
| 102 | `scripts/agents/rules_breaker.py` | 983 | 🟡 ম্যানুয়াল টুল | Red-team/pentest স্ক্যানার (টেস্ট আছে) — মাঝে মাঝে হাতে চালানোর মতো | চাইলে সাপ্তাহিক ops-maintenance-এ যোগ করুন | ✅ | 2 |
| 103 | `scripts/agents/scope_gate.py` | 212 | 🟠 ডুপ্লিকেট | claim-time customer isolation | .github/scripts/constitution/gates.py (claim gate) | ✅ | 1 |
| 104 | `scripts/agents/self_healing_reporter.py` | 337 | 🟠 ডুপ্লিকেট | CI ফেইল থেকে issue বানায় | scripts.ci.pipeline_failure_register | ✅ |  |
| 105 | ~~`scripts/agents/skill_effectiveness_report.py`~~ ✂️ | 29 | 🔴 মুছুন | 29 লাইনের রিপোর্ট, ইনপুট ফাইল কেউ লেখে না | scripts.agents.skill_bundle |  |  |
| 106 | ~~`scripts/agents/smart_dispatcher.py`~~ ✂️ | 371 | 🟠 ডুপ্লিকেট | 5-layer dispatcher | scripts.agents.dynamic_router + agents.continuous_agent_loop |  | 1 |
| 107 | `scripts/agents/task_contract_schema.py` | 290 | 🟢 আসলে লাইভ | constitution rules.yml-এর task contract schema SSOT | guardian-এ constitution dispatcher যোগ করুন | ✅ |  |
| 108 | ~~`scripts/agents/validate_pr_metadata.py`~~ ✂️ | 222 | 🟠 ডুপ্লিকেট | PR metadata validation | scripts.ci.pr_preflight_guard + ci.issue_template_guard | ✅ |  |
| 109 | ~~`scripts/agents/web_agent_worker.py`~~ ✂️ | 808 | 🔴 মুছুন | সাধারণ multi-tab web agent worker — browser satellite আগেই আছে | browser.swarm_browser + browser.browser_agent |  | 1 |
| 110 | ~~`scripts/agents/web_intent_engine.py`~~ ✂️ | 330 | 🔴 মুছুন | selector-free web intent engine — কেউ ব্যবহার করে না | browser.semantic_dom + browser.action_cascade |  |  |
| 111 | ~~`scripts/agents/web_session_client.py`~~ ✂️ | 212 | 🟠 ডুপ্লিকেট | web session AI client CLI | core.web_ai_session_bridge |  | 1 |
| 112 | ~~`scripts/agents/zai_browser_worker.py`~~ ✂️ | 195 | 🔴 মুছুন | Z.ai web UI scraping worker — ToS ঝুঁকি, কেউ চালায় না | gateway.service.providers (API-ভিত্তিক) |  |  |

### `scripts/ai/` (14টা: 🟠 ডুপ্লিকেট 7, 🔴 মুছুন 6, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 113 | ~~`scripts/ai/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত | ✅ |  |
| 114 | ~~`scripts/ai/baseline_commands.py`~~ ✂️ | 61 | 🔴 মুছুন | baseline command registry validator — registry কেউ ব্যবহার করে না | scripts.ci.run_all_guards |  |  |
| 115 | ~~`scripts/ai/bias_detector.py`~~ ✂️ | 329 | 🔴 মুছুন | সাধারণ bias detector টেমপ্লেট, রেপোর সাথে যুক্ত নয় | core.agents.governance.bias_detection_agent | ✅ | 1 |
| 116 | ~~`scripts/ai/change_impact_detector.py`~~ ✂️ | 123 | 🟠 ডুপ্লিকেট | changed-file impact preflight | scripts.ci.pr_preflight_guard |  | 1 |
| 117 | ~~`scripts/ai/drift_checks.py`~~ ✂️ | 68 | 🟠 ডুপ্লিকেট | route/env/deploy drift checks | scripts.ci.check_render_config_drift + ci.check_config_control_plane |  | 1 |
| 118 | ~~`scripts/ai/evidence_bundle.py`~~ ✂️ | 61 | 🟠 ডুপ্লিকেট | CI evidence manifest | scripts.ci.publish_ci_attestation + ci.render_deploy_attestation |  |  |
| 119 | ~~`scripts/ai/feature_store_sync.py`~~ ✂️ | 423 | 🔴 মুছুন | feature store sync — feature store নেই | — |  | 1 |
| 120 | ~~`scripts/ai/memory_read.py`~~ ✂️ | 123 | 🟠 ডুপ্লিকেট | AI memory read/write CLI (Phase C) | MCP Tower memory tools + core.memory |  | 2 |
| 121 | ~~`scripts/ai/memory_write.py`~~ ✂️ | 169 | 🟠 ডুপ্লিকেট | AI memory read/write CLI (Phase C) | MCP Tower memory tools + core.memory |  | 2 |
| 122 | ~~`scripts/ai/model_drift_detector.py`~~ ✂️ | 362 | 🔴 মুছুন | সাধারণ model drift টেমপ্লেট | scripts.advanced_analysis.embedding_drift_detector | ✅ | 1 |
| 123 | ~~`scripts/ai/model_version_manager.py`~~ ✂️ | 536 | 🔴 মুছুন | নিজের SQLite model registry — আসল registry gateway/model_registry.json | gateway/model_registry.json + ci.bump_candidate_probe | ✅ | 1 |
| 124 | ~~`scripts/ai/prompt_injection_tester.py`~~ ✂️ | 303 | 🟠 ডুপ্লিকেট | prompt injection tester | browser.runtime.injection_canaries + gateway.prompt_injection টেস্ট | ✅ | 1 |
| 125 | ~~`scripts/ai/repository_metadata_index.py`~~ ✂️ | 62 | 🟠 ডুপ্লিকেট | repo metadata index | scripts.ops.generate_script_index + ci.generate_module_capability_matrix |  |  |
| 126 | ~~`scripts/ai/sandboxed_repair.py`~~ ✂️ | 52 | 🔴 মুছুন | temp workspace-এ patch apply — CI/bridge নিজেই এটা করে | scripts.ci.apply_cross_repo_patch |  |  |

### `scripts/audit/` (6টা: 🟡 ম্যানুয়াল টুল 2, 🟠 ডুপ্লিকেট 3, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 127 | `scripts/audit/__init__.py` | 2 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 128 | ~~`scripts/audit/find_dead_modules.py`~~ ✂️ | 480 | 🟠 ডুপ্লিকেট | dead module auditor | scripts.ci.architecture_gap_guardian |  | 9 |
| 129 | ~~`scripts/audit/find_duplicates.py`~~ ✂️ | 281 | 🟠 ডুপ্লিকেট | নিজেই DEPRECATED; backend/ path-এর জন্য লেখা | scripts.ci.detect_new_duplicates + ci.duplication_guard |  | 1 |
| 130 | ~~`scripts/audit/generate_route_consumer_inventory.py`~~ ✂️ | 749 | 🟠 ডুপ্লিকেট | route→frontend consumer inventory | scripts.ops.feature_parity_sentinel |  | 3 |
| 131 | `scripts/audit/system_deep_scan.py` | 311 | 🟡 ম্যানুয়াল টুল | read-only deep audit scanner (evidence generator) | রাখুন; dated কপিগুলো মুছুন |  | 3 |
| 132 | `scripts/audit/system_defect_scan.py` | 279 | 🟡 ম্যানুয়াল টুল | read-only deep audit scanner (evidence generator) | রাখুন; dated কপিগুলো মুছুন |  |  |

### `scripts/backup/` (6টা: 🔵 Wire করুন 1, 🟠 ডুপ্লিকেট 2, 🔴 মুছুন 3)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 133 | ~~`scripts/backup/auto_cross_cloud_replicate.py`~~ ✂️ | 328 | 🔴 মুছুন | Firestore cross-cloud replicate — production DB এখন Supabase | scripts.backup.pg_nightly_backup |  |  |
| 134 | `scripts/backup/auto_firestore_backup.py` | 262 | 🔴 মুছুন | Firestore cross-cloud replicate — production DB এখন Supabase | scripts.backup.pg_nightly_backup |  |  |
| 135 | ~~`scripts/backup/backup_telegram.py`~~ ✂️ | 1087 | 🟠 ডুপ্লিকেট | Telegram backup vault — CI-তে TelDrive upload আগেই চলে | scripts.ops.teldrive_upload + ops.git_history_backup |  | 5 |
| 136 | ~~`scripts/backup/create_desktop_backup.py`~~ ✂️ | 444 | 🔴 মুছুন | লোকাল ডেস্কটপ backup — ব্যক্তিগত মেশিন-নির্ভর | scripts.ops.git_history_backup |  | 2 |
| 137 | `scripts/backup/drill_preflight.py` | 260 | 🔵 Wire করুন | backup/restore drill preflight (Wave 0.2) — DR runbook-এর ঘাটতি পূরণ করে | db-backup.yml-এর পরে মাসিক restore-drill job হিসেবে চালান |  |  |
| 138 | `scripts/backup/superai_backup_manager.py` | 1215 | 🟠 ডুপ্লিকেট | সাধারণ backup manager | scripts.backup.pg_nightly_backup + db-backup.yml |  | 3 |

### `scripts/benchmark/` (3টা: 🟠 ডুপ্লিকেট 2, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 139 | ~~`scripts/benchmark/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 140 | ~~`scripts/benchmark/perf_benchmark.py`~~ ✂️ | 71 | 🟠 ডুপ্লিকেট | 71 লাইনের benchmark | scripts.testing.performance_benchmark |  |  |
| 141 | ~~`scripts/benchmark/superai_load_tester.py`~~ ✂️ | 945 | 🟠 ডুপ্লিকেট | LLM endpoint load tester | scripts.testing.performance_benchmark + scripts/k6 |  |  |

### `scripts/billing/` (4টা: 🟠 ডুপ্লিকেট 2, 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 142 | `scripts/billing/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত | ✅ |  |
| 143 | ~~`scripts/billing/fraud_detector.py`~~ ✂️ | 423 | 🔴 মুছুন | Firestore-ভিত্তিক fraud detector টেমপ্লেট | core.services.billing + core.models.transaction_ledger | ✅ | 2 |
| 144 | `scripts/billing/quota_enforcer.py` | 452 | 🟠 ডুপ্লিকেট | quota enforcer — billing tier SSOT লাইভ | core.services.billing.pricing_tiers_ssot + core.cost_guard | ✅ | 2 |
| 145 | ~~`scripts/billing/usage_reporter.py`~~ ✂️ | 431 | 🟠 ডুপ্লিকেট | usage reporter | core.models.transaction_ledger + core.services.billing | ✅ | 2 |

### `scripts/bots/` (2টা: 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 146 | `scripts/bots/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 147 | ~~`scripts/bots/auto_alert_bot.py`~~ ✂️ | 232 | 🔴 মুছুন | নিজেই DEPRECATED (Admin God Control Center দিয়ে প্রতিস্থাপিত) | core.admin_god + ops.send_alert |  |  |

### `scripts/bridge/` (1টা: 🟢 আসলে লাইভ 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 148 | `scripts/bridge/bridge_intake.py` | 1317 | 🟡 ম্যানুয়াল টুল | Bridge v1 intake লাইব্রেরি (টেস্ট import করে); rules.yml-এ শুধু মন্তব্যে উল্লেখ | owner নিশ্চিত করুন কে চালায়; না হলে DEL | ✅ |  |

### `scripts/ci/` (109টা: 🔵 Wire করুন 6, 🟢 আসলে লাইভ 9, 🟡 ম্যানুয়াল টুল 4, 🟠 ডুপ্লিকেট 59, 🔴 মুছুন 31)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 149 | ~~`scripts/ci/architecture_query.py`~~ ✂️ | 51 | 🔴 মুছুন | architecture query CLI (51 লাইন) | scripts.ci.architecture_gap_guardian --json |  |  |
| 150 | ~~`scripts/ci/ast_core.py`~~ ✂️ | 125 | 🔴 মুছুন | tree-sitter AST engine — কেউ import করে না | stdlib ast (Python built-in) |  |  |
| 151 | ~~`scripts/ci/audit_broad_exceptions.py`~~ ✂️ | 83 | 🟠 ডুপ্লিকেট | broad exception রিপোর্ট | scripts.ci.silent_exception_ratchet + ruff BLE001 |  | 1 |
| 152 | `scripts/ci/audit_definition_shadowing.py` | 328 | 🔵 Wire করুন | একই নামের def দুবার থাকলে ধরে (runtime-এ শেষটাই চলে, বাগ লুকিয়ে থাকে)। চালিয়ে ১১টা আসল finding পাওয়া গেছে, লাইভ admin_sovereignty_guard-এও | DEFAULT_ROOTS-এ backend→core/gateway/browser ঠিক করে lint job-এ ratchet হিসেবে চালান |  | 1 |
| 153 | ~~`scripts/ci/audit_resilience_boundaries.py`~~ ✂️ | 160 | 🟠 ডুপ্লিকেট | resilience boundary রিপোর্ট | scripts.ci.timeout_policy_guard |  | 1 |
| 154 | ~~`scripts/ci/audit_suite.py`~~ ✂️ | 380 | 🔴 মুছুন | constitutional layer-order audit (#2682) — CI-তে নেই | scripts.ci.validate_constitution_governance | ✅ | 16 |
| 155 | `scripts/ci/auto_bridge_pr_opener.py` | 368 | 🟠 ডুপ্লিকেট | ingress PR opener | scripts.ci.apply_cross_repo_patch + bridge landing watchdog | ✅ |  |
| 156 | ~~`scripts/ci/auto_escalate_priority.py`~~ ✂️ | 146 | 🔴 মুছুন | auto priority escalation (#2573) — কেউ চালায় না | scripts.ci.sync_pr_queue_labels |  |  |
| 157 | ~~`scripts/ci/autonomous_audit.py`~~ ✂️ | 250 | 🟠 ডুপ্লিকেট | repo-wide quality/security audit | scripts.quality.self_audit_scan + ci.security_gate | ✅ |  |
| 158 | ~~`scripts/ci/build_manual_task_report.py`~~ ✂️ | 106 | 🟠 ডুপ্লিকেট | manual release task রিপোর্ট | scripts.ci.owner_action_queue_guard |  |  |
| 159 | ~~`scripts/ci/build_quality_evidence.py`~~ ✂️ | 60 | 🔴 মুছুন | report-only quality inventory (60 লাইন) | scripts.ci.generate_audit_summary |  |  |
| 160 | ~~`scripts/ci/build_release_evidence.py`~~ ✂️ | 74 | 🟠 ডুপ্লিকেট | release evidence bundle | scripts.ci.production_release_gate + ci.publish_ci_attestation | ✅ | 1 |
| 161 | ~~`scripts/ci/build_status_proof.py`~~ ✂️ | 131 | 🟠 ডুপ্লিকেট | STATUS.md proof stamper | scripts.ci.tracker_freshness |  | 1 |
| 162 | ~~`scripts/ci/capability_integration_gate.py`~~ ✂️ | 33 | 🔴 মুছুন | 33 লাইনের খালি gate | scripts.ci.generate_module_capability_matrix |  | 1 |
| 163 | ~~`scripts/ci/check_any_budget.py`~~ ✂️ | 112 | 🔴 মুছুন | frontend `any` budget — frontend এই রেপোতে নেই (retired studio) | supremeai-public রেপোতে রাখুন |  |  |
| 164 | `scripts/ci/check_ci_failures.py` | 136 | 🟢 আসলে লাইভ | pre-commit ও .githooks/pre-push এটা চালায় | guardian-এ pre-commit/githooks dispatcher যোগ করুন | ✅ |  |
| 165 | `scripts/ci/check_hardcoded_deployment_config.py` | 536 | 🔵 Wire করুন | hardcoded deployment URL/ID ধরে। চালিয়ে দেখা গেছে এখনই violation আছে (যেমন examples/*.py-তে onrender.com URL), কিন্তু CI-তে চলে না | unified-pipeline fast-lint-এ যোগ করুন | ✅ | 2 |
| 166 | `scripts/ci/check_mcp_policy_parity.py` | 213 | 🔵 Wire করুন | TS Tower বনাম Python MCP policy drift ধরে। চালিয়ে PASS (151 combo, 63 tool) — দুই জায়গায় policy থাকায় দরকারি | infrastructure/mcp-control-plane বা core/config/mcp_policy_schema.json বদলালে CI-তে চালান | ✅ | 1 |
| 167 | `scripts/ci/check_required_secrets.py` | 24 | 🔴 মুছুন | নিজেই DEPRECATED shim (#1092) | scripts.ci.check_frontend_secrets / ci.secret_tools.guard |  |  |
| 168 | ~~`scripts/ci/check_service_topology.py`~~ ✂️ | 119 | 🟠 ডুপ্লিকেট | service topology checker | scripts.ci.service_entrypoint_census + ci.render_mesh_parity |  |  |
| 169 | ~~`scripts/ci/check_studio_size_budget.py`~~ ✂️ | 80 | 🔴 মুছুন | studio bundle size — studio retired | supremeai-public রেপো |  |  |
| 170 | ~~`scripts/ci/circle_architecture_gate.py`~~ ✂️ | 82 | 🔴 মুছুন | ভাঙা: একটা backend/core/circles খোঁজে, অন্যটা architecture-rules.yml — দুটোই রেপোতে নেই | দরকার হলে .importlinter-এ core.circles contract যোগ করুন |  |  |
| 171 | `scripts/ci/claim_lease.py` | 407 | 🟢 আসলে লাইভ | rules.yml অনুযায়ী claim lease core (Tower watchdog এর সাথে) | guardian-এ constitution dispatcher যোগ করুন |  |  |
| 172 | ~~`scripts/ci/cleanup_group_branches.py`~~ ✂️ | 215 | 🟠 ডুপ্লিকেট | group branch cleanup | scripts.ci.cleanup_stale_branches |  |  |
| 173 | `scripts/ci/cleanup_stale_branches.py` | 160 | 🟢 আসলে লাইভ | rules.yml: branch ডিলিট কেবল এই fail-closed পথে | guardian-এ constitution dispatcher যোগ করুন | ✅ |  |
| 174 | ~~`scripts/ci/compose_touching_declaration.py`~~ ✂️ | 79 | 🔴 মুছুন | atomic_claim.sh-এর জন্য touching-declaration composer — atomic_claim.sh এটা কল করে না | scripts/ci/atomic_claim.sh --files |  |  |
| 175 | ~~`scripts/ci/config_registry_evidence.py`~~ ✂️ | 99 | 🟠 ডুপ্লিকেট | config registry evidence (83% কোড মিল) | scripts.ci.check_config_contract |  | 3 |
| 176 | ~~`scripts/ci/controller_evidence_verify.py`~~ ✂️ | 197 | 🔴 মুছুন | controller evidence verifier (plan draft) | scripts.ci.publish_ci_attestation |  |  |
| 177 | ~~`scripts/ci/coverage_cache_keys.py`~~ ✂️ | 298 | 🔴 মুছুন (§২০.৩, §২১) | per-group coverage cache keys — coverage_quality_gate-এর সাথী | coverage_quality_gate-এর সাথে একসাথে wire করুন | ✅ |  |
| 178 | `scripts/ci/coverage_quality_gate.py` | 206 | 🔵 Wire করুন | CI-তে এখন কোনো coverage মাপা হয় না (--cov নেই); এই tiered gate সেই ঘাটতি পূরণ করে | full-suite job-এ pytest --cov + এই gate চালান | ✅ | 1 |
| 179 | `scripts/ci/create_cross_repo_patch.py` | 118 | 🟢 আসলে লাইভ | cross-repo patch helper — rules.yml ও .githooks/pre-push নির্দেশ দেয় | guardian-এ githooks/constitution dispatcher যোগ করুন | ✅ |  |
| 180 | `scripts/ci/create_group_issue.py` | 262 | 🟢 আসলে লাইভ | rules.yml: group issue এই template দিয়েই বানাতে হবে | guardian-এ constitution dispatcher যোগ করুন |  | 1 |
| 181 | ~~`scripts/ci/detect_changed_tests.py`~~ ✂️ | 221 | 🟠 ডুপ্লিকেট | changed tests detection | scripts.ci.full_suite_ratchet_gate / ci.pr_preflight_guard |  | 14 |
| 182 | ~~`scripts/ci/detect_deploy_targets.py`~~ ✂️ | 324 | 🟠 ডুপ্লিকেট | deploy target detection | scripts.ci.plan_render_deploys |  | 1 |
| 183 | ~~`scripts/ci/enforce_circle_boundaries.py`~~ ✂️ | 52 | 🔴 মুছুন | ভাঙা: একটা backend/core/circles খোঁজে, অন্যটা architecture-rules.yml — দুটোই রেপোতে নেই | দরকার হলে .importlinter-এ core.circles contract যোগ করুন |  | 1 |
| 184 | ~~`scripts/ci/federation_ci_watchdog.py`~~ ✂️ | 1257 | 🟠 ডুপ্লিকেট | federation CI watchdog | scripts.ci.satellite_ci_sentinel | ✅ |  |
| 185 | ~~`scripts/ci/federation_dispatch.py`~~ ✂️ | 237 | 🟠 ডুপ্লিকেট | federation dispatch core | scripts.ci.hourly_satellite_batcher |  |  |
| 186 | `scripts/ci/federation_satellite_sync.py` | 1299 | 🟠 ডুপ্লিকেট | satellite sync | scripts.ci.sync_to_public_repo + ops.public_mirror_sync | ✅ |  |
| 187 | ~~`scripts/ci/generate_changelog.py`~~ ✂️ | 120 | 🔴 মুছুন | weekly CHANGELOG.auto.md — ফাইলটাই রেপোতে নেই | release notes / CHANGELOG.md |  |  |
| 188 | `scripts/ci/generate_gateway_keys.py` | 223 | 🟡 ম্যানুয়াল টুল | gateway client key pool তৈরি (টেস্ট আছে) — দরকার হলে হাতে চালানো | অপারেটর CLI হিসেবে রাখুন | ✅ |  |
| 189 | `scripts/ci/generate_mcp_policy.py` | 188 | 🟡 ম্যানুয়াল টুল | MCP policy codegen (schema → TS + Python) — schema বদলালে চালাতে হয় | রাখুন; check_mcp_policy_parity CI-তে wire হলে drift ধরা পড়বে |  |  |
| 190 | ~~`scripts/ci/generate_route_client_inventory.py`~~ ✂️ | 275 | 🟠 ডুপ্লিকেট | route→client inventory | scripts.ops.feature_parity_sentinel |  | 2 |
| 191 | `scripts/ci/generate_route_graph.py` | 74 | 🟠 ডুপ্লিকেট | route graph/inventory/topology generator | scripts.ops.wiring_atlas + ci.generate_domain_dependency_graph |  |  |
| 192 | `scripts/ci/generate_route_inventory.py` | 64 | 🟠 ডুপ্লিকেট | route graph/inventory/topology generator | scripts.ops.wiring_atlas + ci.generate_domain_dependency_graph |  | 2 |
| 193 | ~~`scripts/ci/generate_status_proof.py`~~ ✂️ | 367 | 🟠 ডুপ্লিকেট | STATUS.md proof stamper | scripts.ci.tracker_freshness |  | 3 |
| 194 | `scripts/ci/generate_topology_mermaid.py` | 35 | 🟠 ডুপ্লিকেট | route graph/inventory/topology generator | scripts.ops.wiring_atlas + ci.generate_domain_dependency_graph |  |  |
| 195 | ~~`scripts/ci/generate_types.py`~~ ✂️ | 518 | 🟠 ডুপ্লিকেট | OpenAPI → TS/Python type generation | scripts.ci.contract_codegen_guard |  |  |
| 196 | ~~`scripts/ci/graph_health_audit.py`~~ ✂️ | 428 | 🔴 মুছুন | ecosystem graph health — graph কেউ লেখে না | scripts.ci.sync_graph_to_memory |  | 1 |
| 197 | ~~`scripts/ci/group_closeout_janitor.py`~~ ✂️ | 315 | 🟠 ডুপ্লিকেট | group closeout janitor | scripts.ci.nightly_repo_hygiene | ✅ |  |
| 198 | `scripts/ci/health_incident_plane_guard.py` | 341 | 🟠 ডুপ্লিকেট | health incident-plane guard (54% মিল) | scripts.ci.hollow_read_guard |  |  |
| 199 | `scripts/ci/issue_queue_manager.py` | 481 | 🟢 আসলে লাইভ | atomic_claim.sh (agent claim protocol) এটা চালায় | guardian-এ .sh dispatcher যোগ করুন | ✅ |  |
| 200 | ~~`scripts/ci/issue_router.py`~~ ✂️ | 167 | 🟠 ডুপ্লিকেট | issue auto-label/prioritize | scripts.ci.sync_pr_queue_labels + issue forms | ✅ | 2 |
| 201 | ~~`scripts/ci/knip_ratchet_gate.py`~~ ✂️ | 169 | 🔴 মুছুন | knip (JS dead-code) gate — এই রেপোতে JS frontend নেই | supremeai-public রেপো |  |  |
| 202 | ~~`scripts/ci/knip_summarize.py`~~ ✂️ | 77 | 🔴 মুছুন | knip (JS dead-code) gate — এই রেপোতে JS frontend নেই | supremeai-public রেপো |  |  |
| 203 | ~~`scripts/ci/ledger_check.py`~~ ✂️ | 265 | 🔴 মুছুন | task outcome ledger validator — ledger ফাইল নেই | scripts.ci.verify_decision_records |  |  |
| 204 | ~~`scripts/ci/live_pr_auditor.py`~~ ✂️ | 162 | 🟠 ডুপ্লিকেট | open PR auditor | scripts.ci.pr_preflight_guard + ci.pr_landing_age_guard | ✅ |  |
| 205 | `scripts/ci/mark_branch_state.py` | 212 | 🟢 আসলে লাইভ | rules.yml-এর branch state manager_script | guardian-এ constitution dispatcher যোগ করুন |  |  |
| 206 | ~~`scripts/ci/mcp_conformance_selftest.py`~~ ✂️ | 153 | 🟠 ডুপ্লিকেট | MCP conformance self-test | scripts.ci.mcp_tower_conformance_probe |  |  |
| 207 | `scripts/ci/mcp_registry_publisher.py` | 171 | 🟡 ম্যানুয়াল টুল | Official MCP Registry-তে publish (টেস্ট আছে) — রিলিজের সময় হাতে | রিলিজ runbook-এ যোগ করুন | ✅ |  |
| 208 | ~~`scripts/ci/merge_policy.py`~~ ✂️ | 57 | 🟠 ডুপ্লিকেট | merge policy loader | scripts.ci.merge_gate |  |  |
| 209 | ~~`scripts/ci/merge_train_rollup.py`~~ ✂️ | 600 | 🔴 মুছুন | rules.yml নিজেই (লাইন ~657) একে 'dead script' বলে; কোনো caller নেই | মুছুন, সাথে tests/test_merge_train_rollup.py | ✅ |  |
| 210 | ~~`scripts/ci/migrate_svc_id.py`~~ ✂️ | 61 | 🔴 মুছুন | এককালীন migration স্ক্রিপ্ট — কাজ শেষ | — |  |  |
| 211 | ~~`scripts/ci/migration_safety_diff.py`~~ ✂️ | 19 | 🔴 মুছুন | delegation shim | scripts.ci.check_migration_safety | ✅ |  |
| 212 | ~~`scripts/ci/mirror_issue_to_open.py`~~ ✂️ | 254 | 🟠 ডুপ্লিকেট | CI failure → public issue mirror | scripts.ci.pipeline_failure_register + cross-repo-issue-sync.yml |  |  |
| 213 | `scripts/ci/mirror_parent_linker.py` | 213 | 🟢 আসলে লাইভ | লাইভ create_group_issue.py এটা import করে | রাখুন; আগের DUP রায় ভুল ছিল |  |  |
| 214 | ~~`scripts/ci/mutation_lease.py`~~ ✂️ | 433 | 🔴 মুছুন | remote mutation lease (#4200 draft) — কেউ ব্যবহার করে না | scripts.ci.owner_approval |  |  |
| 215 | `scripts/ci/plan_duplicate_refactors.py` | 232 | 🟡 ম্যানুয়াল টুল | duplicate refactor প্ল্যান জেনারেটর — রিফ্যাক্টর সেশনে কাজের | duplication_guard রিপোর্টের পাশে রাখুন |  |  |
| 216 | ~~`scripts/ci/pr_archive_indexer.py`~~ ✂️ | 294 | 🟠 ডুপ্লিকেট | PR archive indexer | scripts.ci.ingest_pr_knowledge | ✅ |  |
| 217 | ~~`scripts/ci/pr_conflict_check.py`~~ ✂️ | 127 | 🟠 ডুপ্লিকেট | PR conflict pre-check | .github/actions/pr-merge-conflict-check |  |  |
| 218 | ~~`scripts/ci/pr_patch_recorder.py`~~ ✂️ | 483 | 🟠 ডুপ্লিকেট | PR patch recorder | scripts.ci.ingest_pr_knowledge + ci.publish_ci_attestation | ✅ |  |
| 219 | ~~`scripts/ci/probe_live_status_453.py`~~ ✂️ | 293 | 🔴 মুছুন | নির্দিষ্ট issue #453-এর এককালীন probe | scripts.ci.fleet_contract_probe |  |  |
| 220 | ~~`scripts/ci/production_certification.py`~~ ✂️ | 467 | 🟠 ডুপ্লিকেট | production certification gate | scripts.ci.production_release_gate |  |  |
| 221 | ~~`scripts/ci/production_mismatch_gate.py`~~ ✂️ | 97 | 🟠 ডুপ্লিকেট | production-critical vs advisory classifier | scripts.ci.generate_audit_summary + ci.production_release_gate |  |  |
| 222 | ~~`scripts/ci/project_health_check.py`~~ ✂️ | 698 | 🟠 ডুপ্লিকেট | project health checker | scripts.ops.master_health_check + quality.self_audit_scan |  | 5 |
| 223 | ~~`scripts/ci/reconcile_secrets_registry.py`~~ ✂️ | 164 | 🟠 ডুপ্লিকেট | secrets registry reconcile | scripts.ci.build_secret_registry + ci.check_secret_parity |  | 1 |
| 224 | ~~`scripts/ci/record_merge_learning.py`~~ ✂️ | 203 | 🟠 ডুপ্লিকেট | merge learning recorder | scripts.ci.ingest_pr_knowledge + ci.decision_records |  |  |
| 225 | ~~`scripts/ci/release_acceptance_gate.py`~~ ✂️ | 83 | 🟠 ডুপ্লিকেট | release acceptance gate | scripts.ci.production_release_gate |  |  |
| 226 | `scripts/ci/render_build_budget_guard.py` | 247 | 🟠 ডুপ্লিকেট | Render build budget (57% মিল) | scripts.ci.render_build_quota_guard | ✅ |  |
| 227 | ~~`scripts/ci/render_deploy_preflight.py`~~ ✂️ | 260 | 🟠 ডুপ্লিকেট | Render deploy preflight | scripts.ci.deploy_preflight_guard + core.services.render_preflight_service | ✅ |  |
| 228 | ~~`scripts/ci/render_recheck_scheduler.py`~~ ✂️ | 58 | 🟠 ডুপ্লিকেট | Render cooldown recheck scheduler | core.services.render_preflight_service + ops-maintenance schedule |  |  |
| 229 | ~~`scripts/ci/retire_ops_mirrors.py`~~ ✂️ | 302 | 🔴 মুছুন | ops/ mirror twins retire করার এককালীন টুল — কাজ শেষ | scripts.ci.mirror_drift_guard | ✅ |  |
| 230 | ~~`scripts/ci/run_face_tests.py`~~ ✂️ | 38 | 🔴 মুছুন | pin test subset runner (38 লাইন) | pytest -k / ci.full_suite_ratchet_gate | ✅ |  |
| 231 | `scripts/ci/scan_secret_logs.py` | 80 | 🟢 আসলে লাইভ | pre-commit hook এটা চালায় (browser runtime secret log scan) | guardian-এ pre-commit dispatcher যোগ করুন | ✅ |  |
| 232 | ~~`scripts/ci/schedule_render_rechecks.py`~~ ✂️ | 35 | 🟠 ডুপ্লিকেট | Render cooldown recheck scheduler | core.services.render_preflight_service + ops-maintenance schedule | ✅ |  |
| 233 | ~~`scripts/ci/security_headers_checker.py`~~ ✂️ | 92 | 🟠 ডুপ্লিকেট | security headers checker | scripts.ops.zap_passive_production |  | 1 |
| 234 | `scripts/ci/self_healing_reporter.py` | 209 | 🟠 ডুপ্লিকেট | self-healing board reporter | scripts.ci.pipeline_failure_register | ✅ |  |
| 235 | `scripts/ci/service_latency_probe.py` | 89 | 🟠 ডুপ্লিকেট | service latency probe | scripts.ci.secondary_service_probes + ops.master_health_check | ✅ |  |
| 236 | ~~`scripts/ci/smart_priority_merger.py`~~ ✂️ | 1899 | 🟠 ডুপ্লিকেট | 1,899 লাইনের priority merger (রেপোর অন্যতম বড় ফাইল) | scripts.ci.merge_gate + ci.pr_queue_consolidation + ci.sync_pr_queue_labels | ✅ | 4 |
| 237 | `scripts/ci/staggered_rolling_train.py` | 420 | 🟠 ডুপ্লিকেট | staggered rolling train | scripts.ci.hourly_satellite_batcher | ✅ |  |
| 238 | `scripts/ci/stale_claim_releaser.py` | 283 | 🟠 ডুপ্লিকেট | 30-min stale claim releaser | MCP Tower claim-expiry watchdog + ci.claim_lease | ✅ |  |
| 239 | ~~`scripts/ci/task_dashboard.py`~~ ✂️ | 274 | 🟠 ডুপ্লিকেট | task dashboard | scripts.ci.mission_control_status | ✅ |  |
| 240 | `scripts/ci/tenant_negative_battery.py` | 89 | 🔵 Wire করুন | tenant isolation negative-test battery — multi-tenant নিরাপত্তার জন্য গুরুত্বপূর্ণ, live alternative নেই | staging-এর বিপরীতে ops-maintenance-এ সাপ্তাহিক চালান |  |  |
| 241 | ~~`scripts/ci/transit_prune.py`~~ ✂️ | 226 | 🔴 মুছুন | ephemeral transit pipeline prune — transit pipeline আর নেই | scripts.ci.purge_stale_workflow_runs | ✅ |  |
| 242 | ~~`scripts/ci/transit_prune_cli.py`~~ ✂️ | 85 | 🔴 মুছুন | ephemeral transit pipeline prune — transit pipeline আর নেই | scripts.ci.purge_stale_workflow_runs |  |  |
| 243 | ~~`scripts/ci/validate_capability_inventory.py`~~ ✂️ | 119 | 🔴 মুছুন | hand-curated capability inventory validator — inventory এখন generated | scripts.ci.generate_module_capability_matrix |  |  |
| 244 | ~~`scripts/ci/validate_ci_runner_sha.py`~~ ✂️ | 60 | 🔴 মুছুন | Render CI runner SHA validation — Render CI নিষ্ক্রিয় (README) | scripts.ci.runner_hierarchy_guard |  |  |
| 245 | `scripts/ci/validate_frontend_build.py` | 109 | 🔴 মুছুন | frontend build validator — frontend এই রেপোতে নেই | supremeai-public রেপো | ✅ |  |
| 246 | ~~`scripts/ci/validate_links.py`~~ ✂️ | 394 | 🟠 ডুপ্লিকেট | markdown link validator (৩টা কপি; দুটো 100% একই) | scripts.ci.docs_link_integrity_guard |  |  |
| 247 | ~~`scripts/ci/validate_md_links.py`~~ ✂️ | 204 | 🟠 ডুপ্লিকেট | markdown link validator (৩টা কপি; দুটো 100% একই) | scripts.ci.docs_link_integrity_guard |  |  |
| 248 | ~~`scripts/ci/validate_md_links_seq04.py`~~ ✂️ | 179 | 🟠 ডুপ্লিকেট | markdown link validator (৩টা কপি; দুটো 100% একই) | scripts.ci.docs_link_integrity_guard |  |  |
| 249 | ~~`scripts/ci/validate_route_registry.py`~~ ✂️ | 82 | 🟠 ডুপ্লিকেট | router registry validator | scripts.ci.wiring_integrity_guard + core router mount hygiene tests |  |  |
| 250 | `scripts/ci/validate_router_imports.py` | 253 | 🟠 ডুপ্লিকেট | router registry validator | scripts.ci.wiring_integrity_guard + core router mount hygiene tests |  | 1 |
| 251 | ~~`scripts/ci/vault_hygiene_check.py`~~ ✂️ | 296 | 🟠 ডুপ্লিকেট | registry-driven vault probe, কিন্তু secrets_registry.yaml রেপোতে নেই — চালিয়ে দেখা গেছে FileNotFoundError | scripts.ci.secret_hygiene_guard + ci.build_secret_registry |  |  |
| 252 | ~~`scripts/ci/vault_push_missing.py`~~ ✂️ | 75 | 🔴 মুছুন | নির্দিষ্ট ১৫টা secret push করার এককালীন স্ক্রিপ্ট | scripts.ci.secret_hygiene_guard |  |  |
| 253 | ~~`scripts/ci/verify_api_contract.py`~~ ✂️ | 160 | 🟠 ডুপ্লিকেট | frontend↔backend API contract verifier | scripts.ops.feature_parity_sentinel + ci.openapi_breaking_guard |  |  |
| 254 | ~~`scripts/ci/verify_canonical_startup.py`~~ ✂️ | 103 | 🟠 ডুপ্লিকেট | canonical startup verification | scripts.ci.service_entrypoint_census + .github/actions/health-probe |  | 4 |
| 255 | ~~`scripts/ci/verify_ci_attestation.py`~~ ✂️ | 114 | 🟠 ডুপ্লিকেট | CI attestation verifier (52% মিল) | scripts.ci.publish_ci_attestation |  |  |
| 256 | ~~`scripts/ci/verify_frontend_build_contract.py`~~ ✂️ | 231 | 🔴 মুছুন | frontend build validator — frontend এই রেপোতে নেই | supremeai-public রেপো |  |  |
| 257 | ~~`scripts/ci/verify_preflight_evidence.py`~~ ✂️ | 66 | 🟠 ডুপ্লিকেট | preflight evidence verifier | scripts.ci.deploy_preflight_guard |  |  |

### `scripts/core_engine/` (3টা: 🟠 ডুপ্লিকেট 2, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 258 | `scripts/core_engine/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 259 | ~~`scripts/core_engine/multicatalog_search.py`~~ ✂️ | 405 | 🟠 ডুপ্লিকেট | multi-catalog tool search | core.tools.resource_catalog |  |  |
| 260 | ~~`scripts/core_engine/tool_ranker.py`~~ ✂️ | 453 | 🟠 ডুপ্লিকেট | multi-catalog tool search | core.tools.resource_catalog |  |  |

### `scripts/db/` (5টা: 🔵 Wire করুন 1, 🟡 ম্যানুয়াল টুল 1, 🟠 ডুপ্লিকেট 1, 🔴 মুছুন 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 261 | ~~`scripts/db/auto_seed.py`~~ ✂️ | 118 | 🔴 মুছুন | auto seed স্ক্রিপ্ট — পুরনো schema | scripts.db.auto_migrate |  | 1 |
| 262 | ~~`scripts/db/ingest_knowledge.py`~~ ✂️ | 486 | 🟠 ডুপ্লিকেট | knowledge injection pipeline | core.scripts.import_knowledge_base + MCP memory tools |  |  |
| 263 | ~~`scripts/db/run_migration.py`~~ ✂️ | 34 | 🔴 মুছুন | নিজেই 'Setup database url' shim | scripts.db.auto_migrate (alembic) |  | 1 |
| 264 | `scripts/db/validate_retrieval.py` | 198 | 🔵 Wire করুন | retrieval gold-set validation — RAG মানের রিগ্রেশন ধরবে; বিকল্প নেই | evals/golden-এর পাশে nightly চালান |  |  |
| 265 | `scripts/db/verify_pgvector.py` | 135 | 🟡 ম্যানুয়াল টুল | pgvector extension/table যাচাই — DB সেটআপ/মাইগ্রেশনের পরে | DR runbook-এ যোগ করুন |  | 1 |

### `scripts/deploy/` (16টা: 🔵 Wire করুন 1, 🟠 ডুপ্লিকেট 11, 🔴 মুছুন 4)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 266 | ~~`scripts/deploy/add_secrets_to_infisical.py`~~ ✂️ | 80 | 🟠 ডুপ্লিকেট | Infisical-এ secret যোগ | scripts.runtime.infisical_bootstrap / Infisical CLI |  |  |
| 267 | ~~`scripts/deploy/blue_green_deploy.py`~~ ✂️ | 351 | 🔴 মুছুন | blue/green ও canary — Render free tier-এ এই মডেল চলে না; render_canary লাইভ | scripts.ci.render_canary | ✅ |  |
| 268 | ~~`scripts/deploy/canary_deploy.py`~~ ✂️ | 365 | 🔴 মুছুন | blue/green ও canary — Render free tier-এ এই মডেল চলে না; render_canary লাইভ | scripts.ci.render_canary |  |  |
| 269 | `scripts/deploy/check_render.py` | 37 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 270 | ~~`scripts/deploy/check_render_auto_deploy.py`~~ ✂️ | 23 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 271 | ~~`scripts/deploy/check_render_svc.py`~~ ✂️ | 31 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 272 | ~~`scripts/deploy/create_render_service.py`~~ ✂️ | 27 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 273 | ~~`scripts/deploy/generate_firebase_config.py`~~ ✂️ | 265 | 🔴 মুছুন | Firebase config generator — Firestore/Firebase আর প্রধান স্টোর নয় | Supabase config | ✅ |  |
| 274 | ~~`scripts/deploy/infrastructure_as_code_validator.py`~~ ✂️ | 318 | 🟠 ডুপ্লিকেট | IaC validator | scripts.ci.check_render_config_drift + ci.workflow_validity_guard |  |  |
| 275 | ~~`scripts/deploy/list_render_services.py`~~ ✂️ | 22 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 276 | ~~`scripts/deploy/render_rollback.py`~~ ✂️ | 189 | 🟠 ডুপ্লিকেট | Render rollback engine | unified-pipeline.yml rollback lane (docs/runbooks/rollback.md) | ✅ |  |
| 277 | ~~`scripts/deploy/render_suspension_guard.py`~~ ✂️ | 138 | 🟠 ডুপ্লিকেট | Render suspension preflight | scripts.ci.deploy_preflight_guard | ✅ |  |
| 278 | `scripts/deploy/rollback_rehearsal_preflight.py` | 307 | 🔵 Wire করুন | rollback rehearsal preflight (Wave 0.6) — rollback lane কখনো মহড়া হয় না | মাসিক ops-maintenance-এ drill_preflight-এর সাথে চালান |  |  |
| 279 | ~~`scripts/deploy/trigger_render_deploy.py`~~ ✂️ | 31 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |
| 280 | ~~`scripts/deploy/update_render_env2.py`~~ ✂️ | 37 | 🔴 মুছুন | FORCE_FIRESTORE_ADC যোগ করার এককালীন স্ক্রিপ্ট | — |  |  |
| 281 | ~~`scripts/deploy/update_render_image.py`~~ ✂️ | 35 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy |  |  |

### `scripts/devops/` (14টা: 🟢 আসলে লাইভ 1, 🟠 ডুপ্লিকেট 11, 🔴 মুছুন 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 282 | ~~`scripts/devops/_audit.py`~~ ✂️ | 365 | 🔴 মুছুন | শুধু নিজের টেস্ট ছাড়া কোনো caller নেই; আগের 'platform_deep_audit helper' দাবি যাচাইয়ে টেকেনি | মুছুন, সাথে তার টেস্ট | ✅ |  |
| 283 | ~~`scripts/devops/apply_tier_patch.py`~~ ✂️ | 272 | 🔴 মুছুন | test tier patch — এককালীন | — |  | 3 |
| 284 | ~~`scripts/devops/check_render_status.py`~~ ✂️ | 32 | 🟠 ডুপ্লিকেট | ছোট Render API one-liner (DRY Phase 2) | scripts.lib.render_client + ci.render_trigger_deploy | ✅ |  |
| 285 | ~~`scripts/devops/cloud_watchman.py`~~ ✂️ | 457 | 🟠 ডুপ্লিকেট | multicloud quota watchman | core.agents.devops.multicloud_quota_monitor + monitoring.free_tier_watch |  | 1 |
| 286 | ~~`scripts/devops/config/cli.py`~~ ✂️ | 60 | 🟠 ডুপ্লিকেট | পুরনো env config validator package | scripts.ci.validate_config_registry + core.configuration.config_validator |  |  |
| 287 | ~~`scripts/devops/config/models.py`~~ ✂️ | 75 | 🟠 ডুপ্লিকেট | পুরনো env config validator package | scripts.ci.validate_config_registry + core.configuration.config_validator | ✅ |  |
| 288 | ~~`scripts/devops/config/rules.py`~~ ✂️ | 77 | 🟠 ডুপ্লিকেট | পুরনো env config validator package | scripts.ci.validate_config_registry + core.configuration.config_validator |  |  |
| 289 | ~~`scripts/devops/config/validators.py`~~ ✂️ | 832 | 🟠 ডুপ্লিকেট | পুরনো env config validator package | scripts.ci.validate_config_registry + core.configuration.config_validator |  | 2 |
| 290 | ~~`scripts/devops/devops_ai_scribe.py`~~ ✂️ | 613 | 🔴 মুছুন | AI scribe historian — কেউ চালায় না | — |  | 4 |
| 291 | ~~`scripts/devops/devops_security_scan.py`~~ ✂️ | 584 | 🟠 ডুপ্লিকেট | fast secret scan | scripts.ci.master_secret_shield + gitleaks |  | 3 |
| 292 | ~~`scripts/devops/generate_modular_audits.py`~~ ✂️ | 946 | 🟠 ডুপ্লিকেট | modular audit generator | scripts.quality.self_audit_scan |  | 29 |
| 293 | ~~`scripts/devops/run_local_audit.py`~~ ✂️ | 117 | 🟠 ডুপ্লিকেট | local Ollama audit | scripts.quality.self_audit_scan |  |  |
| 294 | ~~`scripts/devops/todo_manager.py`~~ ✂️ | 238 | 🟠 ডুপ্লিকেট | TODO/FIXME tracker | scripts.ci.annotations_census_guard |  |  |
| 295 | ~~`scripts/devops/zero_knowledge_secret_audit.py`~~ ✂️ | 126 | 🟠 ডুপ্লিকেট | zero-knowledge secret drift | scripts.ci.check_secret_parity |  |  |

### `scripts/diagnostics/` (2টা: 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 296 | `scripts/diagnostics/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 297 | ~~`scripts/diagnostics/superai_console_detective.py`~~ ✂️ | 903 | 🔴 মুছুন | browser console error hunter — লোকাল Playwright-নির্ভর | scripts.ops.detect_silent_errors |  |  |

### `scripts/docs/` (4টা: 🔴 মুছুন 3, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 298 | ~~`scripts/docs/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 299 | ~~`scripts/docs/auto_adr_generator.py`~~ ✂️ | 258 | 🔴 মুছুন | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা | scripts.ci.generate_agents_md + ops.generate_doc_inventory |  |  |
| 300 | ~~`scripts/docs/auto_api_doc_sync.py`~~ ✂️ | 345 | 🔴 মুছুন | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা | scripts.ci.generate_agents_md + ops.generate_doc_inventory |  |  |
| 301 | ~~`scripts/docs/auto_readme_update.py`~~ ✂️ | 220 | 🔴 মুছুন | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা | scripts.ci.generate_agents_md + ops.generate_doc_inventory |  | 1 |

### `scripts/eval/` (2টা: 🔵 Wire করুন 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 302 | `scripts/eval/cost_per_task.py` | 186 | 🔵 Wire করুন | সফল task প্রতি খরচ — free-tier লক্ষ্য মাপার মূল KPI; বিকল্প নেই | evals/golden/run_eval.py-এর পরে nightly রিপোর্টে যোগ করুন |  |  |
| 303 | `scripts/eval/feedback_to_eval.py` | 218 | 🔵 Wire করুন | user feedback → sanitized eval case — eval সেট বাড়ানোর একমাত্র পাইপলাইন | সাপ্তাহিক চালিয়ে evals/golden-এ PR খুলুন |  |  |

### `scripts/fixes/` (1টা: 🟡 ম্যানুয়াল টুল 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 304 | `scripts/fixes/fix_sync_supabase_await.py` | 166 | 🟡 ম্যানুয়াল টুল | AST-ভিত্তিক safe codemod (`await` sync Supabase bug) | রাখুন — একই bug ফিরলে কাজে লাগবে |  |  |

### `scripts/git/` (5টা: 🟢 আসলে লাইভ 1, 🟠 ডুপ্লিকেট 1, 🔴 মুছুন 2, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 305 | `scripts/git/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 306 | `scripts/git/auto_sync_main.py` | 188 | 🟢 আসলে লাইভ | atomic_claim.sh এটা চালায় (branch drift prevention) | guardian-এ .sh dispatcher যোগ করুন | ✅ |  |
| 307 | ~~`scripts/git/cross_pr_collision_detector.py`~~ ✂️ | 327 | 🟠 ডুপ্লিকেট | cross-PR collision detector | scripts.ci.pr_preflight_guard + .github/actions/pr-merge-conflict-check |  |  |
| 308 | ~~`scripts/git/optional_poetry.py`~~ ✂️ | 38 | 🔴 মুছুন | optional-poetry pre-commit wrapper — .pre-commit-config.yaml এটা ডাকে না; CI uv/pip lock ব্যবহার করে | requirements*.lock (uv) |  |  |
| 309 | `scripts/git/push_as_agent.py` | 104 | 🔴 মুছুন | নিজেই deprecated push-as-agent helper | scripts.agents.agent_identity |  |  |

### `scripts/governance/` (2টা: 🟠 ডুপ্লিকেট 1, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 310 | ~~`scripts/governance/architecture_check.py`~~ ✂️ | 141 | 🟠 ডুপ্লিকেট | M11 architecture check | scripts.ci.architecture_gap_guardian + .importlinter |  |  |
| 311 | `scripts/governance/lint_plans.py` | 613 | 🔴 মুছুন | docs/plans/ linter — docs/plans ফোল্ডারই নেই | — |  |  |

### `scripts/health/` (3টা: 🟠 ডুপ্লিকেট 1, 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 312 | `scripts/health/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 313 | `scripts/health/check_system_health.py` | 284 | 🟠 ডুপ্লিকেট | system health check | scripts.ops.master_health_check |  | 2 |
| 314 | ~~`scripts/health/superai_health_check.py`~~ ✂️ | 13 | 🔴 মুছুন | deprecation wrapper | scripts.ops.master_health_check |  |  |

### `scripts/i18n/` (3টা: 🔴 মুছুন 2, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 315 | `scripts/i18n/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 316 | ~~`scripts/i18n/bangla_translator.py`~~ ✂️ | 256 | 🔴 মুছুন | সাধারণ Bangla translator টেমপ্লেট | core.localization.bhasha_bot |  |  |
| 317 | ~~`scripts/i18n/rtl_support_checker.py`~~ ✂️ | 330 | 🔴 মুছুন | RTL checker — বাংলা RTL নয়; frontend এই রেপোতে নেই | — |  |  |

### `scripts/k6/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 318 | `scripts/k6/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `scripts/kaggle/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 319 | `scripts/kaggle/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `scripts/knowledge/` (3টা: 🟡 ম্যানুয়াল টুল 3)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 320 | `scripts/knowledge/augment_curriculum_data.py` | 92 | 🟡 ম্যানুয়াল টুল | Tiny Core Brain curriculum ডেটা প্রস্তুতি (টেস্ট আছে) | মডেল ট্রেনিং সেশনে চালান | ✅ |  |
| 321 | `scripts/knowledge/convert_curriculum_to_jsonl.py` | 128 | 🟡 ম্যানুয়াল টুল | Tiny Core Brain curriculum ডেটা প্রস্তুতি (টেস্ট আছে) | মডেল ট্রেনিং সেশনে চালান | ✅ |  |
| 322 | `scripts/knowledge/ingest_project_docs.py` | 155 | 🟡 ম্যানুয়াল টুল | project-docs → knowledge ingest (r2, guardian-clean); ops/ কপির সাথে 82% মিল | এটাই রাখুন; scripts/ops/ingest_project_docs.py মুছুন |  |  |

### `scripts/maintenance/` (3টা: 🟢 আসলে লাইভ 1, 🟡 ম্যানুয়াল টুল 1, 🟠 ডুপ্লিকেট 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 323 | `scripts/maintenance/create_issue.py` | 84 | 🟠 ডুপ্লিকেট | কোথাও উল্লেখ নেই; constitution-এর canonical issue creator scripts/agents/create_issue.py | scripts.agents.create_issue | ✅ |  |
| 324 | ~~`scripts/maintenance/notify.py`~~ ✂️ | 47 | 🟠 ডুপ্লিকেট | Telegram notify | scripts.ops.send_alert |  |  |
| 325 | `scripts/maintenance/reindex_ai_memory_embeddings.py` | 210 | 🟡 ম্যানুয়াল টুল | hash-fallback embedding re-index — embedding মডেল বদলালে লাগে | রাখুন; DB runbook-এ উল্লেখ করুন |  | 1 |

### `scripts/monitoring/` (6টা: 🟠 ডুপ্লিকেট 3, 🔴 মুছুন 3)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 326 | ~~`scripts/monitoring/capacity_planner.py`~~ ✂️ | 759 | 🟠 ডুপ্লিকেট | capacity/cost/SLA টেমপ্লেট | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |  | 3 |
| 327 | ~~`scripts/monitoring/cost_analyzer.py`~~ ✂️ | 757 | 🟠 ডুপ্লিকেট | capacity/cost/SLA টেমপ্লেট | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |  |  |
| 328 | ~~`scripts/monitoring/fetch_logs.py`~~ ✂️ | 33 | 🔴 মুছুন | GitHub log fetch (33 লাইন) | gh run view --log |  |  |
| 329 | ~~`scripts/monitoring/sla_tracker.py`~~ ✂️ | 798 | 🟠 ডুপ্লিকেট | capacity/cost/SLA টেমপ্লেট | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |  | 1 |
| 330 | ~~`scripts/monitoring/superai_cpu_monitor.py`~~ ✂️ | 775 | 🔴 মুছুন | লোকাল CPU monitor / log analyzer টেমপ্লেট | Render metrics + core.observability |  |  |
| 331 | ~~`scripts/monitoring/superai_log_analyzer.py`~~ ✂️ | 965 | 🔴 মুছুন | লোকাল CPU monitor / log analyzer টেমপ্লেট | Render metrics + core.observability |  | 2 |

### `scripts/operations/` (4টা: 🟡 ম্যানুয়াল টুল 2, 🟠 ডুপ্লিকেট 2)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 332 | ~~`scripts/operations/ingest_plans_to_rag.py`~~ ✂️ | 248 | 🟠 ডুপ্লিকেট | plans → RAG ingest | scripts.knowledge.ingest_project_docs |  |  |
| 333 | `scripts/operations/operational_truth_db.py` | 420 | 🟡 ম্যানুয়াল টুল | Operational Truth DB helper + Tower bridge (slot.tools.ts এটাকে consumer বলে) | একটা CLI-তে একত্র করে রাখুন |  |  |
| 334 | ~~`scripts/operations/sync_operational_truth.py`~~ ✂️ | 471 | 🟠 ডুপ্লিকেট | operational truth sync | scripts.operations.tower_db_bridge |  | 1 |
| 335 | `scripts/operations/tower_db_bridge.py` | 389 | 🟡 ম্যানুয়াল টুল | Operational Truth DB helper + Tower bridge (slot.tools.ts এটাকে consumer বলে) | একটা CLI-তে একত্র করে রাখুন |  |  |

### `scripts/ops/` (47টা: 🔵 Wire করুন 1, 🟡 ম্যানুয়াল টুল 3, 🟠 ডুপ্লিকেট 27, 🔴 মুছুন 16)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 336 | ~~`scripts/ops/actions_quota_check.py`~~ ✂️ | 125 | 🟠 ডুপ্লিকেট | Actions quota guard | scripts.ci.check_free_tier_limits | ✅ |  |
| 337 | ~~`scripts/ops/ast_graph_index.py`~~ ✂️ | 182 | 🔴 মুছুন | zero-token AST index — কেউ ব্যবহার করে না | core.tools.knowledge.repo_deep_indexer |  |  |
| 338 | ~~`scripts/ops/audit/system_deep_scan_2026_09_15.py`~~ ✂️ | 312 | 🔴 মুছুন | পুরনো তারিখের snapshot কপি (99% মিল) | scripts.audit.system_deep_scan / audit.system_defect_scan |  | 3 |
| 339 | ~~`scripts/ops/audit/system_defect_scan_2026_09_16.py`~~ ✂️ | 278 | 🔴 মুছুন | পুরনো তারিখের snapshot কপি (99% মিল) | scripts.audit.system_deep_scan / audit.system_defect_scan |  |  |
| 340 | ~~`scripts/ops/audit_env_usage.py`~~ ✂️ | 246 | 🟠 ডুপ্লিকেট | env usage audit | scripts.ci.validate_config_registry |  |  |
| 341 | `scripts/ops/audit_isolated_components.py` | 234 | 🟠 ডুপ্লিকেট | isolated component/module/wiring/capability audit (৪টা কাছাকাছি টুল) | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |  | 9 |
| 342 | ~~`scripts/ops/audit_isolated_modules_and_capabilities.py`~~ ✂️ | 459 | 🟠 ডুপ্লিকেট | isolated component/module/wiring/capability audit (৪টা কাছাকাছি টুল) | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |  | 2 |
| 343 | ~~`scripts/ops/audit_module_wiring.py`~~ ✂️ | 144 | 🟠 ডুপ্লিকেট | isolated component/module/wiring/capability audit (৪টা কাছাকাছি টুল) | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |  | 4 |
| 344 | ~~`scripts/ops/audit_observability.py`~~ ✂️ | 258 | 🟠 ডুপ্লিকেট | observability audit | scripts.advanced_analysis.metrics_cardinality_auditor + ops.detect_silent_errors |  | 2 |
| 345 | ~~`scripts/ops/audit_underutilized_capabilities.py`~~ ✂️ | 217 | 🟠 ডুপ্লিকেট | isolated component/module/wiring/capability audit (৪টা কাছাকাছি টুল) | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |  | 20 |
| 346 | ~~`scripts/ops/auto_marketing_skill_forge.py`~~ ✂️ | 261 | 🔴 মুছুন | Firestore-ভিত্তিক marketing skill forge | — |  | 1 |
| 347 | ~~`scripts/ops/bots/auto_daily_standup_bot.py`~~ ✂️ | 257 | 🔴 মুছুন | নিজেই DEPRECATED standup bot | core.admin_god |  |  |
| 348 | ~~`scripts/ops/build_pr_diff_index.py`~~ ✂️ | 104 | 🟠 ডুপ্লিকেট | PR diff indexer/downloader | scripts.ci.ingest_pr_knowledge |  |  |
| 349 | ~~`scripts/ops/check_advisory_surface.py`~~ ✂️ | 172 | 🟠 ডুপ্লিকেট | loop advisory command guard | scripts.agents.check_loop_contract_parity |  |  |
| 350 | ~~`scripts/ops/checkpoint_update.py`~~ ✂️ | 154 | 🟠 ডুপ্লিকেট | checkpoint updater (Phase B) | scripts.ci.tracker_freshness |  |  |
| 351 | ~~`scripts/ops/codegraph_integration.py`~~ ✂️ | 281 | 🔴 মুছুন | codegraph integration — বাহ্যিক টুল সেটআপ নেই | scripts.ci.architecture_gap_guardian |  | 7 |
| 352 | ~~`scripts/ops/deploy_all_services.py`~~ ✂️ | 191 | 🟠 ডুপ্লিকেট | ৪টা Render service provision | render.yaml (Blueprint) + ci.plan_render_deploys | ✅ | 1 |
| 353 | `scripts/ops/devops/apply_patch.py` | 167 | 🔴 মুছুন | এককালীন config patch | — |  |  |
| 354 | ~~`scripts/ops/download_all_pr_diffs.py`~~ ✂️ | 166 | 🟠 ডুপ্লিকেট | PR diff indexer/downloader | scripts.ci.ingest_pr_knowledge | ✅ |  |
| 355 | ~~`scripts/ops/find_stub_data.py`~~ ✂️ | 289 | 🟠 ডুপ্লিকেট | stub data gate | scripts.ci.hollow_read_guard |  |  |
| 356 | `scripts/ops/free_route_policy_tool.py` | 560 | 🟡 ম্যানুয়াল টুল | SUPREMEAI_FREE_ROUTE_POLICY entry তৈরির অপারেটর টুল — docs/runbooks/web_surfaces.md-এ নথিভুক্ত, এর টেস্ট CI-তে চলে | রাখুন (runbook টুল) | ✅ |  |
| 357 | ~~`scripts/ops/generate_api_health_report.py`~~ ✂️ | 74 | 🟠 ডুপ্লিকেট | API health report | scripts.ops.master_health_check |  | 1 |
| 358 | ~~`scripts/ops/generate_openapi.py`~~ ✂️ | 54 | 🟠 ডুপ্লিকেট | OpenAPI extractor | core.scripts.validate_openapi + ci.openapi_breaking_guard |  | 3 |
| 359 | ~~`scripts/ops/gitlab_mirror_sync.py`~~ ✂️ | 204 | 🔴 মুছুন | GitLab mirror — GitLab ব্যবহার হয় না | — |  |  |
| 360 | ~~`scripts/ops/health_check.py`~~ ✂️ | 72 | 🟠 ডুপ্লিকেট | fail-closed endpoint health checker | scripts.ops.master_health_check + .github/actions/health-probe | ✅ |  |
| 361 | ~~`scripts/ops/ingest_project_docs.py`~~ ✂️ | 134 | 🟠 ডুপ্লিকেট | knowledge.ingest_project_docs-এর আগের কপি | scripts.knowledge.ingest_project_docs |  |  |
| 362 | ~~`scripts/ops/inspect_rename_candidates.py`~~ ✂️ | 35 | 🔴 মুছুন | 35 লাইনের এককালীন rename খোঁজা | — |  |  |
| 363 | ~~`scripts/ops/keepalive_scraper.py`~~ ✂️ | 35 | 🟠 ডুপ্লিকেট | scraper keep-alive | keepwarm (unified-pipeline/ops-maintenance) + ci.secondary_service_probes |  |  |
| 364 | ~~`scripts/ops/mcp_platform_watcher.py`~~ ✂️ | 262 | 🟠 ডুপ্লিকেট | MCP platform watcher | scripts.ci.deploy_doctor + ci.mcp_tower_conformance_probe |  |  |
| 365 | ~~`scripts/ops/merge_and_consolidate_docs.py`~~ ✂️ | 107 | 🔴 মুছুন | এককালীন docs consolidation/archival | scripts.ci.docs_garbage_tree_sweep |  | 1 |
| 366 | ~~`scripts/ops/migrate_docs_to_archive.py`~~ ✂️ | 303 | 🔴 মুছুন | এককালীন docs consolidation/archival | scripts.ci.docs_garbage_tree_sweep | ✅ |  |
| 367 | ~~`scripts/ops/multi_model_validator.py`~~ ✂️ | 268 | 🔴 মুছুন | multi-model validator — কেউ চালায় না | core.factual_verifier |  |  |
| 368 | ~~`scripts/ops/pre_commit_hook.py`~~ ✂️ | 282 | 🟠 ডুপ্লিকেট | পুরনো pre-commit hook | .pre-commit-config.yaml + .githooks/pre-push |  | 2 |
| 369 | ~~`scripts/ops/pre_merge_guard.py`~~ ✂️ | 923 | 🟠 ডুপ্লিকেট | pre-merge guard (923 লাইন) | scripts.ci.run_all_guards + ci.pr_preflight_guard |  | 3 |
| 370 | ~~`scripts/ops/resource_collection/run_all_collectors.py`~~ ✂️ | 2 | 🔴 মুছুন | redirect shim (2 লাইন) | scripts.ops.resource_scraping.scrape |  |  |
| 371 | `scripts/ops/resource_scraping/scrape.py` | 126 | 🟡 ম্যানুয়াল টুল | awesome-list scraper SSOT — resource catalog রিফ্রেশে লাগে | রাখুন; resource_collection/* এর বদলে এটাই |  |  |
| 372 | ~~`scripts/ops/rotate_lessons.py`~~ ✂️ | 83 | 🔴 মুছুন | LESSONS_LEARNED.md সাইজ ক্যাপ — ফাইলটি রেপোতে নেই | — |  |  |
| 373 | ~~`scripts/ops/safety_guard.py`~~ ✂️ | 399 | 🟠 ডুপ্লিকেট | safety guard | core.tools.autonomy.tools.deploy_guard |  | 1 |
| 374 | `scripts/ops/scan_duplicate_plans.py` | 63 | 🟠 ডুপ্লিকেট | duplicate plan scanner | scripts.supremeai_toolkit.plan_guard |  |  |
| 375 | ~~`scripts/ops/security/delete_vault_duplicate_render_keys.py`~~ ✂️ | 110 | 🟠 ডুপ্লিকেট | vault duplicate key cleanup (90% মিল) | scripts.security.delete_vault_stale_keys |  |  |
| 376 | `scripts/ops/supreme_ops.py` | 168 | 🔴 মুছুন | পুরনো supreme_ops CLI | Makefile targets | ✅ | 1 |
| 377 | ~~`scripts/ops/supremeai_performance_benchmark.py`~~ ✂️ | 186 | 🟠 ডুপ্লিকেট | performance benchmark | scripts.testing.performance_benchmark |  | 1 |
| 378 | `scripts/ops/sync_modules_list.py` | 52 | 🔴 মুছুন | MODULES_LIST.md renderer — ফাইলটি নেই | scripts.ci.generate_module_capability_matrix | ✅ |  |
| 379 | ~~`scripts/ops/tower_discovery_probe.py`~~ ✂️ | 202 | 🟠 ডুপ্লিকেট | Tower MCP exposure probe | scripts.ci.mcp_tower_conformance_probe + ci.public_surface_guard |  |  |
| 380 | `scripts/ops/update_cors_hosts.py` | 179 | 🟡 ম্যানুয়াল টুল | ৩টা Render service-এর CORS/hosts API দিয়ে আপডেট — নতুন domain যোগে লাগে | অপারেটর CLI হিসেবে রাখুন | ✅ |  |
| 381 | ~~`scripts/ops/verify_capabilities.py`~~ ✂️ | 181 | 🟠 ডুপ্লিকেট | capability matrix VERIFY | scripts.ci.generate_module_capability_matrix |  | 1 |
| 382 | `scripts/ops/zero_cost_capacity_probe.py` | 311 | 🔵 Wire করুন | একটা ফ্রি অ্যাকাউন্টে কত ক্ষমতা আছে মাপে — রেপোর মূলমন্ত্রের (free-tier জয়) সাথে সরাসরি মেলে | monitoring.free_tier_watch-এর পাশে সাপ্তাহিক চালান | ✅ |  |

### `scripts/patches/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 383 | `scripts/patches/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `scripts/quality/` (6টা: 🟠 ডুপ্লিকেট 3, 🔴 মুছুন 3)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 384 | `scripts/quality/auto_dead_code_remover.py` | 423 | 🔴 মুছুন | স্বয়ংক্রিয় dead code *মুছে ফেলা* ঝুঁকিপূর্ণ; detection আলাদা টুলে আছে | scripts.security.find_dead_code + ci.architecture_gap_guardian |  |  |
| 385 | ~~`scripts/quality/auto_improve_coverage.py`~~ ✂️ | 255 | 🟠 ডুপ্লিকেট | auto improve coverage (61% মিল) | core.tools.devops.auto_coverage_improver |  | 8 |
| 386 | ~~`scripts/quality/auto_refactor_suggester.py`~~ ✂️ | 461 | 🟠 ডুপ্লিকেট | refactor suggester | scripts.devops.refactor_wiz |  |  |
| 387 | ~~`scripts/quality/check_ollama_test_coverage.py`~~ ✂️ | 282 | 🔴 মুছুন | Ollama দিয়ে টেস্ট জেনারেট — লোকাল-only | core.tools.code.auto_test_generator |  | 2 |
| 388 | ~~`scripts/quality/docs_drift_check.py`~~ ✂️ | 124 | 🔴 মুছুন | STATUS.md/task_progress.md drift — এই ফাইলগুলো নেই | scripts.ci.tracker_freshness |  | 2 |
| 389 | `scripts/quality/regression_scanner.py` | 622 | 🟠 ডুপ্লিকেট | regression scanner | scripts.quality.self_audit_scan + ci.pr_improvement_regression_guard |  |  |

### `scripts/refactor/` (2টা: 🔴 মুছুন 1, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 390 | ~~`scripts/refactor/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 391 | ~~`scripts/refactor/superai_transform.py`~~ ✂️ | 798 | 🔴 মুছুন | 'One-click transformation' — একবারের রিফ্যাক্টর স্ক্রিপ্ট | — |  | 6 |

### `scripts/resource_collection/` (5টা: 🟠 ডুপ্লিকেট 4, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 392 | ~~`scripts/resource_collection/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 393 | ~~`scripts/resource_collection/api_clients.py`~~ ✂️ | 182 | 🟠 ডুপ্লিকেট | পুরনো resource scrapers | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |  |  |
| 394 | ~~`scripts/resource_collection/ossinsight/__init__.py`~~ ✂️ | 4 | 🟠 ডুপ্লিকেট | পুরনো resource scrapers | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |  |  |
| 395 | ~~`scripts/resource_collection/run_all.py`~~ ✂️ | 70 | 🟠 ডুপ্লিকেট | পুরনো resource scrapers | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |  |  |
| 396 | ~~`scripts/resource_collection/scrapers.py`~~ ✂️ | 535 | 🟠 ডুপ্লিকেট | পুরনো resource scrapers | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |  |  |

### `scripts/runner/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 397 | `scripts/runner/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `scripts/scout/` (1টা: 🔵 Wire করুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 398 | `scripts/scout/run_scout.py` | 127 | 🔵 Wire করুন | Ecosystem Scout দৈনিক discovery CLI — core.ecosystem_scout লাইভ কিন্তু চালানোর trigger নেই | ops-maintenance-এ দৈনিক schedule যোগ করুন |  |  |

### `scripts/security/` (11টা: 🔵 Wire করুন 1, 🟡 ম্যানুয়াল টুল 3, 🟠 ডুপ্লিকেট 6, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 399 | ~~`scripts/security/audit_log_analyzer.py`~~ ✂️ | 847 | 🔴 মুছুন | audit log analyzer — বেশিরভাগ simulated ডেটা (21টা mock/random) | core.security.intelligence.behavioral_analyzer |  |  |
| 400 | ~~`scripts/security/auto_find_blindspots.py`~~ ✂️ | 370 | 🟠 ডুপ্লিকেট | blindspot finder | scripts.ci.security_gate + ci.semgrep_guard |  |  |
| 401 | ~~`scripts/security/auto_repair_cloudflare_vault.py`~~ ✂️ | 261 | 🟠 ডুপ্লিকেট | Cloudflare vault repair (দুটো কাছাকাছি টুল) | একটা রাখুন: security.repair_and_federate_cloudflare | ✅ |  |
| 402 | ~~`scripts/security/auto_secret_rotate.py`~~ ✂️ | 102 | 🟠 ডুপ্লিকেট | secret rotation (৩টা কাছাকাছি টুল) | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |  | 1 |
| 403 | `scripts/security/delete_vault_stale_keys.py` | 110 | 🟡 ম্যানুয়াল টুল | Infisical stale key cleanup | অপারেটর CLI; ops/ duplicate কপি মুছুন |  |  |
| 404 | ~~`scripts/security/fetch_ai_keys.py`~~ ✂️ | 152 | 🟠 ডুপ্লিকেট | AI keys → GITHUB_ENV | scripts.ci.infisical_loader / Infisical GitHub Action |  |  |
| 405 | `scripts/security/generate_secrets.py` | 126 | 🟡 ম্যানুয়াল টুল | খালি .env entry-তে secure secret বসায় — নতুন dev setup-এ কাজের | CONTRIBUTING.md-এ উল্লেখ করুন |  |  |
| 406 | `scripts/security/idor_runtime_matrix.py` | 229 | 🔵 Wire করুন | IDOR/BOLA runtime matrix — static bola_idor_detector-এর runtime পরিপূরক; বিকল্প নেই | staging-এর বিপরীতে tenant_negative_battery-এর সাথে সাপ্তাহিক চালান |  |  |
| 407 | `scripts/security/repair_and_federate_cloudflare.py` | 176 | 🟡 ম্যানুয়াল টুল | Cloudflare permission repair/federation — অ্যাকাউন্ট সেটআপে লাগে (টেস্ট আছে) | অপারেটর CLI হিসেবে রাখুন | ✅ |  |
| 408 | ~~`scripts/security/secrets_rotation_manager.py`~~ ✂️ | 590 | 🟠 ডুপ্লিকেট | secret rotation (৩টা কাছাকাছি টুল) | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |  | 3 |
| 409 | ~~`scripts/security/verify_token_rotation.py`~~ ✂️ | 199 | 🟠 ডুপ্লিকেট | secret rotation (৩টা কাছাকাছি টুল) | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |  |  |

### `scripts/supremeai_toolkit/` (7টা: 🟡 ম্যানুয়াল টুল 1, 🟠 ডুপ্লিকেট 5, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 410 | `scripts/supremeai_toolkit/__init__.py` | 19 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 411 | ~~`scripts/supremeai_toolkit/__main__.py`~~ ✂️ | 19 | 🟠 ডুপ্লিকেট | toolkit CLI dispatcher (pyproject console script, কিন্তু install হয় না) | Makefile targets |  |  |
| 412 | ~~`scripts/supremeai_toolkit/cli.py`~~ ✂️ | 131 | 🟠 ডুপ্লিকেট | toolkit CLI dispatcher (pyproject console script, কিন্তু install হয় না) | Makefile targets |  |  |
| 413 | ~~`scripts/supremeai_toolkit/harvest.py`~~ ✂️ | 203 | 🟠 ডুপ্লিকেট | toolkit CLI dispatcher (pyproject console script, কিন্তু install হয় না) | Makefile targets |  |  |
| 414 | `scripts/supremeai_toolkit/plan_guard.py` | 159 | 🟡 ম্যানুয়াল টুল | duplicate-plan scanner — নতুন plan যোগের সময় কাজে লাগে | রাখুন; ops.scan_duplicate_plans মুছুন |  |  |
| 415 | ~~`scripts/supremeai_toolkit/reusability_audit.py`~~ ✂️ | 327 | 🟠 ডুপ্লিকেট | toolkit CLI dispatcher (pyproject console script, কিন্তু install হয় না) | Makefile targets |  | 3 |
| 416 | ~~`scripts/supremeai_toolkit/standalone_check.py`~~ ✂️ | 364 | 🟠 ডুপ্লিকেট | toolkit CLI dispatcher (pyproject console script, কিন্তু install হয় না) | Makefile targets |  |  |

### `scripts/tenant/` (3টা: 🔴 মুছুন 2, ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 417 | ~~`scripts/tenant/__init__.py`~~ ✂️ | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |
| 418 | ~~`scripts/tenant/auto_tenant_health_report.py`~~ ✂️ | 670 | 🔴 মুছুন | tenant health/setup টেমপ্লেট — Firestore-ভিত্তিক | core.database.tenant_db + docs/runbooks/tenant_dogfood_runbook.md |  |  |
| 419 | ~~`scripts/tenant/auto_tenant_setup.py`~~ ✂️ | 437 | 🔴 মুছুন | tenant health/setup টেমপ্লেট — Firestore-ভিত্তিক | core.database.tenant_db + docs/runbooks/tenant_dogfood_runbook.md |  | 1 |

### `scripts/testenv/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 420 | `scripts/testenv/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `scripts/testing/` (5টা: 🟠 ডুপ্লিকেট 4, 🔴 মুছুন 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 421 | ~~`scripts/testing/_gen_services.py`~~ ✂️ | 898 | 🔴 মুছুন | service scaffolding generator — এককালীন | — |  | 1 |
| 422 | ~~`scripts/testing/alert_manager.py`~~ ✂️ | 744 | 🟠 ডুপ্লিকেট | alert manager | scripts.ops.send_alert |  |  |
| 423 | ~~`scripts/testing/api_contract_validator.py`~~ ✂️ | 1074 | 🟠 ডুপ্লিকেট | API contract validator (mock-ভারী) | scripts.ci.contract_fuzz_guard + ci.openapi_breaking_guard |  |  |
| 424 | ~~`scripts/testing/auto_test_generator.py`~~ ✂️ | 591 | 🟠 ডুপ্লিকেট | auto test generator | core.tools.code.auto_test_generator |  |  |
| 425 | ~~`scripts/testing/log_anomaly_detector.py`~~ ✂️ | 713 | 🟠 ডুপ্লিকেট | log anomaly detector | scripts.ops.detect_silent_errors |  |  |

### `scripts/tower/` (8টা: 🔴 মুছুন 1, 🟣 রেফারেন্স স্পেক 7)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 426 | `scripts/tower/claim_quota_reference.py` | 327 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান |  |  |
| 427 | `scripts/tower/nightly_train_reference.py` | 464 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান | ✅ |  |
| 428 | ~~`scripts/tower/p0_3663_acceptance_probe.py`~~ ✂️ | 403 | 🔴 মুছুন | নির্দিষ্ট P0 #3663-এর এককালীন acceptance probe | scripts.ci.mcp_tower_conformance_probe |  |  |
| 429 | `scripts/tower/pr_evidence_envelope.py` | 211 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান | ✅ |  |
| 430 | `scripts/tower/tool_consolidation_reference.py` | 180 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান | ✅ |  |
| 431 | `scripts/tower/work_claim_reference.py` | 242 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান | ✅ |  |
| 432 | `scripts/tower/work_next_reference.py` | 194 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান | ✅ |  |
| 433 | `scripts/tower/work_queue_query_reference.py` | 198 | 🟣 রেফারেন্স স্পেক | MCP Tower-এর Python reference spec; আসল বাস্তবায়ন TS Tower-এ (infrastructure/mcp-control-plane) | infrastructure/mcp-control-plane (TS) — টেস্ট রাখতে চাইলে tests/fixtures-এ সরান |  |  |

### `scripts/worktrees/` (1টা: ⚪ প্যাকেজ মার্কার 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 434 | `scripts/worktrees/__init__.py` | 1 | ⚪ প্যাকেজ মার্কার | package marker | child module-এর সাথে সিদ্ধান্ত |  |  |

### `skills/agent-cadence-dispatcher/` (1টা: 🟢 আসলে লাইভ 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 435 | `skills/agent-cadence-dispatcher/scripts/dispatch.py` | 58 | 🟢 আসলে লাইভ | skill-এর entry script — skill runtime/agent চালায় (import graph-এ দেখা যায় না) | skills loader-কে guardian entrypoint হিসেবে যোগ করুন | ✅ |  |

### `skills/ai-knowledge-acquisition/` (1টা: 🟢 আসলে লাইভ 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 436 | `skills/ai-knowledge-acquisition/scripts/validate_record.py` | 285 | 🟢 আসলে লাইভ | skill-এর entry script — skill runtime/agent চালায় (import graph-এ দেখা যায় না) | skills loader-কে guardian entrypoint হিসেবে যোগ করুন |  |  |

### `skills/examples/` (1টা: 🟣 রেফারেন্স স্পেক 1)

| # | ফাইল | লাইন | রায় | কেন | ভালো বিকল্প / পদক্ষেপ | টেস্ট | backend/ |
|---:|---|---:|---|---|---|:-:|---:|
| 437 | `skills/examples/echo-greeter/scripts/greet.py` | 17 | 🟣 রেফারেন্স স্পেক | skill format-এর উদাহরণ (echo greeter) | examples হিসেবে রাখুন; guardian-এ exclude করুন | ✅ |  |

## ৯. পরবর্তী ধাপ (প্রস্তাবিত ক্রম)

1. **P1 WIRE:** ✅ MCP policy parity আর tenant/IDOR runtime battery wire হয়েছে (§১১)। ⏸️ coverage gate বাকি: আগে nightly coverage job লাগবে।
2. ~~**Guardian dispatcher:** pre-commit, `.githooks`, `*.sh`, `rules.yml`, SKILL.md চেনানো~~ ✅ এই branch-এ হয়ে গেছে (378 → 359, §১১)।
3. **ধাপে ধাপে মোছা:** প্রথমে 100% কপি (`gateway/routes/*`, `gateway/agents/external_agents/*`, `browser/playwright_manager.py`, দুটো `validate_md_links*`), তারপর DEPRECATED আর ভাঙা ফাইল, শেষে বাকি DUP। প্রতিটা ব্যাচ আলাদা PR-এ, সাথে টেস্ট চালিয়ে আর baseline আপডেট করে।
4. মোছার পরে `scripts/ops/architecture_gap_baseline.json` থেকে এন্ট্রিগুলো সরান। নিয়ম অনুযায়ী মডিউল বের হওয়া সবসময় অনুমোদিত।

> **সতর্কতা:** DUP আর DEL রায় এসেছে উদ্দেশ্য মিলিয়ে, কোড সাদৃশ্য, রেফারেন্স খুঁজে আর অনুপস্থিত-ফাইল যাচাই করে।
> প্রতিটা মোছার PR-এ সংশ্লিষ্ট টেস্ট আর `rg <filename>` আবার চালিয়ে নিশ্চিত হয়ে নিন।

## ১০. ব্যাচ ১: যা মুছে ফেলা হয়েছে

**বাছাইয়ের নিয়ম:** রায় 🔴 মুছুন বা হুবহু-কপি 🟠, আর পুরো রেপোতে (workflow, hook, `.sh`, TS, টেস্ট, কোড) কোনো ব্যবহার নেই। শুধু baseline/inventory JSON বা পুরনো ডকে নাম ছিল।
যেসব ফাইলের নাম কোনো টেস্ট বা লাইভ কোডে আছে, সেগুলো এই ব্যাচে **রাখা হয়েছে**; পরের ব্যাচে আলাদা করে দেখা হবে।

**সাথে যা পরিষ্কার করা হয়েছে:**

- `scripts/ci/bandit_sast_baseline.json`, `scripts/ops/silent_errors_baseline.json`, `scripts/ci/test_parity_baseline.json`, `scripts/ops/architecture_gap_baseline.json`: মুছে ফেলা ফাইলের এন্ট্রি সরানো (সব shrink-only ratchet, তাই কমানো সবসময় বৈধ)। bandit-এর ৬টা relocation এন্ট্রি, যাদের গন্তব্য ফাইল মুছে গেছে, সেগুলোও সরানো হয়েছে।
- `scripts/ci/mirror_registry.json`: `in-repo/studio-vendored` এন্ট্রি সরানো। `studio/` ফোল্ডার রেপোতে নেই, আর এর প্রমাণ-ফাইল ছিল মুছে ফেলা `check_studio_size_budget.py`। `tests/test_detect_new_duplicates.py` সেই অনুযায়ী হালনাগাদ।
- `scripts/ci/sprawl_guard.py`, `scripts/ops/ruff.toml`, `browser/pyproject.toml`: মুছে ফেলা ফাইলের allowlist লাইন সরানো।
- `scripts/ops/generate_script_index.py`: docstring-না-থাকা বার্তায় মুছে ফেলা `devops_ai_scribe.py`-এর উল্লেখ সরানো; `scripts/ops/_INDEX.md` নতুন করে তৈরি।

| ফাইল | লাইন | রায় | কারণ |
|---|---:|---|---|
| `browser/ghost_tower/browser_auth.py` | 5 | DEL | শুধু `import *` facade, কেউ import করে না |
| `gateway/routes/admin_dashboard/__init__.py` | 528 | DUP | core.api.routes.admin_dashboard-এর কপি (99% মিল) |
| `gateway/routes/commandcenter/__init__.py` | 181 | DUP | core.api.routes.commandcenter-এর হুবহু কপি |
| `gateway/run_local_gateway.py` | 26 | DEL | লোকাল-only launcher, 127.0.0.1-এ বাঁধা, .env.secrets পড়ে |
| `scripts/advanced_analysis/agent_capability_registry_sync.py` | 994 | DEL | registry sync-এর কাজ core.agent_registry + slot drift check করে; ব্যবহারকারী নেই |
| `scripts/agents/dispatch_browser_task.py` | 250 | DEL | IPC bridge CLI; browser কাজ এখন Tower/browser satellite API দিয়ে |
| `scripts/agents/web_agent_worker.py` | 808 | DEL | সাধারণ multi-tab web agent worker — browser satellite আগেই আছে |
| `scripts/agents/web_intent_engine.py` | 330 | DEL | selector-free web intent engine — কেউ ব্যবহার করে না |
| `scripts/ai/feature_store_sync.py` | 423 | DEL | feature store sync — feature store নেই |
| `scripts/ai/sandboxed_repair.py` | 52 | DEL | temp workspace-এ patch apply — CI/bridge নিজেই এটা করে |
| `scripts/backup/auto_cross_cloud_replicate.py` | 328 | DEL | Firestore cross-cloud replicate — production DB এখন Supabase |
| `scripts/backup/create_desktop_backup.py` | 444 | DEL | লোকাল ডেস্কটপ backup — ব্যক্তিগত মেশিন-নির্ভর |
| `scripts/bots/auto_alert_bot.py` | 232 | DEL | নিজেই DEPRECATED (Admin God Control Center দিয়ে প্রতিস্থাপিত) |
| `scripts/ci/architecture_query.py` | 51 | DEL | architecture query CLI (51 লাইন) |
| `scripts/ci/auto_escalate_priority.py` | 146 | DEL | auto priority escalation (#2573) — কেউ চালায় না |
| `scripts/ci/build_quality_evidence.py` | 60 | DEL | report-only quality inventory (60 লাইন) |
| `scripts/ci/capability_integration_gate.py` | 33 | DEL | 33 লাইনের খালি gate |
| `scripts/ci/check_any_budget.py` | 112 | DEL | frontend `any` budget — frontend এই রেপোতে নেই (retired studio) |
| `scripts/ci/check_studio_size_budget.py` | 80 | DEL | studio bundle size — studio retired |
| `scripts/ci/compose_touching_declaration.py` | 79 | DEL | atomic_claim.sh-এর জন্য touching-declaration composer — atomic_claim.sh এটা কল করে না |
| `scripts/ci/enforce_circle_boundaries.py` | 52 | DEL | ভাঙা: একটা backend/core/circles খোঁজে, অন্যটা architecture-rules.yml — দুটোই রেপোতে নেই |
| `scripts/ci/generate_changelog.py` | 120 | DEL | weekly CHANGELOG.auto.md — ফাইলটাই রেপোতে নেই |
| `scripts/ci/graph_health_audit.py` | 428 | DEL | ecosystem graph health — graph কেউ লেখে না |
| `scripts/ci/knip_ratchet_gate.py` | 169 | DEL | knip (JS dead-code) gate — এই রেপোতে JS frontend নেই |
| `scripts/ci/knip_summarize.py` | 77 | DEL | knip (JS dead-code) gate — এই রেপোতে JS frontend নেই |
| `scripts/ci/ledger_check.py` | 265 | DEL | task outcome ledger validator — ledger ফাইল নেই |
| `scripts/ci/mutation_lease.py` | 433 | DEL | remote mutation lease (#4200 draft) — কেউ ব্যবহার করে না |
| `scripts/ci/transit_prune_cli.py` | 85 | DEL | ephemeral transit pipeline prune — transit pipeline আর নেই |
| `scripts/ci/validate_links.py` | 394 | DUP | markdown link validator (৩টা কপি; দুটো 100% একই) |
| `scripts/ci/validate_md_links_seq04.py` | 179 | DUP | markdown link validator (৩টা কপি; দুটো 100% একই) |
| `scripts/ci/verify_frontend_build_contract.py` | 231 | DEL | frontend build validator — frontend এই রেপোতে নেই |
| `scripts/db/auto_seed.py` | 118 | DEL | auto seed স্ক্রিপ্ট — পুরনো schema |
| `scripts/db/run_migration.py` | 34 | DEL | নিজেই 'Setup database url' shim |
| `scripts/deploy/canary_deploy.py` | 365 | DEL | blue/green ও canary — Render free tier-এ এই মডেল চলে না; render_canary লাইভ |
| `scripts/devops/devops_ai_scribe.py` | 613 | DEL | AI scribe historian — কেউ চালায় না |
| `scripts/docs/__init__.py` | 1 | PKG | package marker |
| `scripts/docs/auto_adr_generator.py` | 258 | DEL | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা |
| `scripts/docs/auto_api_doc_sync.py` | 345 | DEL | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা |
| `scripts/docs/auto_readme_update.py` | 220 | DEL | auto ADR/API doc/README generator — CI-তে নেই, docs generated পথ আলাদা |
| `scripts/git/optional_poetry.py` | 38 | DEL | optional-poetry pre-commit wrapper — .pre-commit-config.yaml এটা ডাকে না; CI uv/pip lock ব্যবহার করে |
| `scripts/i18n/bangla_translator.py` | 256 | DEL | সাধারণ Bangla translator টেমপ্লেট |
| `scripts/migrate_logging_imports.py` | 37 | DEL | এককালীন logging import migration — কাজ শেষ |
| `scripts/monitoring/superai_log_analyzer.py` | 965 | DEL | লোকাল CPU monitor / log analyzer টেমপ্লেট |
| `scripts/ops/audit/system_deep_scan_2026_09_15.py` | 312 | DEL | পুরনো তারিখের snapshot কপি (99% মিল) |
| `scripts/ops/auto_marketing_skill_forge.py` | 261 | DEL | Firestore-ভিত্তিক marketing skill forge |
| `scripts/ops/bots/auto_daily_standup_bot.py` | 257 | DEL | নিজেই DEPRECATED standup bot |
| `scripts/ops/codegraph_integration.py` | 281 | DEL | codegraph integration — বাহ্যিক টুল সেটআপ নেই |
| `scripts/ops/gitlab_mirror_sync.py` | 204 | DEL | GitLab mirror — GitLab ব্যবহার হয় না |
| `scripts/ops/inspect_rename_candidates.py` | 35 | DEL | 35 লাইনের এককালীন rename খোঁজা |
| `scripts/ops/merge_and_consolidate_docs.py` | 107 | DEL | এককালীন docs consolidation/archival |
| `scripts/ops/multi_model_validator.py` | 268 | DEL | multi-model validator — কেউ চালায় না |
| `scripts/ops/resource_collection/run_all_collectors.py` | 2 | DEL | redirect shim (2 লাইন) |
| `scripts/quality/check_ollama_test_coverage.py` | 282 | DEL | Ollama দিয়ে টেস্ট জেনারেট — লোকাল-only |
| `scripts/quality/docs_drift_check.py` | 124 | DEL | STATUS.md/task_progress.md drift — এই ফাইলগুলো নেই |
| `scripts/tenant/__init__.py` | 1 | PKG | package marker |
| `scripts/tenant/auto_tenant_health_report.py` | 670 | DEL | tenant health/setup টেমপ্লেট — Firestore-ভিত্তিক |
| `scripts/tenant/auto_tenant_setup.py` | 437 | DEL | tenant health/setup টেমপ্লেট — Firestore-ভিত্তিক |
| `scripts/testing/_gen_services.py` | 898 | DEL | service scaffolding generator — এককালীন |
| `scripts/tower/p0_3663_acceptance_probe.py` | 403 | DEL | নির্দিষ্ট P0 #3663-এর এককালীন acceptance probe |
| **মোট 59টা** | **15,387** | | |

## ১১. Guardian dispatcher ফিক্স ও P1 wiring (এই PR-এর দ্বিতীয় ধাপ)

**Guardian:** আগে শুধু CI workflow আর Makefile non-Python caller হিসেবে গণ্য হত। এখন `.pre-commit-config.yaml`, `.githooks/*`, `.github/constitution/rules.yml` আর প্রতিটা `skills/*/SKILL.md`-এর `entry:` caller। `*.sh` ফাইলগুলো মাঝের নোড (`@path.sh`, নতুন `shell` edge): কোনো লাইভ caller (workflow, hook, Python subprocess বা অন্য লাইভ `.sh`) তাকে ডাকলে তবেই তার টার্গেট লাইভ। SKILL.md-র গদ্য আর git pathspec exclusion (`':!x.py'`) caller নয়। dir-relative পাথ (`$(dirname "$0")/x.py`) exact module-এ resolve হয়, longest-prefix fallback ছাড়া।

ফলাফল: unreachable **378 → 359** (dispatcher) **→ 355** (P1 wiring)। নতুন কোনো unreachable নেই।

### dispatcher-এর কারণে reachable (19টা, CSV status `reachable_dispatcher`)

| ফাইল | রায় | লাইন |
|---|---|---:|
| `scripts/agents/acquire_role_slot.py` | LIVE | 515 |
| `scripts/agents/create_issue.py` | LIVE | 876 |
| `scripts/agents/gh_label_ensure.py` | LIVE | 137 |
| `scripts/agents/group_taxonomy.py` | LIVE | 323 |
| `scripts/agents/issue_fingerprint.py` | LIVE | 275 |
| `scripts/agents/task_contract_schema.py` | LIVE | 290 |
| `scripts/ci/check_ci_failures.py` | LIVE | 136 |
| `scripts/ci/claim_lease.py` | LIVE | 407 |
| `scripts/ci/cleanup_stale_branches.py` | LIVE | 160 |
| `scripts/ci/create_cross_repo_patch.py` | LIVE | 118 |
| `scripts/ci/create_group_issue.py` | LIVE | 262 |
| `scripts/ci/issue_queue_manager.py` | LIVE | 481 |
| `scripts/ci/mark_branch_state.py` | LIVE | 212 |
| `scripts/ci/mirror_parent_linker.py` | LIVE | 213 |
| `scripts/ci/scan_secret_logs.py` | LIVE | 80 |
| `scripts/git/__init__.py` | PKG | 1 |
| `scripts/git/auto_sync_main.py` | LIVE | 188 |
| `skills/agent-cadence-dispatcher/scripts/dispatch.py` | LIVE | 58 |
| `skills/ai-knowledge-acquisition/scripts/validate_record.py` | LIVE | 285 |

### CI-তে wire করা (4টা, CSV status `wired_ci`)

| ফাইল | রায় | লাইন |
|---|---|---:|
| `scripts/ci/check_mcp_policy_parity.py` | WIRE | 213 |
| `scripts/ci/generate_mcp_policy.py` | MANUAL | 188 |
| `scripts/ci/tenant_negative_battery.py` | WIRE | 89 |
| `scripts/security/idor_runtime_matrix.py` | WIRE | 229 |

- `check_mcp_policy_parity.py`: unified-pipeline-এর Tower contract step-এর পরে offline চলে (একই `npm ci`)। paths-filter-এ `core/mcp_policy*.py`, schema JSON আর generator যোগ হয়েছে, যাতে Python পাশের বদলেও gate চলে। এটা `generate_mcp_policy.py --check`-ও চালায়, তাই সেটাও এখন reachable। লোকালি PASS (151 combo, 63 tool)।
- `tenant_negative_battery.py` + `idor_runtime_matrix.py`: ops-maintenance-এ নতুন `access-control-probes` arm। DAST-এর নীতি মেনে শুধু `vars.STAGING_BASE_URL`-এ চলে, production host হলে প্রত্যাখ্যান করে। schedule বা run_all-এ চলে না, শুধু `arms=access-control-probes` দিয়ে। secret না থাকলে notice দিয়ে skip করে। দরকারি secret: `STAGING_CUSTOMER_TOKEN`, (ঐচ্ছিক) `STAGING_ADMIN_ENDPOINT_TOKEN`, `IDOR_USER_A/B_EMAIL/PASSWORD`; var: `IDOR_RESOURCES`।
- `coverage_quality_gate.py` / `coverage_cache_keys.py`: **ইচ্ছাকৃতভাবে wire করা হয়নি।** কোনো workflow এখন `--cov` চালায় না, আর PR battery পুরো suite-এর ছোট অংশ, তাই পুরনো threshold (critical 60%, overall 43%) দিলে gate ভুলভাবে লাল হবে। আগে একটা nightly full-suite coverage job আর threshold-এর নতুন মাপ লাগবে; সেটা owner-এর সিদ্ধান্ত।

## ১২. ব্যাচ ২: শুধু নিজের টেস্টে উল্লেখ থাকা DEL/DUP

**বাছাই:** 🔴/🟠 রায়ের যে ৭২টা মডিউলের নাম শুধু টেস্টে ছিল, তাদের প্রতিটার সব রেফারেন্স আবার খোঁজা হয়েছে (মডিউল পাথ, ডটেড নাম, ফাইলের নাম)। ৩৭টার রেফারেন্স ছিল শুধু টেস্ট আর baseline/inventory-তে; বাকি ৩৫টা কোনো কোড/কনফিগে উল্লেখিত, তাই সেগুলো **এই ব্যাচে নেই** (প্রতিটা হাতে যাচাই করে ব্যাচ ৩-এ)।

৩৭টার মধ্যে ৬টা ইচ্ছা করে রাখা হয়েছে:

- `scripts/ci/retire_ops_mirrors.py`: এর টেস্ট পুরো রেপোর ওপর লাইভ ratchet চালায় (scripts/ ↔ scripts/ops/ twin আবার যেন না ফেরে)। রায় এখন কার্যত MANUAL + ratchet।
- `scripts/ci/smart_priority_merger.py`: দুটো টেস্ট একে 'জীবিত মডিউল' বলে; DUP রায় আবার যাচাই দরকার।
- `scripts/ci/staggered_rolling_train.py`: ৬৯৩ লাইনের শেয়ার্ড টেস্ট (`test_federation_transit.py`) কয়েকটা tier একসাথে টেস্ট করে।
- `scripts/deploy/render_rollback.py`: `render_suspension_guard.py`-এর সাথে জোড়া (সেটা কোড-রেফারেন্স দলে)।
- `gateway/service/router.py`, `scripts/agents/router.py`: guardian আর টেক্সট-স্ক্যান দুটোই এদের unused দেখায়, কিন্তু `pytest --collect-only` ধরেছে যে টেস্ট `sys.path` বদলে বেয়ার নামে import করে (`from service.router import ADAPTER_REGISTRY`, `from router import DynamicRouter`)। তাই রাখা হয়েছে।

**যাচাই:** মুছার আগে ও পরে পুরো স্যুটের `pytest --collect-only` তুলনা: নতুন কোনো import error নেই। প্রভাবিত টেস্টগুলো (tests/ci, core/tests/scripts ইত্যাদি, ~১৭৭০টা) base-এর সাথে তুলনা: নতুন কোনো failure নেই। guard roster (fast, changed-filtered) 90/91 পাস; বাকি একটা (`bandit_sast_guard`, `semgrep_guard.py` B404/B607) main-এও ফেল করে।

**সাথে যা পরিষ্কার করা হয়েছে:**

- ১৬টা টেস্ট ফাইল পুরো মুছে ফেলা হয়েছে, কারণ এগুলো শুধু মুছে ফেলা মডিউলই টেস্ট করত: `core/tests/ai/test_mlops_scripts.py`, `tests/test_model_drift_baseline.py`, `core/tests/scripts/test_billing_fraud_detector.py`, `core/tests/scripts/test_billing_usage_reporter.py`, `core/tests/scripts/test_validate_pr_metadata.py`, `tests/ci/test_actions_quota_check.py`, `tests/test_a2a_protocol.py`, `tests/test_autonomous_audit.py`, `tests/test_board_issue_janitor.py`, `tests/test_federation_ci_watchdog.py`, `tests/test_live_pr_auditor.py`, `tests/test_pr_archive_indexer.py`, `tests/test_pr_patch_recorder.py`, `tests/test_run_face_tests.py`, `tests/test_vault_failclosed.py`, `tests/unit/test_migrate_docs_to_archive.py`।
- শেয়ার্ড টেস্ট থেকে শুধু সংশ্লিষ্ট লাইন সরানো হয়েছে: `test_providerregistry_names`, `test_finding_names`, `test_reportgenerator_names`, `test_severity_ssot`, `test_github_models_retired_1506`, `test_render_mcp_account_binding`, `test_scope_gate_dot_paths`, `test_label_policy`, `test_dead_import_drift`, `test_p0_autonomous_agent_bus`, `scripts/ci/test_parity_guard.py`। হার্ডকোড করা গণনা (`== 12`, `== 4`) বদলে `len(RENAMED)` করা হয়েছে।
- baseline: bandit (findings + ৫টা relocation, totals হালনাগাদ), silent_errors, test_parity, `config/ci/full-suite-baseline.json`, `internal_topology_baseline.txt`, guard_inventory register (৪টা)। সবগুলো shrink-only।
- `env_registry.json`, `provider_key_inventory.json`, `key_surface_minimap.json` হাতে বদলানো হয়নি: এগুলো `generated_at`-সহ স্ন্যাপশট, নিজেদের generator দিয়ে নতুন করে তৈরি হয়।

ফলাফল: unreachable **355 → 324**।

| ফাইল | লাইন | রায় | কারণ |
|---|---:|---|---|
| `gateway/agents/external_agents/control/router.py` | 204 | DUP | core.external_agents mirror; core.api.routes-এর external agents router লাইভ |
| `gateway/serve.py` | 98 | DUP | #336-এর পুরনো ASGI entrypoint; production এখন gateway.service.app |
| `scripts/advanced_analysis/llm_cost_projector.py` | 1185 | DEL | স্ট্যাটিক কোড থেকে আনুমানিক LLM খরচ — আসল খরচ runtime-এ মাপা হয় |
| `scripts/advanced_analysis/pydantic_schema_consistency_checker.py` | 1169 | DUP | pydantic schema consistency |
| `scripts/agents/a2a_messaging_bus.py` | 266 | DEL | A2A wakeup bus; Tower mailbox আগেই আছে, কেউ চালায় না |
| `scripts/agents/pr_lifecycle_guard.py` | 489 | DUP | PR lifecycle guard |
| `scripts/agents/validate_pr_metadata.py` | 222 | DUP | PR metadata validation |
| `scripts/ai/bias_detector.py` | 329 | DEL | সাধারণ bias detector টেমপ্লেট, রেপোর সাথে যুক্ত নয় |
| `scripts/ai/model_drift_detector.py` | 362 | DEL | সাধারণ model drift টেমপ্লেট |
| `scripts/ai/model_version_manager.py` | 536 | DEL | নিজের SQLite model registry — আসল registry gateway/model_registry.json |
| `scripts/ai/prompt_injection_tester.py` | 303 | DUP | prompt injection tester |
| `scripts/billing/fraud_detector.py` | 423 | DEL | Firestore-ভিত্তিক fraud detector টেমপ্লেট |
| `scripts/billing/usage_reporter.py` | 431 | DUP | usage reporter |
| `scripts/ci/audit_suite.py` | 380 | DEL | constitutional layer-order audit (#2682) — CI-তে নেই |
| `scripts/ci/autonomous_audit.py` | 250 | DUP | repo-wide quality/security audit |
| `scripts/ci/build_release_evidence.py` | 74 | DUP | release evidence bundle |
| `scripts/ci/federation_ci_watchdog.py` | 1257 | DUP | federation CI watchdog |
| `scripts/ci/group_closeout_janitor.py` | 315 | DUP | group closeout janitor |
| `scripts/ci/issue_router.py` | 167 | DUP | issue auto-label/prioritize |
| `scripts/ci/live_pr_auditor.py` | 162 | DUP | open PR auditor |
| `scripts/ci/merge_train_rollup.py` | 600 | DEL | rules.yml নিজেই (লাইন ~657) একে 'dead script' বলে; কোনো caller নেই |
| `scripts/ci/pr_archive_indexer.py` | 294 | DUP | PR archive indexer |
| `scripts/ci/pr_patch_recorder.py` | 483 | DUP | PR patch recorder |
| `scripts/ci/run_face_tests.py` | 38 | DEL | pin test subset runner (38 লাইন) |
| `scripts/ci/schedule_render_rechecks.py` | 35 | DUP | Render cooldown recheck scheduler |
| `scripts/ci/transit_prune.py` | 226 | DEL | ephemeral transit pipeline prune — transit pipeline আর নেই |
| `scripts/devops/_audit.py` | 365 | DEL | শুধু নিজের টেস্ট ছাড়া কোনো caller নেই; আগের 'platform_deep_audit helper' দাবি যাচাইয়ে টেকেনি |
| `scripts/devops/check_render_status.py` | 32 | DUP | ছোট Render API one-liner (DRY Phase 2) |
| `scripts/ops/actions_quota_check.py` | 125 | DUP | Actions quota guard |
| `scripts/ops/migrate_docs_to_archive.py` | 303 | DEL | এককালীন docs consolidation/archival |
| `scripts/security/auto_repair_cloudflare_vault.py` | 261 | DUP | Cloudflare vault repair (দুটো কাছাকাছি টুল) |
| **মোট 31টা** | **11,384** | | |

## ১৩. ব্যাচ ৩: কোনো কোড বা টেস্ট রেফারেন্স নেই এমন DUP

**বাছাই:** ব্যাচ ১ শুধু 🔴 আর হুবহু-কপি 🟠 নিয়েছিল। এবার বাকি ২৪৮টা খোলা DEL/DUP-এর সব রেফারেন্স আবার খোঁজা হয়েছে। ৬৮টার নাম কোনো কোড, কনফিগ বা টেস্টে ছিল না, ছিল শুধু baseline/inventory-তে। এরপর আরও তিনটা যাচাই:

1. প্রতিটা ফাইলের basename (`x.py`) **সব** tracked ফাইলে খোঁজা হয়েছে, Dockerfile, `.bat`, `.coveragerc`, `pyproject.toml` সহ। এতে ৪টা বাদ পড়েছে: ghost_tower-এর ৩টা টুল `.bat` লঞ্চার দিয়ে হাতে চালানো হয় (রায় এখন 🟡 MANUAL), আর `browser/playwright_manager.py`-এর একটা টেস্ট আছে।
2. `import <stem>` লাইন খোঁজা হয়েছে (`sys.path` কৌশল ধরতে)। ব্যাচ ২-এর অভিজ্ঞতা থেকে `scripts/agents/router.py` আর `scripts/devops/config/cli.py` বাদ।
3. `AGENTS.md`/skills/docs-এ agent-কে হাতে চালাতে বলা আছে কি না দেখা হয়েছে। `docs/architecture/MEMORY_OWNERSHIP_1093.md` বলে `ai_memory` টেবিলে লেখে `scripts/ai/memory_write.py`, তাই `memory_read/write` রাখা হয়েছে। `__init__.py` ফাইলগুলোও রাখা হয়েছে (তাদের প্যাকেজে অন্য ফাইল আছে)।

**যাচাই:** পুরো স্যুটের `pytest --collect-only` main-এর সাথে তুলনা: নতুন কোনো import error নেই। প্রভাবিত টেস্ট (১,৭৬৮টা): main-এ ১২টা failure, এখানেও সেই একই ১২টা। guard roster (fast, changed-filtered) 70/71 পাস; বাকি `bandit_sast_guard` (`semgrep_guard.py` B404/B607) main-এও ফেল করে।

**সাথে যা পরিষ্কার করা হয়েছে:** bandit (findings, ১৬টা relocation, totals), silent_errors, test_parity baseline, guard_inventory register (৪টা)। `docs/architecture/UNIVERSAL_PIPELINE_AND_GUARDS_CATALOG.md` `cross_pr_collision_detector.py` আর `detect_changed_tests.py`-কে চালু guard বলত, অথচ এদের কোনো caller ছিল না। সেখানে এখন লাইভ বিকল্পের নাম।

ফলাফল: unreachable **324 → 270**।

| ফাইল | লাইন | রায় | লাইভ বিকল্প |
|---|---:|---|---|
| `browser/ghost_tower/cookie_sync_scheduler.py` | 91 | DUP | browser.ghost_tower.sync_cookies_to_infisical + ops-maintenance schedule |
| `scripts/advanced_analysis/bengali_i18n_completeness_checker.py` | 762 | DUP | scripts.ci.check_i18n_keys |
| `scripts/advanced_analysis/dead_code_verified_finder.py` | 1016 | DUP | scripts.ci.architecture_gap_guardian + security.find_dead_code |
| `scripts/advanced_analysis/dependency_freshness_radar.py` | 1019 | DUP | scripts.ci.bump_candidate_probe + ci.py_dep_cve_guard |
| `scripts/advanced_analysis/endpoint_timeout_auditor.py` | 1036 | DUP | scripts.ci.timeout_policy_guard |
| `scripts/advanced_analysis/orphan_route_finder.py` | 811 | DUP | scripts.ops.feature_parity_sentinel + ops.wiring_atlas |
| `scripts/advanced_analysis/secret_rotation_reminder.py` | 735 | DUP | scripts.ci.secret_hygiene_guard |
| `scripts/agents/capability_lookup.py` | 116 | DUP | core.ecosystem_scout.gap_analyzer + core.capability_discovery |
| `scripts/agents/dynamic_naming.py` | 247 | DUP | scripts.agents.continuous_agent_loop / Tower bridge naming |
| `scripts/agents/smart_dispatcher.py` | 371 | DUP | scripts.agents.dynamic_router + agents.continuous_agent_loop |
| `scripts/agents/web_session_client.py` | 212 | DUP | core.web_ai_session_bridge |
| `scripts/audit/find_dead_modules.py` | 480 | DUP | scripts.ci.architecture_gap_guardian |
| `scripts/backup/backup_telegram.py` | 1087 | DUP | scripts.ops.teldrive_upload + ops.git_history_backup |
| `scripts/benchmark/superai_load_tester.py` | 945 | DUP | scripts.testing.performance_benchmark + scripts/k6 |
| `scripts/ci/audit_broad_exceptions.py` | 83 | DUP | scripts.ci.silent_exception_ratchet + ruff BLE001 |
| `scripts/ci/audit_resilience_boundaries.py` | 160 | DUP | scripts.ci.timeout_policy_guard |
| `scripts/ci/build_manual_task_report.py` | 106 | DUP | scripts.ci.owner_action_queue_guard |
| `scripts/ci/build_status_proof.py` | 131 | DUP | scripts.ci.tracker_freshness |
| `scripts/ci/cleanup_group_branches.py` | 215 | DUP | scripts.ci.cleanup_stale_branches |
| `scripts/ci/config_registry_evidence.py` | 99 | DUP | scripts.ci.check_config_contract |
| `scripts/ci/detect_changed_tests.py` | 221 | DUP | scripts.ci.full_suite_ratchet_gate / ci.pr_preflight_guard |
| `scripts/ci/mirror_issue_to_open.py` | 254 | DUP | scripts.ci.pipeline_failure_register + cross-repo-issue-sync.yml |
| `scripts/ci/production_certification.py` | 467 | DUP | scripts.ci.production_release_gate |
| `scripts/ci/production_mismatch_gate.py` | 97 | DUP | scripts.ci.generate_audit_summary + ci.production_release_gate |
| `scripts/ci/record_merge_learning.py` | 203 | DUP | scripts.ci.ingest_pr_knowledge + ci.decision_records |
| `scripts/ci/render_recheck_scheduler.py` | 58 | DUP | core.services.render_preflight_service + ops-maintenance schedule |
| `scripts/ci/security_headers_checker.py` | 92 | DUP | scripts.ops.zap_passive_production |
| `scripts/ci/vault_hygiene_check.py` | 296 | DUP | scripts.ci.secret_hygiene_guard + ci.build_secret_registry |
| `scripts/ci/verify_canonical_startup.py` | 103 | DUP | scripts.ci.service_entrypoint_census + .github/actions/health-probe |
| `scripts/ci/verify_preflight_evidence.py` | 66 | DUP | scripts.ci.deploy_preflight_guard |
| `scripts/core_engine/tool_ranker.py` | 453 | DUP | core.tools.resource_catalog |
| `scripts/db/ingest_knowledge.py` | 486 | DUP | core.scripts.import_knowledge_base + MCP memory tools |
| `scripts/deploy/add_secrets_to_infisical.py` | 80 | DUP | scripts.runtime.infisical_bootstrap / Infisical CLI |
| `scripts/deploy/infrastructure_as_code_validator.py` | 318 | DUP | scripts.ci.check_render_config_drift + ci.workflow_validity_guard |
| `scripts/devops/cloud_watchman.py` | 457 | DUP | core.agents.devops.multicloud_quota_monitor + monitoring.free_tier_watch |
| `scripts/devops/devops_security_scan.py` | 584 | DUP | scripts.ci.master_secret_shield + gitleaks |
| `scripts/devops/generate_modular_audits.py` | 946 | DUP | scripts.quality.self_audit_scan |
| `scripts/devops/run_local_audit.py` | 117 | DUP | scripts.quality.self_audit_scan |
| `scripts/devops/todo_manager.py` | 238 | DUP | scripts.ci.annotations_census_guard |
| `scripts/devops/zero_knowledge_secret_audit.py` | 126 | DUP | scripts.ci.check_secret_parity |
| `scripts/git/cross_pr_collision_detector.py` | 327 | DUP | scripts.ci.pr_preflight_guard + .github/actions/pr-merge-conflict-check |
| `scripts/maintenance/notify.py` | 47 | DUP | scripts.ops.send_alert |
| `scripts/operations/ingest_plans_to_rag.py` | 248 | DUP | scripts.knowledge.ingest_project_docs |
| `scripts/operations/sync_operational_truth.py` | 471 | DUP | scripts.operations.tower_db_bridge |
| `scripts/ops/build_pr_diff_index.py` | 104 | DUP | scripts.ci.ingest_pr_knowledge |
| `scripts/ops/check_advisory_surface.py` | 172 | DUP | scripts.agents.check_loop_contract_parity |
| `scripts/ops/mcp_platform_watcher.py` | 262 | DUP | scripts.ci.deploy_doctor + ci.mcp_tower_conformance_probe |
| `scripts/ops/security/delete_vault_duplicate_render_keys.py` | 110 | DUP | scripts.security.delete_vault_stale_keys |
| `scripts/quality/auto_improve_coverage.py` | 255 | DUP | core.tools.devops.auto_coverage_improver |
| `scripts/quality/auto_refactor_suggester.py` | 461 | DUP | scripts.devops.refactor_wiz |
| `scripts/security/auto_secret_rotate.py` | 102 | DUP | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |
| `scripts/security/verify_token_rotation.py` | 199 | DUP | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |
| `scripts/testing/api_contract_validator.py` | 1074 | DUP | scripts.ci.contract_fuzz_guard + ci.openapi_breaking_guard |
| `scripts/testing/log_anomaly_detector.py` | 713 | DUP | scripts.ops.detect_silent_errors |
| **মোট 54টা** | **19,929** | | |

## ১৪. ব্যাচ ৪: যাদের রেফারেন্স শুধু টেস্টে (বা টেস্ট/guard-এর তালিকায়)

**বাছাই:** বাকি ১৯১টা খোলা DEL/DUP-এর রেফারেন্স আবার খোঁজা হয়েছে। ৪০টার নাম কোনো চালু কোডে ছিল না, ছিল শুধু টেস্টে। এর মধ্যে ৫টা ব্যাচ ২-এর মতোই বাদ (`gateway/service/router.py`, `retire_ops_mirrors`, `smart_priority_merger`, `staggered_rolling_train`, `render_rollback`)। বাকি ৩৫টার জন্য আরও যাচাই:

1. basename আর `import <stem>` খোঁজা: ওগুলো শুধু নিজের টেস্ট থেকে import হয়। `core/eval/task_eval_set_v1.json`-এ `ingest_project_docs`-এর উল্লেখ আছে, তবে সেটা prompt-rubric-এর টেক্সট, আর লাইভ কপি `scripts/knowledge/ingest_project_docs.py` থাকছে। `tests/fixtures/brain_curriculum_fixture.json`-এ `check_status` একটা skill-এর নাম, ফাইলের নয়।
2. `gateway/routes/browser/` আর `gateway/agents/external_agents/providers/`: দুটো প্যাকেজেই শুধু `__init__.py` ছিল। `api.routes.browser` আর `external_agents.providers` import core-এর প্যাকেজে resolve হয় (pytest-এর `pythonpath = . core` আর `gateway/tests/conftest.py`), তাই gateway-এর কপি আসলে কেউ পড়ত না।
3. docs, AGENTS.md আর skills-এ এদের হাতে চালানোর কোনো নির্দেশ নেই।
4. প্রতিটা DUP-এর লাইভ বিকল্প রেপোতে আছে। `change_impact_detector`-এর বিকল্পের তালিকা থেকে `ci.detect_changed_tests` সরানো হয়েছে (ওটা ব্যাচ ৩-এ মোছা)।

**টেস্ট:** শুধু এই মডিউলগুলোর জন্য লেখা ১৬টা ফাইল (১,০৮৪ লাইন) মডিউলের সাথেই মোছা হয়েছে: `scripts/ai/test_*` (৫টা) + `conftest.py` + `baseline_commands.json`, আর `tests/test_{ast_core,ast_graph_index,controller_evidence,federation_dispatch,genai_export,learning_feedback,migrate_svc_id,s13_knowledge_graph}.py`, `tests/ci/test_env_var_reconciler_post_rename_1506.py`। যেসব টেস্ট অনেক মডিউল একসাথে দেখে, সেগুলো থেকে শুধু মোছা পাথগুলো সরানো হয়েছে: `test_finding_names`, `test_reportgenerator_names`, `test_severity_ssot`, `test_lifecycle_ssot`, `test_providerregistry_names`, `test_scraperequest_names`, `test_dead_import_drift`, `test_repo_paths`। `scripts/ci/test_parity_guard.py`-এর ALLOWLIST থেকে ১১টা এন্ট্রি সরেছে।

**যাচাই:** পুরো স্যুটের `pytest --collect-only` base-এর সাথে তুলনা: একই ১০টা পুরনো collection error, নতুন কোনো error নেই। শুধু মোছা টেস্টগুলো বাদ পড়েছে (16,308 → 16,217)। প্রভাবিত টেস্ট আর baseline-এর টেস্ট base-এর মতোই পাস করে; একমাত্র পার্থক্য `test_script_index_freshness`, যেটা commit-এর পর পাস করে। guard roster (fast, changed-filtered) 90/91 পাস; বাকি `bandit_sast_guard` (`semgrep_guard.py` B404/B607) main-এও ফেল করে। `test_parity_guard` আর `detect_silent_errors`-এর ফল base-এর সাথে হুবহু এক।

**সাথে যা পরিষ্কার করা হয়েছে:** bandit baseline (১৪টা ফাইল, ৫টা relocation; totals 353 ফাইল / 1,795 finding / 638 pair), silent_errors (৫০টা), test_parity (৫টা), duplication baseline (`scripts/ai/conftest.py` mirror জোড়া; `unregistered_mirrors` 2 → 1)। guardian map, README আর `scripts/ops/_INDEX.md` নতুন করে তৈরি করা হয়েছে।

ফলাফল: unreachable **270 → 235**। reachable মডিউলের সংখ্যা বদলায়নি (1,818), অর্থাৎ চালু কোনো কোড মোছা হয়নি।

| ফাইল | লাইন | রায় | লাইভ বিকল্প |
|---|---:|---|---|
| `browser/ghost_tower/check_status.py` | 55 | DUP | browser.ghost_tower.check_cookies_status |
| `gateway/agents/external_agents/providers/__init__.py` | 11 | DUP | core.external_agents.* |
| `gateway/routes/browser/__init__.py` | 276 | DUP | core.api.routes.browser |
| `scripts/advanced_analysis/config_single_source_enforcer.py` | 1120 | DUP | scripts.ci.check_config_control_plane + ci.validate_config_registry |
| `scripts/advanced_analysis/env_var_reconciler.py` | 989 | DUP | scripts.ci.validate_config_registry + ci.generate_env_example --check |
| `scripts/advanced_analysis/error_handling_consistency_checker.py` | 1240 | DUP | scripts.ops.detect_silent_errors + ci.silent_exception_ratchet |
| `scripts/agents/context_graph_resolver.py` | 561 | DEL | scripts.agents.smart_context_selector + ci.sync_graph_to_memory |
| `scripts/agents/dynamic_credential_broker.py` | 274 | DUP | scripts.agents.credential_manager |
| `scripts/agents/genai_export.py` | 251 | DUP | core.observability.telemetry |
| `scripts/agents/issue_revalidator.py` | 308 | DEL | scripts.ci.closure_live_state_gate |
| `scripts/agents/learning_feedback.py` | 143 | DEL | scripts.agents.agent_solution_memory |
| `scripts/agents/loop_cadence.py` | 20 | DEL | scripts.agents.continuous_agent_loop |
| `scripts/agents/loop_common.py` | 69 | DEL | scripts.agents.loop_v1 |
| `scripts/agents/mcp_presence_tracker.py` | 117 | DUP | MCP Tower presence/heartbeat (TS) |
| `scripts/agents/skill_effectiveness_report.py` | 29 | DEL | scripts.agents.skill_bundle |
| `scripts/agents/zai_browser_worker.py` | 195 | DEL | gateway.service.providers (API-ভিত্তিক) |
| `scripts/ai/baseline_commands.py` | 61 | DEL | scripts.ci.run_all_guards |
| `scripts/ai/change_impact_detector.py` | 123 | DUP | scripts.ci.pr_preflight_guard |
| `scripts/ai/drift_checks.py` | 68 | DUP | scripts.ci.check_render_config_drift + ci.check_config_control_plane |
| `scripts/ai/evidence_bundle.py` | 61 | DUP | scripts.ci.publish_ci_attestation + ci.render_deploy_attestation |
| `scripts/ai/repository_metadata_index.py` | 62 | DUP | scripts.ops.generate_script_index + ci.generate_module_capability_matrix |
| `scripts/ci/ast_core.py` | 125 | DEL | stdlib ast (Python built-in) |
| `scripts/ci/controller_evidence_verify.py` | 197 | DEL | scripts.ci.publish_ci_attestation |
| `scripts/ci/federation_dispatch.py` | 237 | DUP | scripts.ci.hourly_satellite_batcher |
| `scripts/ci/migrate_svc_id.py` | 61 | DEL | — |
| `scripts/ci/pr_conflict_check.py` | 127 | DUP | .github/actions/pr-merge-conflict-check |
| `scripts/ci/project_health_check.py` | 698 | DUP | scripts.ops.master_health_check + quality.self_audit_scan |
| `scripts/ci/validate_ci_runner_sha.py` | 60 | DEL | scripts.ci.runner_hierarchy_guard |
| `scripts/ci/validate_md_links.py` | 204 | DUP | scripts.ci.docs_link_integrity_guard |
| `scripts/ci/vault_push_missing.py` | 75 | DEL | scripts.ci.secret_hygiene_guard |
| `scripts/deploy/blue_green_deploy.py` | 351 | DEL | scripts.ci.render_canary |
| `scripts/ops/ast_graph_index.py` | 182 | DEL | core.tools.knowledge.repo_deep_indexer |
| `scripts/ops/ingest_project_docs.py` | 134 | DUP | scripts.knowledge.ingest_project_docs |
| `scripts/ops/keepalive_scraper.py` | 35 | DUP | keepwarm (unified-pipeline/ops-maintenance) + ci.secondary_service_probes |
| `scripts/ops/tower_discovery_probe.py` | 202 | DUP | scripts.ci.mcp_tower_conformance_probe + ci.public_surface_guard |
| **মোট 35টা** | **8,721** | | |

## ১৫. ব্যাচ ৫: রেফারেন্স শুধু মন্তব্যে, তালিকায় বা মৃত কোডে + guardian ফিক্স

**বাছাই:** ব্যাচ ৪-এর পর বাকি ১৫৬টা খোলা DEL/DUP-এর সব রেফারেন্স আবার খোঁজা হয়েছে, আর প্রতিটা কোড-রেফারেন্সের লাইন পড়ে দেখা হয়েছে। ২৯টার কোনো কোড-রেফারেন্স নেই (ব্যাচ ৪-এর মোছায় কয়েকটা মুক্ত হয়েছে), ৭৩টার ঠিক একটা। যেগুলো মোছা হয়েছে, তাদের একমাত্র রেফারেন্স ছিল এর কোনো একটা:

- মন্তব্য বা docstring (যেমন `scripts/lib/render_client.py`-এর "এই স্ক্রিপ্টগুলো migrate হয়েছে" তালিকা, alembic মাইগ্রেশনের নোট);
- একই নামের function বা method (`fetch_logs`, `find_duplicates`), অর্থাৎ false positive;
- এমন মডিউল যেটা নিজেও মৃত, আর একই ব্যাচে মোছা হচ্ছে (`execution_bridge` ↔ `execution_executor`, `scripts/ci/migration_safety_diff.py` shim);
- `sprawl_guard.py`-এর legacy নামের তালিকা। এটা শুধু `scripts/` রুটের ফাইল দেখে, আর এরা রুটে নেই।

**ইচ্ছা করে বাদ রাখা হয়েছে** (খোলা থাকছে):

- `regression_scanner`: `.agents/prompts/MASTER_KICKOFF_PROMPT.md` agent-কে এটা চালাতে বলে।
- `dispatch_task_all_agents`: `check_slot_registry_drift.py` ফাইলটা সরাসরি পড়ে।
- `auto_firestore_backup`: `drill_preflight.py` ব্যাকআপ-ড্রিলে এটা থাকবে বলে আশা করে।
- `auto_dead_code_remover`: লাইভ `find_dead_code.py` ইউজারকে এটা চালাতে বলে।
- `supreme_ops`: অপারেটর CLI, cookies wiring-এর টেস্ট আছে।
- `sync_modules_list`: `MODULES_LIST.md`-এর generator।
- `render_suspension_guard`: রাখা `render_rollback`-এর dependency।
- `regen_all_artifacts.sh`-এর চেইন (`architecture_check`, `generate_route_consumer_inventory`, `generate_status_proof`, `validate_route_registry`, `circular_import_mapper`, `circle_architecture_gate`) আর `pre_merge_guard.py`-এর চেইন (`check_service_topology`, `verify_api_contract`): অপারেটর টুল, তাই মালিকের সিদ্ধান্ত লাগবে। **→ মালিক মুছতে বলেছেন, ব্যাচ ৬-এ মোছা হয়েছে (§১৬)।**
- যেসব মডিউলের টেস্ট বড় শেয়ার্ড ফাইলে, বা যেটা লাইভ hook আছে এমন জায়গায় বসে: `scope_gate`, `role_registry`, `automation_watchdog`, `self_healing_reporter` ×২, `health_incident_plane_guard`, `service_latency_probe`, `capability_router`, `agent_runner`, `devops/config/*`।

**Guardian বাগ ফিক্স:** `from scripts.advanced_analysis import duplicate_logic_detector`-এর মতো import-এ প্যাকেজটা namespace package (কোনো `__init__.py` নেই), তাই strict resolve ব্যর্থ হত আর edge নিঃশব্দে হারিয়ে যেত। এখন `package.name` submodule হিসেবে resolve হয় (self-test-এ নতুন case)। ফলে `duplicate_logic_detector` (লাইভ `scripts/ci/detect_new_duplicates.py` lazy import করে) আর তার dependency `importer_graph` এখন reachable। রায় DUP থেকে LIVE (CSV status `reachable_guardian_fix`)। অন্য কোনো মডিউলের অবস্থা বদলায়নি।

**টেস্ট:** শুধু এই মডিউলগুলোর জন্য লেখা ৮টা ফাইল মোছা হয়েছে: `core/tests/scripts/test_{agent_dashboard,agent_dashboard_registry_contract,agent_trace,generate_firebase_config,firebase_config_real_repo_e2e}.py`, `tests/test_{claim_ttl_expirer,execution_bridge,execution_executor}.py`। `agent_dashboard`-এর ৯টা টেস্ট আগে থেকেই full-suite known-red তালিকায় ছিল (ভাঙা)। `core/tests/scripts/test_create_discovery_issue.py` রাখা হয়েছে, কারণ ওটা লাইভ `create_issue.py` টেস্ট করে। শেয়ার্ড টেস্ট থেকে শুধু মোছা অংশ সরানো হয়েছে: `test_repo_target_parity` (একটা ফাংশন), `test_dead_import_drift`, `test_bridge_pushable` (একমাত্র offender-ফাইল মোছায় তার baseline খালি), `core/tests/conftest.py` (২টা collect_ignore)।

**সাথে যা পরিষ্কার করা হয়েছে:**

- shrink-only baseline: bandit (২০টা ফাইল, ৬টা relocation; totals 333 ফাইল / 1,712 finding / 600 pair), silent_errors (৭৭টা), test_parity (১৩টা), full-suite known-red (১০টা), guard_inventory register (22 → 19)।
- এক্সেপশন/তালিকার এন্ট্রি: `check_hardcoded_deployment_config.py`-এর ৩টা এক্সেপশন (offender তালিকা আগের মতোই, বাকি সব এক্সেপশন resolve হয়), `test_parity_guard`-এর ২টা, `sprawl_guard`-এর ১০টা নাম।
- ডক: `docs/architecture/BROWSER_AUTOMATION_SUBSYSTEM.md` এখন `core/playwright_manager.py`-তে লিংক করে (হুবহু কপি ছিল, লাইন নম্বর −১)। guards catalog আর cache-ownership ডকে লাইভ বিকল্পের নাম বসানো হয়েছে।

**যাচাই:** পুরো স্যুটের `pytest --collect-only`: একই ১০টা পুরনো error, শুধু মোছা টেস্টগুলো বাদ (16,218 → 16,134)। প্রভাবিত টেস্ট (২২৮টা): base-এর মতোই। `test_parallel_sessions`-এর ৪টা failure base-এও আছে।

ফলাফল: unreachable **235 → 184** (49টা মোছা + ২টা guardian ফিক্সে লাইভ প্রমাণিত); reachable **1,818 → 1,820**।

| ফাইল | লাইন | রায় | লাইভ বিকল্প |
|---|---:|---|---|
| `browser/playwright_manager.py` | 104 | DUP | core.playwright_manager |
| `scripts/advanced_analysis/api_contract_diff.py` | 1244 | DUP | scripts.ops.feature_parity_sentinel |
| `scripts/advanced_analysis/db_model_drift_checker.py` | 1453 | DUP | scripts.ci.check_database_schema + core.db_schema_gate |
| `scripts/agents/agent_dashboard.py` | 575 | DEL | scripts.ci.mission_control_status + core.api.routes.admin_dashboard |
| `scripts/agents/agent_trace.py` | 440 | DEL | scripts.agents.agent_solution_memory + agents.continuous_agent_loop |
| `scripts/agents/claim_ttl_expirer.py` | 220 | DUP | MCP Tower claim-expiry watchdog + ops-maintenance 'Reconcile issue claims' |
| `scripts/agents/create_discovery_issue.py` | 385 | DUP | scripts.agents.create_issue --type discovery |
| `scripts/agents/ecosystem_learning.py` | 156 | DEL | core.ecosystem_scout + scripts/scout |
| `scripts/agents/execution_bridge.py` | 174 | DEL | core.runner.agent_runner |
| `scripts/agents/execution_executor.py` | 157 | DEL | core.runner.agent_runner |
| `scripts/agents/inventory_lint.py` | 310 | DEL | scripts.ci.guard_inventory |
| `scripts/agents/priority_queue_ledger.py` | 336 | DUP | scripts.ci.sync_pr_queue_labels + ci.pr_queue_consolidation |
| `scripts/audit/find_duplicates.py` | 281 | DUP | scripts.ci.detect_new_duplicates + ci.duplication_guard |
| `scripts/ci/generate_types.py` | 518 | DUP | scripts.ci.contract_codegen_guard |
| `scripts/ci/migration_safety_diff.py` | 19 | DEL | scripts.ci.check_migration_safety |
| `scripts/ci/probe_live_status_453.py` | 293 | DEL | scripts.ci.fleet_contract_probe |
| `scripts/ci/reconcile_secrets_registry.py` | 164 | DUP | scripts.ci.build_secret_registry + ci.check_secret_parity |
| `scripts/ci/release_acceptance_gate.py` | 83 | DUP | scripts.ci.production_release_gate |
| `scripts/ci/validate_capability_inventory.py` | 119 | DEL | scripts.ci.generate_module_capability_matrix |
| `scripts/ci/verify_ci_attestation.py` | 114 | DUP | scripts.ci.publish_ci_attestation |
| `scripts/core_engine/multicatalog_search.py` | 405 | DUP | core.tools.resource_catalog |
| `scripts/deploy/check_render_svc.py` | 31 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/deploy/generate_firebase_config.py` | 265 | DEL | Supabase config |
| `scripts/deploy/trigger_render_deploy.py` | 31 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/devops/apply_tier_patch.py` | 272 | DEL | — |
| `scripts/diagnostics/superai_console_detective.py` | 903 | DEL | scripts.ops.detect_silent_errors |
| `scripts/health/superai_health_check.py` | 13 | DEL | scripts.ops.master_health_check |
| `scripts/i18n/rtl_support_checker.py` | 330 | DEL | — |
| `scripts/monitoring/cost_analyzer.py` | 757 | DUP | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |
| `scripts/monitoring/fetch_logs.py` | 33 | DEL | gh run view --log |
| `scripts/monitoring/sla_tracker.py` | 798 | DUP | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |
| `scripts/monitoring/superai_cpu_monitor.py` | 775 | DEL | Render metrics + core.observability |
| `scripts/ops/audit/system_defect_scan_2026_09_16.py` | 278 | DEL | scripts.audit.system_deep_scan / audit.system_defect_scan |
| `scripts/ops/audit_env_usage.py` | 246 | DUP | scripts.ci.validate_config_registry |
| `scripts/ops/audit_isolated_modules_and_capabilities.py` | 459 | DUP | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |
| `scripts/ops/audit_module_wiring.py` | 144 | DUP | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |
| `scripts/ops/audit_observability.py` | 258 | DUP | scripts.advanced_analysis.metrics_cardinality_auditor + ops.detect_silent_errors |
| `scripts/ops/download_all_pr_diffs.py` | 166 | DUP | scripts.ci.ingest_pr_knowledge |
| `scripts/ops/find_stub_data.py` | 289 | DUP | scripts.ci.hollow_read_guard |
| `scripts/ops/generate_api_health_report.py` | 74 | DUP | scripts.ops.master_health_check |
| `scripts/ops/health_check.py` | 72 | DUP | scripts.ops.master_health_check + .github/actions/health-probe |
| `scripts/ops/safety_guard.py` | 399 | DUP | core.tools.autonomy.tools.deploy_guard |
| `scripts/ops/supremeai_performance_benchmark.py` | 186 | DUP | scripts.testing.performance_benchmark |
| `scripts/ops/verify_capabilities.py` | 181 | DUP | scripts.ci.generate_module_capability_matrix |
| `scripts/security/audit_log_analyzer.py` | 847 | DEL | core.security.intelligence.behavioral_analyzer |
| `scripts/security/auto_find_blindspots.py` | 370 | DUP | scripts.ci.security_gate + ci.semgrep_guard |
| `scripts/security/fetch_ai_keys.py` | 152 | DUP | scripts.ci.infisical_loader / Infisical GitHub Action |
| `scripts/security/secrets_rotation_manager.py` | 590 | DUP | scripts.ci.secret_hygiene_guard + Infisical-এর নিজস্ব rotation |
| `scripts/testing/alert_manager.py` | 744 | DUP | scripts.ops.send_alert |
| **মোট 49টা** | **17,213** | | |

## ১৬. ব্যাচ ৬: মালিকের সিদ্ধান্ত (Rule 12 "Hard Cut")

মালিক দুটো সিদ্ধান্ত দিয়েছেন, যেগুলো §১৫-এ খোলা রাখা হয়েছিল:

**(ক) `gateway/agents/external_agents/` পুরোটা মোছা।** মোছার আগে যা যাচাই করা হয়েছে:

- `gateway/Dockerfile` শুধু `gateway/` কপি করে আর `gateway.service.app` চালায়। কোনো gateway টেস্ট, Dockerfile বা workflow এই প্যাকেজ import করে না।
- `core/external_agents/`-এর সাথে diff করা হয়েছে: `job_api` ২৩ লাইন, `state_manager` ৩ লাইন, `pr_manager` ১৪ লাইন আলাদা। সবই import-এর ক্রম আর logging স্টাইল, gateway কপিতে নিজস্ব কোনো লজিক নেই।
- ইস্যুতে "১৯টা ফাইল" লেখা ছিল। git-এ আসলে **৮টা** ফাইল ট্র্যাক করা (৩টা মডিউল + ৫টা `__init__.py`)। বাকিগুলো untracked `__pycache__`, সেটাও মুছে দেওয়া হয়েছে।

Mirror registry হালনাগাদ: `scripts/ci/mirror_registry.json` থেকে `in-repo/gateway-agents-{state_manager,pr_manager,job_api}` (11 → 8 এন্ট্রি), আর `scripts/ci/gateway_agents_mirror_baseline.json` থেকে ৩টা pair (6 → 3)। `mirror_registry_guard` আর `gateway_agents_mirror_drift_guard` দুটোই সবুজ। এতে #1100/#1085-এর merge-সিদ্ধান্তের এই অংশটা মিটে গেল (core কপিটাই SSOT)।

**(খ) `scripts/ci/regen_all_artifacts.sh` (169 লাইন) আর `scripts/ops/pre_merge_guard.py` মোছা,** সাথে যেসব মডিউল শুধু এই দুটো থেকে ডাকা হত। কোনো workflow বা Makefile এদের ডাকত না। CI চালায় `run_all_guards.py`, আর artifact auto-regen করে `ops-maintenance.yml`-এর job।

**ইচ্ছা করে রাখা হয়েছে** (`.sh`-এর চেইনে ছিল, কিন্তু অন্য জায়গা থেকে এখনো ডাকা হয়):

- `generate_route_inventory`, `generate_route_graph`, `generate_topology_mermaid`: `scripts/git/pre-push` hook (লাইন ১০২–১০৪) চালায়।
- `validate_router_imports`: `scripts/ops/pre_deploy_check.sh` আর `core/scripts/store_ci_roadmap_to_memory.py` ডাকে।
- `generate_module_capability_matrix`, `generate_domain_dependency_graph`: লাইভ entrypoint থেকে reachable।

**সাথে যা পরিষ্কার করা হয়েছে:**

- টেস্ট: `test_repo_target_parity`-এর gateway mirror-parity ফাংশন আর `_ALLOWLIST`-এর একটা এন্ট্রি। `test_task_contract_names`-এর gateway পাথ দুটো এখন core-এর পাথ দেখে। `test_finding_names` থেকে `PreMergeFinding`।
- shrink-only baseline: bandit (২টা ফাইল; totals 331 ফাইল / 1,702 finding / 594 pair), silent_errors (২৮টা), test_parity (৬টা), guard_inventory register (19 → 16), internal_topology (stale `scripts/pre_merge_guard.py` লাইন, আর `check_hardcoded_deployment_config.py` 4 → 3)।
- এক্সেপশন/তালিকা: `check_hardcoded_deployment_config.py`-এর ৩টা এক্সেপশন (offender আউটপুট base-এর সাথে হুবহু এক, সব এক্সেপশন resolve হয় 11/11), `sprawl_guard`-এর একটা নাম, `hardcode_config_scanner`-এর skip clause, `check_required_secrets`-এর docstring।

**যাচাই:** পুরো স্যুটের `pytest --collect-only`: একই ১০টা পুরনো error, শুধু মোছা টেস্ট বাদ (16,134 → 16,132)।

ফলাফল: unreachable **184 → 166**; মোট মডিউল 2,004 → 1,986, reachable 1,820 (91.6%)।

| ফাইল | লাইন | রায় | লাইভ বিকল্প |
|---|---:|---|---|
| `gateway/agents/external_agents/__init__.py` | 13 | DUP | core.external_agents.* |
| `gateway/agents/external_agents/channels/__init__.py` | 7 | DUP | core.external_agents.* |
| `gateway/agents/external_agents/contracts/__init__.py` | 17 | DUP | core.external_agents.* |
| `gateway/agents/external_agents/control/__init__.py` | 17 | DUP | core.external_agents.* |
| `gateway/agents/external_agents/control/job_api.py` | 160 | DUP | core.external_agents.control.job_api |
| `gateway/agents/external_agents/control/state_manager.py` | 419 | DUP | core.external_agents.control.state_manager |
| `gateway/agents/external_agents/verification/__init__.py` | 22 | DUP | core.external_agents.* |
| `gateway/agents/external_agents/verification/pr_manager.py` | 228 | DUP | core.external_agents.verification.pr_manager |
| `scripts/advanced_analysis/circular_import_mapper.py` | 981 | DUP | scripts.ci.architecture_gap_guardian (cycle detection সেখানে যোগ করুন) + .importlinter |
| `scripts/audit/generate_route_consumer_inventory.py` | 749 | DUP | scripts.ops.feature_parity_sentinel |
| `scripts/ci/check_service_topology.py` | 119 | DUP | scripts.ci.service_entrypoint_census + ci.render_mesh_parity |
| `scripts/ci/circle_architecture_gate.py` | 82 | DEL | দরকার হলে .importlinter-এ core.circles contract যোগ করুন |
| `scripts/ci/generate_route_client_inventory.py` | 275 | DUP | scripts.ops.feature_parity_sentinel |
| `scripts/ci/generate_status_proof.py` | 367 | DUP | scripts.ci.tracker_freshness |
| `scripts/ci/validate_route_registry.py` | 82 | DUP | scripts.ci.wiring_integrity_guard + core router mount hygiene tests |
| `scripts/ci/verify_api_contract.py` | 160 | DUP | scripts.ops.feature_parity_sentinel + ci.openapi_breaking_guard |
| `scripts/governance/architecture_check.py` | 141 | DUP | scripts.ci.architecture_gap_guardian + .importlinter |
| `scripts/ops/pre_merge_guard.py` | 923 | DUP | scripts.ci.run_all_guards + ci.pr_preflight_guard |
| **মোট 18টা** (+ `regen_all_artifacts.sh`) | **4,762** | | |

## ১৭. ব্যাচ ৭: ব্যাচ ৬-এর পর আবার স্ক্যান — পুরো মৃত ফোল্ডার + মন্তব্য-শুধু রেফারেন্স

**বাছাই:** ব্যাচ ৬-এর পর বাকি ৮৭টা খোলা DEL/DUP আবার স্ক্যান করা হয়েছে। এবার `.md`, YAML, shell আর agent-নির্দেশনা ফাইলও দেখা হয়েছে, আর প্রতিটা কোড-রেফারেন্সের লাইন পড়া হয়েছে। মোছা হয়েছে:

- **পুরো ফোল্ডার, যার কোনো বাইরের caller নেই:** `scripts/ai/`, `scripts/resource_collection/`, `scripts/devops/config/`, `scripts/refactor/`, `scripts/benchmark/`।
- **`scripts/supremeai_toolkit/`-এর ৫টা ফাইল** (`cli`, `harvest`, `reusability_audit`, `standalone_check`, `__main__`)। `plan_guard.py` (MANUAL) আর `__init__.py` রাখা হয়েছে, `__init__`-এর `__all__` হালনাগাদ করা হয়েছে।
- **পুরনো Render wrapper:** `scripts/deploy/{check_render_auto_deploy,create_render_service,list_render_services,update_render_env2,update_render_image}`, `render_rollback` + `render_suspension_guard` (চেইন), `render_deploy_preflight`, `deploy_all_services`। লাইভ পথ: `scripts/lib/render_client.py`, `render_trigger_deploy`, `plan_render_deploys`।
- **false-positive রেফারেন্স:** যাদের একমাত্র "রেফারেন্স" ছিল একই নামের ভেরিয়েবল বা step id (`perf_benchmark` step id আসলে `performance_benchmark.py` চালায়, `run_all` dispatch input, `merge_policy()` ফাংশন, `runner_service` JSON key), বা মন্তব্য।

**ইচ্ছা করে রাখা হয়েছে:**

- `scripts/governance/lint_plans.py`: `scripts/agents/scope_gate.py` সত্যিই `TARGET_SCOPES` import করে। প্রথমে মোছা হয়েছিল, guardian `--check` dangling import ধরেছে, তাই ফেরত আনা হয়েছে।
- `render_build_budget_guard`: `test_render_build_minute_window.py`-এর ১২টা টেস্ট এর লজিক যাচাই করে।
- `health_incident_plane_guard` (24টা টেস্ট), `staggered_rolling_train` (`test_federation_transit`-এর বড় শেয়ার্ড ফাইল), `validate_frontend_build` (`test_config_contract`-এ FR-005 চুক্তি টেস্ট)।
- `check_slot_registry_drift`, `generate_route_*` (`pre-push` hook), `check_required_secrets` আর `validate_router_imports` (`pre_deploy_check.sh`), `superai_backup_manager` আর `auto_firestore_backup` (`drill_preflight`)।

**টেস্ট:** শুধু এই মডিউলগুলোর জন্য লেখা ৬টা ফাইল মোছা হয়েছে: `tests/test_{retire_ops_mirrors,capability_router,router}.py`, `core/tests/scripts/test_{intelligent_merger,smart_merger_auto_merge_safety,render_suspension_guard}.py`। শেয়ার্ড টেস্ট থেকে শুধু মোছা ফাইলের এন্ট্রি সরানো হয়েছে: `test_severity_ssot`, `test_enum_ssot_batch2`, `test_enum_sweep_complete`, `test_lifecycle_ssot`, `test_render_mcp_account_binding`, `test_code_review_remediation_guards`। `gateway/tests/test_web_session_fleet.py` থেকে শুধু `ADAPTER_REGISTRY` টেস্ট সরানো হয়েছে; লাইভ `WebSessionAdapter`-এর টেস্ট দুটো রাখা হয়েছে।

**সাথে যা পরিষ্কার করা হয়েছে:**

- shrink-only baseline: bandit (১১টা ফাইল, ৪টা relocation; totals 320 ফাইল / 1,639 finding / 565 pair), silent_errors (৪৮টা), test_parity (৬টা), guard_inventory register (16 → 15), duplication_baseline (`mixed_endings` 10 → 9)।
- এক্সেপশন/তালিকা: `check_hardcoded_deployment_config.py`-এর `mcp_conformance_selftest` এক্সেপশন (offender আউটপুট base-এর সাথে হুবহু এক), `sprawl_guard`-এর ৬টা নাম, `scripts/ops/ruff.toml`-এর একটা per-file ignore।
- মন্তব্য আর ডক: `render_client.py` docstring, `core/config/service_topology.yaml` (লাইভ planner `plan_render_deploys.py`), `scripts/monitoring/__init__.py`, `core/health/health_probes.py`, `core/main.py`, `core/contracts/canonical{,_status}.py`, `superai_quick_deploy.sh` (ভুল পাথের কারণে কখনো না-চলা `superai_transform` শাখা), `skills/provider-pool-failover/SKILL.md`, `MEMORY_OWNERSHIP_1093.md`, `CACHE_MODULE_OWNERSHIP.md`।

**যাচাই:** পুরো স্যুটের `pytest --collect-only`: একই ১০টা পুরনো error, শুধু মোছা টেস্টগুলো বাদ (16,132 → 16,049)। প্রভাবিত টেস্ট (৩৯৮টা) পাস।

ফলাফল: unreachable **166 → 118**; মোট মডিউল 1,986 → 1,938, reachable 1,820 (93.9%)।

| ফাইল | লাইন | রায় | লাইভ বিকল্প |
|---|---:|---|---|
| `gateway/agents/runner_service.py` | 264 | DEL | core.worker / core.services.worker |
| `gateway/capability_router.py` | 116 | DUP | gateway.service.pool + gateway.service.route_arbiter |
| `gateway/service/router.py` | 4 | DEL | gateway.service.providers |
| `scripts/advanced_analysis/migration_safety_diff.py` | 1213 | DUP | scripts.ci.check_migration_safety |
| `scripts/agents/router.py` | 104 | DEL | core.ai_routing |
| `scripts/ai/__init__.py` | 1 | PKG | child module-এর সাথে সিদ্ধান্ত |
| `scripts/ai/memory_read.py` | 123 | DUP | MCP Tower memory tools + core.memory |
| `scripts/ai/memory_write.py` | 169 | DUP | MCP Tower memory tools + core.memory |
| `scripts/benchmark/__init__.py` | 1 | PKG | child module-এর সাথে সিদ্ধান্ত |
| `scripts/benchmark/perf_benchmark.py` | 71 | DUP | scripts.testing.performance_benchmark |
| `scripts/ci/detect_deploy_targets.py` | 324 | DUP | scripts.ci.plan_render_deploys |
| `scripts/ci/mcp_conformance_selftest.py` | 153 | DUP | scripts.ci.mcp_tower_conformance_probe |
| `scripts/ci/merge_policy.py` | 57 | DUP | scripts.ci.merge_gate |
| `scripts/ci/render_deploy_preflight.py` | 260 | DUP | scripts.ci.deploy_preflight_guard + core.services.render_preflight_service |
| `scripts/ci/retire_ops_mirrors.py` | 302 | DEL | scripts.ci.mirror_drift_guard |
| `scripts/ci/smart_priority_merger.py` | 1899 | DUP | scripts.ci.merge_gate + ci.pr_queue_consolidation + ci.sync_pr_queue_labels |
| `scripts/ci/task_dashboard.py` | 274 | DUP | scripts.ci.mission_control_status |
| `scripts/deploy/check_render_auto_deploy.py` | 23 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/deploy/create_render_service.py` | 27 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/deploy/list_render_services.py` | 22 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/deploy/render_rollback.py` | 189 | DUP | unified-pipeline.yml rollback lane (docs/runbooks/rollback.md) |
| `scripts/deploy/render_suspension_guard.py` | 138 | DUP | scripts.ci.deploy_preflight_guard |
| `scripts/deploy/update_render_env2.py` | 37 | DEL | — |
| `scripts/deploy/update_render_image.py` | 35 | DUP | scripts.lib.render_client + ci.render_trigger_deploy |
| `scripts/devops/config/cli.py` | 60 | DUP | scripts.ci.validate_config_registry + core.configuration.config_validator |
| `scripts/devops/config/models.py` | 75 | DUP | scripts.ci.validate_config_registry + core.configuration.config_validator |
| `scripts/devops/config/rules.py` | 77 | DUP | scripts.ci.validate_config_registry + core.configuration.config_validator |
| `scripts/devops/config/validators.py` | 832 | DUP | scripts.ci.validate_config_registry + core.configuration.config_validator |
| `scripts/monitoring/capacity_planner.py` | 759 | DUP | scripts.monitoring.free_tier_watch + ops.redis_quota_monitor + ops.master_health_check |
| `scripts/ops/audit_underutilized_capabilities.py` | 217 | DUP | scripts.ci.architecture_gap_guardian + ops.wiring_atlas |
| `scripts/ops/checkpoint_update.py` | 154 | DUP | scripts.ci.tracker_freshness |
| `scripts/ops/deploy_all_services.py` | 191 | DUP | render.yaml (Blueprint) + ci.plan_render_deploys |
| `scripts/ops/generate_openapi.py` | 54 | DUP | core.scripts.validate_openapi + ci.openapi_breaking_guard |
| `scripts/ops/pre_commit_hook.py` | 282 | DUP | .pre-commit-config.yaml + .githooks/pre-push |
| `scripts/ops/rotate_lessons.py` | 83 | DEL | — |
| `scripts/refactor/__init__.py` | 1 | PKG | child module-এর সাথে সিদ্ধান্ত |
| `scripts/refactor/superai_transform.py` | 798 | DEL | — |
| `scripts/resource_collection/__init__.py` | 1 | PKG | child module-এর সাথে সিদ্ধান্ত |
| `scripts/resource_collection/api_clients.py` | 182 | DUP | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |
| `scripts/resource_collection/ossinsight/__init__.py` | 4 | DUP | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |
| `scripts/resource_collection/run_all.py` | 70 | DUP | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |
| `scripts/resource_collection/scrapers.py` | 535 | DUP | scripts.ops.resource_scraping.scrape + core.tools.resource_catalog |
| `scripts/supremeai_toolkit/__main__.py` | 19 | DUP | Makefile targets |
| `scripts/supremeai_toolkit/cli.py` | 131 | DUP | Makefile targets |
| `scripts/supremeai_toolkit/harvest.py` | 203 | DUP | Makefile targets |
| `scripts/supremeai_toolkit/reusability_audit.py` | 327 | DUP | Makefile targets |
| `scripts/supremeai_toolkit/standalone_check.py` | 364 | DUP | Makefile targets |
| `scripts/testing/auto_test_generator.py` | 591 | DUP | core.tools.code.auto_test_generator |
| **মোট 48টা** | **11,816** | | |

## ১৮. WIRE: definition-shadowing guard CI-তে যুক্ত

ব্যাচ ৭-এর পর পরের ধাপ ছিল WIRE তালিকার উপকারী guard-গুলো CI-তে যুক্ত করা। প্রথমটা `scripts/ci/audit_definition_shadowing.py`। একই নামের দ্বিতীয় `def`/`class` আগেরটাকে নিঃশব্দে বাতিল করে দেয়। এই রেপোতেই একবার `connect`-এর race-condition ফিক্স এভাবে বাতিল কপিতে হারিয়ে গিয়েছিল।

- **২টা আসল বাগ ফিক্স:**
  - `scripts/ci/admin_sovereignty_guard.py`: `quarantine_decision` দুবার সংজ্ঞায়িত ছিল। প্রথমটা পুরো মৃত ছিল, কারণ runtime-এ দ্বিতীয়টাই চলত। দ্বিতীয়টা domain-scope সহ backward-compatible, তাই প্রথমটা মোছা হয়েছে। আচরণ বদলায়নি।
  - `scripts/testing/test_runners.py`: দুটো স্ক্রিপ্ট জোড়া লাগানোর পর দুটো `main` ছিল। দ্বিতীয়টার নাম এখন `smoketest_main`। স্ক্রিপ্ট হিসেবে চালালে আচরণ একই থাকে, কারণ প্রতিটা `__main__` ব্লক নিজের entry point ডাকে।
- **guard মেরামত:** `DEFAULT_ROOTS` আগে ছিল `backend`, `tools` আর `scripts`। প্রথম দুটো রেপোতে আর নেই, তাই আসলে শুধু `scripts` স্ক্যান হত। এখন রুট `core`, `gateway`, `browser`, `scripts`, `skills`, `infrastructure` আর `.github/scripts`।
- **নতুন `--check` মোড:** read-only, কোনো ফাইল লেখে না, finding থাকলে exit 1। ফিক্সের পর ট্রি-তে শূন্য finding, তাই gate strict, ratchet নয়।
- **wiring:** `run_all_guards.py`-এর fast lane আর `run_guards.py`-এর `WATCH_PATHS`। guard register 15 → 14। test_parity baseline থেকে এন্ট্রি সরানো হয়েছে, কারণ এখন নিজস্ব টেস্ট আছে (`tests/test_audit_definition_shadowing.py`, ১৫টা)।
- **CSV:** `status=wired_ci`। unreachable **118 → 117**।

**এখনো wire করা হয়নি, মালিকের সিদ্ধান্ত বা আলাদা কাজ লাগবে:**

- ~~`drill_preflight` আর `rollback_rehearsal_preflight`~~: §১৯-এ wire হয়েছে।
- ~~`gateway/model_churn_gate.py`~~ আর ~~`coverage_quality_gate`~~: §২০-এ wire হয়েছে। `coverage_cache_keys`-এর রায় এখন DEL (§২০)।
- `injection_canaries`: আসলে `tests/test_browser_injection_canary.py` থেকে আগেই টেস্ট হয়। রায় WIRE নয়, "টেস্ট-কভারড"।

## ১৯. WIRE: backup-drill ও rollback-rehearsal preflight CI-তে যুক্ত

দুটো harness-ই এমন ফাইলের দিকে তাকাত যা রেপোতে কখনো ছিল না (`docs/deployment/BACKUP_RESTORE_DRILL.md`, `ROLLBACK_PROCEDURE.md`, `.github/workflows/ci-deploy-production.yml`, `docs/audits/`)। তাই আসল preflight সবসময় FAIL করত, আর কেউ এদের ডাকত না।

- **আসল লক্ষ্যে repoint:**

  | পুরোনো (অস্তিত্বহীন) | নতুন |
  |---|---|
  | `docs/deployment/BACKUP_RESTORE_DRILL.md` | `docs/DISASTER_RECOVERY_RUNBOOK.md` (marker: `RPO`, `RTO`, `## Drill log`) |
  | `docs/deployment/ROLLBACK_PROCEDURE.md` | `docs/runbooks/rollback.md` (marker: আসল section heading + `## Rehearsal log`) |
  | `.github/workflows/ci-deploy-production.yml` | `.github/workflows/unified-pipeline.yml` — এবং `rollback_service:` lane থাকতে হবে |
  | `docs/audits/` | `docs/reviews/` (dated review/receipt note-এর ঘর) |

- **runbook-এ evidence-log section যোগ:** DR runbook-এ `## Drill log`, rollback runbook-এ `## Rehearsal log` (এখনো খালি — "No rehearsal recorded yet")। drill template-এর RTO/RPO target ও cadence runbook-এর সাথে মেলানো হয়েছে (RTO < 15 মিনিট, RPO < 2 মিনিট PITR, মাসিক)।
- **নতুন `--check` মোড:** self-test + আসল ট্রি-তে read-only preflight। network লাগে না, env-এর মান কখনো পড়া হয় না (শুধু উপস্থিতি, INFO)। runbook rename, RPO/RTO টেবিল বা log section মুছে ফেলা, কিংবা `rollback_service` lane সরালে PR-এই ধরা পড়বে।
- **wiring:** `run_all_guards.py`-এর fast lane-এ দুটো এন্ট্রি, `run_guards.py`-এর `WATCH_PATHS`-এ runbook/workflow path। নতুন টেস্ট `tests/test_drill_and_rollback_preflights.py` (১১টা)।
- **`scripts/deploy/check_render.py`:** rehearsal preflight এটাকে প্রয়োজনীয় টুল হিসেবে দাবি করে (string reference), তাই guardian-এ reachable হয়েছে। রায় এখনো DUP — মুছতে হলে আগে preflight-এর `RENDER_TOOLS` থেকে সরাতে হবে। CSV-তে `status=reachable_preflight_ref`।
- **CSV:** দুটো preflight `wired_ci`। unreachable **117 → 114**।

**#1833-এর CI ফিক্স (merge-এর আগে ওই PR-এই যোগ হয়েছিল):** `test_runners.py` বদলানোয় Tier 1-এর changed-file Semgrep স্ক্যান তার পুরোনো `shell=True` ধরেছিল (`supremeai-no-shell-true`)। `run_command` এখন argv list (বা `shlex`-split string) নেয়, `shutil.which` দিয়ে executable খোঁজে (Windows `.cmd` shim কাজ করে) আর `shell=False` চালায়। ruff/mypy কলের `| head` / `| tail` pipe ruff-এর exit code আর mypy-র পুরো আউটপুট লুকিয়ে রাখত, সেটাও সারানো হয়েছে। import-এর সময় `find_spec("backend.core.config")` crash করত (`backend` প্যাকেজ নেই), সেটাও ঠিক করা হয়েছে। টেস্ট: `tests/test_runners_run_command_no_shell.py` (৫টা)।

## ২০. WIRE: model-bump token-churn gate আর coverage gate

মালিক বলেছেন দুটোই জরুরি, আর প্রস্তাবিত পথে বাস্তবায়ন করতে।

### ২০.১ `gateway/model_churn_gate.py` (#1662)

gate-টা নিজে ঠিক ছিল (fail-closed, টেস্ট আছে), কিন্তু candidate artifact কোথায় থাকবে আর "model bump" মানে কী, তা কোথাও লেখা ছিল না। তাই কেউ চালাত না। এখনকার নিয়ম:

- **bump মানে:** `gateway/model_registry.json`-এ কোনো বিদ্যমান provider-এর `default`, `fast`, `coding` বা `vision` slot-এর মডেল বদলানো। fallback chain, নতুন provider বা slot মুছে ফেলা gate হয় না, শুধু রিপোর্ট হয়, কারণ সেখানে তুলনা করার মতো আগের মডেল নেই।
- **প্রমাণ কোথায়:** `gateway/model_churn_candidates/*.json`। প্রতিটা `(নতুন মডেল, পুরোনো মডেল)` জোড়ার জন্য একটা ফাইল লাগে; একই বদল একাধিক slot-এ হলে একটাই যথেষ্ট। পুরোনো মডেলের মাপা baseline থাকতে হবে `gateway/model_churn_baseline.json`-এ। নিয়মগুলো ফোল্ডারের `README.md`-তে লেখা আছে।
- **`--diff-check --base-ref <PR base>`:** Tier 1 Fast Safety Gate-এ নতুন step, শুধু PR-এ চলে। artifact না থাকলে, baseline না থাকলে, বা budget ভাঙলে (output token +30%-এর বেশি বা diff churn 2×-এর বেশি) আর quality comparison না থাকলে PR আটকায়।
- **`--check`:** fast guard lane-এ চলে। ledger আর সব committed artifact প্রতিবার আবার যাচাই হয়।
- **খেয়াল রাখুন:** ledger এখন খালি। তাই পরের মডেল-বদলের PR-এ আগে পুরোনো মডেলের মাপ ledger-এ দিতে হবে। এটা gate-এর ইচ্ছাকৃত fail-closed আচরণ; gate কখনো নিজে সংখ্যা বানায় না।
- **টেস্ট:** `tests/test_model_churn_gate.py`-এ ১০টা নতুন (মোট ৩১)।

### ২০.২ `scripts/ci/coverage_quality_gate.py`

- **সমস্যা:** ci.yml বাদ যাওয়ার পর কোনো workflow `--cov` চালাত না। তার ওপর `backend/` → `core/` রিনেমের পর `coverage_policy.yaml`-এর বেশিরভাগ glob (`api/…`, `services/…`, `tools/…`) আর `core/.coveragerc`-এর `source` তালিকা অস্তিত্বহীন path-এ নির্দেশ করত।
- **wiring:** nightly `full-suite-ratchet` job (`ops-maintenance.yml`) এখন একই রানে `--cov=core --cov-config=core/.coveragerc --cov-append` দিয়ে তিনটা suite মাপে, তারপর `coverage json` আর এই gate চালায়। gate step `if: always()`, তাই known-red ratchet ফেল করলেও coverage-এর ফল আলাদাভাবে পাওয়া যায়। coverage.json artifact হিসেবে আপলোড হয়। timeout 45 থেকে 60 মিনিট করা হয়েছে।
- **policy glob:** সব এখন repo-root relative (`core/...`)। `api/auth/**` হয়েছে `core/api/routes/auth*` আর `admin_auth*`, `core/queue/**` হয়েছে `core/task_queue/**`, আর `services/usage*` বাদ গেছে কারণ মডিউলটা আর নেই।
- **সৎ মাপ:** সিআই-এর মতো করে লোকালে চালানো হয়েছে। ১৬,২৪২টা টেস্ট পাস করেছে, ১,১৭৩টা ফাইল মাপা হয়েছে, সময় লেগেছে ~১৭ মিনিট।

  | tier | মাপা | আগের threshold | নতুন threshold |
  |---|---:|---:|---:|
  | overall | 60.72% | 43 | **57** |
  | critical | 80.99% (87 ফাইল) | 60 | **76** |
  | important | 62.79% (439 ফাইল) | 38 | **59** |

  threshold শুধু বাড়ানো হয়েছে, মাপের চেয়ে ~৪ পয়েন্ট নিচে, যাতে regression ধরা পড়ে। প্রথম nightly রান সংখ্যাগুলো নিশ্চিত করলে আরও বাড়ানো যাবে।
- **টেস্ট:** `tests/ci/test_coverage_gate_wiring.py` (৬টা) পিন করে যে প্রতিটা policy glob অন্তত একটা আসল ফাইলে মেলে, `.coveragerc` `core` মাপে আর তার omit path-গুলো আছে, আর nightly job সত্যিই `--cov` দেয় এবং gate চালায়।
- guard register 14 → 13।

### ২০.৩ `scripts/ci/coverage_cache_keys.py`: রায় এখন DEL

এটা ছিল per-group coverage matrix-এর cache key। সেই matrix আর তার planner (`plan_backend_test_groups`) দুটোই মুছে গেছে। CLI-র `--all` আর `--group` দুটোই ওই planner import করে, তাই দুই মোডেই `ModuleNotFoundError` দেয়। nightly coverage এখন একটা job-এ চলে, তাই cache key-এর দরকার নেই। পরের delete ব্যাচে টেস্টসহ মোছার প্রস্তাব।

- **CSV:** `model_churn_gate` আর `coverage_quality_gate` এখন `wired_ci`, `coverage_cache_keys`-এর verdict DEL। unreachable **114 → 112**।

## ২১. WIRE: scheduled-job প্রার্থী + `coverage_cache_keys` মোছা

মালিক বলেছেন §২০-এর শেষের দুটো প্রস্তাবই করতে: scheduled-job প্রার্থীদের `ops-maintenance`-এ আনা, আর `coverage_cache_keys` মুছে ফেলা। প্রতিটা প্রার্থী আগে চালিয়ে আর তার ইনপুট-উৎস যাচাই করে ঠিক করা হয়েছে কোথায় বসবে। সব nightly-তে ঢোকানো হয়নি, কারণ যে job পড়ার মতো কিছু পায় না সেটা শুধু সবুজ দেখায়, কিছু মাপে না।

| মডিউল | কোথায় wire হলো | কেন এভাবে |
|---|---|---|
| `scripts/ops/zero_cost_capacity_probe.py` | `ops-maintenance` → `zero-cost-capacity-probe` (nightly `0 21 * * *` + arm) | প্রতিটা key দিয়ে provider-এর **models** endpoint-এ একটা GET। completion কখনো নয়, তাই token খরচ শূন্য। key-এর মান কখনো ছাপা হয় না, শুধু সংখ্যা আর env-এর নাম। `--strict`: একটাও keyed free surface না থাকলে job লাল, কারণ তখন router-এর হাতে কোনো ফ্রি ক্ষমতা নেই। কোনো একটা surface EXPIRED/CHALLENGED হলে শুধু warning annotation। রিপোর্ট step summary আর artifact-এ যায়। |
| `scripts/scout/run_scout.py` | `ops-maintenance` → `ecosystem-scout` (nightly + arm) | **বাগ ধরা পড়েছে:** `--no-mock` একটা unofficial Heroku API ডাকত, যেটা Heroku free tier বন্ধ হওয়ার (2022) পর থেকে মৃত, আর যেকোনো error-এ চুপচাপ mock data ফেরত দিত। ফলে "আসল" রানও আসলে mock দেখাত। এখন অফিসিয়াল GitHub REST Search API ব্যবহার হয় (গত সপ্তাহে তৈরি, সবচেয়ে বেশি star), শুধু stdlib দিয়ে, workflow token-এ। fetch ব্যর্থ হলে `ScoutFetchError` ওঠে আর CLI exit 3 দেয়। mock-এ নীরবে ফেরা বন্ধ। পুরোনো কোডে `topics`-এ `currentPeriodStars` বসানোর ভুলও ঠিক হয়েছে। job শুধু রিপোর্ট দেয়, issue খোলে না (Roadmap v2 §4.2)। লোকালে আসল রান: 15টা পাওয়া গেছে, 8টা recommendation। |
| `scripts/eval/cost_per_task.py` | `run_all_guards.py` fast lane, `--self-test` (PR-time, শুধু নিজের ফাইল বদলালে) | stdlib, offline, deterministic। nightly-তে পড়ার মতো telemetry নেই: Supabase `task_outcomes` টেবিলে **0 row** (read-only query, 2026-12-07)। তাই PR-time self-test-ই সঠিক জায়গা, যাতে খরচের হিসাব নীরবে ভাঙতে না পারে। |
| `scripts/eval/feedback_to_eval.py` | একই (fast lane `--self-test`) | PII redaction (email, phone, bearer token, API key) pin হয়। `feedback_events`-এ **0 row**, আর তার schema (`feedback_type`/`weight`) এই script-এর record (`rating`/`correction`/`prompt`) থেকে আলাদা। live feed বানানো আলাদা কাজ। |

### ২১.১ `scripts/db/validate_retrieval.py`: wire করা হয়নি (owner-সিদ্ধান্ত)

`--dsn` মোড `knowledge_chunks` টেবিল query করে। read-only Supabase যাচাইয়ে (project `xtvkltzmberxekoamala`) দেখা গেছে টেবিলটা **নেই**। pgvector আছে, আর কাছাকাছি টেবিল `knowledge_base`-এ মাত্র **3 row, 0 embedding**। তাই nightly gate বানালে প্রথম দিন থেকেই লাল হবে, অথচ কোনো আসল regression থাকবে না। পথ তিনটা: (ক) script-কে `knowledge_base`-এ আনা আর embedding ভরা, (খ) `--endpoint` মোডে live retrieval API-র বিরুদ্ধে চালানো, (গ) RAG store তৈরি না হওয়া পর্যন্ত রেখে দেওয়া। CSV-তে `open`-ই থাকল, প্রমাণসহ।

### ২১.২ `scripts/ci/coverage_cache_keys.py` মোছা

§২০.৩-এর রায় অনুযায়ী মুছে ফেলা হয়েছে, সাথে নিজের টেস্ট `core/tests/scripts/test_coverage_cache_keys.py` আর `core/tests/scripts/test_coverage_planner_group_scopes.py`। দ্বিতীয়টার একমাত্র assertion `coverage_cache_keys.resolve_group_scope` ডাকত, আর planner না থাকায় সেটা কখনো collect-ই হতো না। `core/tests/conftest.py`-এর সংশ্লিষ্ট collect-gate, `config/ci/full-suite-baseline.json`-এর known-red এন্ট্রি (core 79 → 78), test_parity আর silent-errors baseline থেকেও এন্ট্রি সরানো হয়েছে। `core/tests/scripts/test_plan_backend_test_groups.py` রাখা হয়েছে: সেটা module-level skip-এ থামে, coverage_cache_keys import-এ পৌঁছায় না, আর planner নিয়ে সিদ্ধান্ত আলাদা।

- **টেস্ট:** নতুন `tests/ci/test_scheduled_candidates_wiring.py` (১৫টা, network ছাড়া, `urlopen` monkeypatch করা)। এটা pin করে: search query, payload mapping, token header, fetch ব্যর্থ হলে mock না দেওয়া, CLI exit 3, job দুটোর main-only/read-only/SHA-pin শর্ত, আর eval self-test roster-এ আছে কিনা। `test_maintenance_dispatch_selection.py`-এর `CRON_COMMON`-এ নতুন দুটো job যোগ হয়েছে।
- **CSV:** চারটা `wired_ci`, `coverage_cache_keys` হলো `removed_wiring4`, `validate_retrieval`-এর প্রমাণ হালনাগাদ হয়েছে। unreachable **112 → 107**। guardian baseline 486 → 481।

## ২২. ব্যাচ ৮: DEL তালিকার ১২টা পুনর্যাচাই + `injection_canaries` wire

CSV-তে `DEL`/`open` থাকা ১২টা মডিউলের প্রতিটা আবার যাচাই করা হয়েছে (git grep, hook, `*.sh`, test, dynamic load)। **মাত্র ৪টা সত্যিই মৃত**; বাকি ৮টার আসল caller আছে, তাই CSV-র পুরনো DEL রায় ভুল ছিল।

| মডিউল | রায় | প্রমাণ |
|---|---|---|
| `browser/browser_session_manager.py` | ✂️ মোছা | `core.browser_session_manager`-এর re-export শিম। `browser/tests/test_parallel_sessions.py` শিমের `get_global_browser` patch করত, অথচ manager core-এর global দেখে, তাই ৪টা টেস্ট সবসময় লাল থাকত। এখন টেস্ট সরাসরি core import ও patch করে, আর fake context-এ `route` async করা হয়েছে → **৪টা pre-existing failure ঠিক** (23/23 পাস)। |
| `browser/gateway/` (`prompt_injection.py` + `__init__.py`) | ✂️ মোছা | `from gateway.prompt_injection import *` শিম। `browser/` sys.path-এ আগে থাকলে `gateway` নাম এই ফোল্ডারে resolve হয় আর শিম নিজেকেই import করে, ফলে `content_screen` ভাঙে। মোছাটা তাই একটা fix। |
| `scripts/ops/devops/apply_patch.py` | ✂️ মোছা | এককালীন patch script; Windows `backend\core\...` পাথ hardcode করা, যা আর নেই। |
| `scripts/quality/auto_dead_code_remover.py` | ✂️ মোছা | default `TARGET_DIRS=backend,apps`, দুটোই নেই। `scripts/security/find_dead_code.py` (CI-তে চলে) এটার দিকে নির্দেশ করত; সেই বার্তা সরানো হয়েছে, আর তার `SCAN_PATHS` মৃত `backend/` থেকে বাস্তব `core/gateway/browser/scripts`-এ আনা হয়েছে। |
| `scripts/ci/check_required_secrets.py` | রাখা (LIVE) | `scripts/ops/pre_deploy_check.sh:63` চালায়। |
| `scripts/git/push_as_agent.py` | রাখা (LIVE) | `scripts/git/pre-push` hook ও `credential_manager` রেফারেন্স। |
| `scripts/governance/lint_plans.py` | রাখা (LIVE) | `scripts/agents/scope_gate.py` `TARGET_SCOPES` import করে। |
| `scripts/ci/validate_frontend_build.py` | রাখা (LIVE) | `gateway/tests/routes/test_config_contract.py` লোড করে টেস্ট করে। |
| `scripts/agents/dispatch_task_all_agents.py` | রাখা (MANUAL) | pre-push-এর `check_slot_registry_drift.py` এই ফাইল লোড করে যাচাই করে। |
| `scripts/backup/auto_firestore_backup.py` | রাখা (MANUAL) | `drill_preflight.py`-এর `EXPECTED_BACKUP_TOOLS`-এ আছে। |
| `scripts/ops/supreme_ops.py` | রাখা (MANUAL) | operator CLI; নিজস্ব টেস্ট + sprawl_guard allowlist। |
| `scripts/ops/sync_modules_list.py` | রাখা (MANUAL) | `MODULES_LIST.md` generator। |

### ২২.১ `browser/runtime/injection_canaries.py`: runtime self-check হিসেবে wire

corpus-টা আগে শুধু CI টেস্টে চলত। এখন `content_screen.self_check()` প্রতিটা canary আসল `screen_page()` দিয়ে চালিয়ে অমিলগুলো ফেরত দেয়, আর `summarize_screen()` (তিনটা WebScraper-এর shared report ধাপ) প্রতি process-এ একবার এটা চালায়। অমিল পেলে একবার জোরালো `ERROR` লগ হয়। এতে ভুল deploy, shadowed import বা regex regression-এ screen চুপচাপ দুর্বল হলে runtime-এ ধরা পড়ে। দুটো নতুন টেস্ট: পরিষ্কার corpus-এ খালি ফল, আর ইচ্ছাকৃত drift-এ ঠিক একবার error।

- **CSV:** ৫টা `removed_batch8` (৪টা মডিউল + package marker), ৮টা `kept_batch8` (রায় LIVE/MANUAL, প্রমাণসহ), `injection_canaries` `wired_runtime`। unreachable **107 → 101**। guardian baseline 481 → 475।

## ২৩. ব্যাচ ৯ (DUP-১): ৩০টা DUP পুনর্যাচাই — ৬টা মোছা, ৭টা আসলে লাইভ

৩০টা `DUP`/`open` মডিউলের প্রতিটার রেফারেন্স ভাগ করে দেখা হয়েছে (workflow/hook/`*.sh`/skill = চালায়; code; test; doc), আর দাবি করা বিকল্পটা সত্যিই আছে ও একই কাজ করে কিনা মেলানো হয়েছে।

### মোছা (৬টা DUP + ৩টা package marker)
| মডিউল | প্রমাণ |
|---|---|
| `gateway/agents/runner/agent_runner.py` (+ নিজের টেস্ট) | `core/runner/agent_runner.py`-এর পুরনো, drift করা কপি (705 বনাম 1120 লাইন)। কেউ import করে না। |
| `gateway/agents/workers/synaptic_dream.py` | `core/workers/synaptic_dream.py`-এর সাথে import-ক্রম ছাড়া হুবহু এক। |
| `gateway/agents/__init__.py`, `gateway/agents/workers/__init__.py` | খালি package marker। |
| `scripts/agents/create_blocker_issue.py` | `scripts/agents/create_issue.py`-এর blocker lane এর প্রতিটা function-এর superset; `continuous_agent_loop`-এর মন্তব্য এখন `create_issue.find_existing_blocker` দেখায়। |
| `scripts/maintenance/create_issue.py` | কোনো রেফারেন্স নেই। |
| `scripts/ops/audit_isolated_components.py` | মৃত `backend/api/routes` পড়ে — আগে থেকেই ভাঙা; sprawl_guard allowlist থেকেও সরানো। |
| `scripts/ops/scan_duplicate_plans.py` | উত্তরসূরি `scripts/supremeai_toolkit/plan_guard.py` (নিজেই তা ঘোষণা করে)। |
| `scripts/health/` (`check_system_health.py` + এককালীন `cleanup_duplicate_health_scripts.sh` + marker) | বিকল্প `scripts/ops/master_health_check.py`; `.sh`-টা শুধু নিজেকেই উল্লেখ করে। |

**`gateway/agents` drift ratchet অবসর:** ব্যাচ ৬-এ ৬টা pair-এর ৩টা গিয়েছিল; বাকি ৩টাও এখন নেই, তাই `scripts/ci/gateway_agents_mirror_drift_guard.py` + তার baseline, `run_all_guards.py`-এর দুই লাইন, `test_parity_guard` allowlist আর `mirror_registry.json`-এর এন্ট্রি (8 → 7) সরানো হয়েছে। #1100/#1085-এর merge-সিদ্ধান্ত এতে পুরো মিটল (core কপিই SSOT)।

### রাখা — CSV-র DUP রায় পুরনো ছিল
`check_slot_registry_drift`, `generate_route_graph`, `generate_route_inventory`, `generate_topology_mermaid` (সবই `scripts/git/pre-push` চালায়), `validate_router_imports` (`pre_deploy_check.sh`), `federation_satellite_sync` (satellite sentinel চুক্তি), `superai_backup_manager` (DR drill)।

### এখনও খোলা, কিন্তু DUP নয়
- `hardcode_config_scanner.py`: বিকল্প `check_config_control_plane` নিজেও unreachable; `core/middleware/cors_policy.py`-র মন্তব্য দাবি করে এটা মৃত ডোমেইন ফিরে এলে ধরে, অথচ কেউ চালায় না → **WIRE প্রার্থী**।
- `incident_fingerprint.py`: registry + PR-dedup `core.failure_fingerprint`-এ নেই।
- `stale_claim_releaser.py`: `test_claim_lease_ssot` anti-stampede চুক্তি pin করে — আলাদা সিদ্ধান্ত।

- **Baseline:** silent-errors (−17), bandit (৩টা finding + ১টা relocation), test_parity (−1), guardian baseline 475 → 465, script index ও README map পুনর্জেনারেট।
- **CSV:** ১০টা `removed_batch9`, ৭টা `kept_batch9` (LIVE/MANUAL), ৩টায় প্রমাণ-নোট। unreachable **101 → 91**।

## ২৪. ব্যাচ ১০: REF ১০টা + hardcoded-host ratchet + guardian path-join fix

**ফল:** unreachable **91 → 77** (১৪টা কমল, নতুন unreachable ০)। guardian baseline 465 → 451।

### Guardian fix: path-join edge
`bridge_landing_watchdog.py` `REPO_ROOT / "scripts" / "tower" / "work_queue_query_reference.py"` দিয়ে `spec_from_file_location` করে, কিন্তু guardian `/`-joined literal চিনত না। এখন `extract_edges` `ast.BinOp(Div)`-এর literal অংশ জোড়া দেয়; শেষ অংশ `.py` হলে আর ≥২টা অংশ থাকলে string edge যোগ করে। Self-test case 4a যোগ হয়েছে (full join + partial join, mutation দিয়ে যাচাই)। ফলে `scripts.tower.work_queue_query_reference`, `scripts.billing`, `scripts.billing.quota_enforcer` reachable হলো।

### REF ১০টা: কোনোটাই মৃত নয়
| মডিউল | সিদ্ধান্ত | কারণ |
|---|---|---|
| `scripts/tower/{claim_quota,nightly_train,tool_consolidation,work_claim,work_next}_reference.py`, `pr_evidence_envelope.py` | **`tests/specs/tower/`-এ সরানো** | শুধু `tests/test_s0{1..6}_*`/`test_s12_nightly_train` oracle হিসেবে লোড করে। production import নেই। টেস্ট পাথ, `MCP_BRIDGE_SYSTEM.md`, tool-name drift allowlist আপডেট হয়েছে; নিচে একটা README আছে। |
| `scripts/tower/work_queue_query_reference.py` | রাখা (লাইভ) | `bridge_landing_watchdog` রানটাইমে লোড করে। guardian fix-এ এখন reachable। |
| `gateway/gateway_shield_reference.py` | রাখা | `tests/test_gateway_shield.py` oracle। generated key/provider inventory এর পাথ তালিকাভুক্ত করে (হাতে prune নিষেধ)। |
| `scripts/agents/ecosystem_scout_reference.py` | রাখা | `test_s10_ecosystem_scout`, `skills/repository-auditor/SKILL.md`, test_parity allowlist। |
| `skills/examples/echo-greeter/scripts/greet.py` | রাখা | skill-format উদাহরণ; entrypoint থাকার কথা নয়। |

### `hardcode_config_scanner.py` মোছা + `check_hardcoded_deployment_config.py` wire
- Scanner বর্তমান tree-তে ১৪টা violation-এ ফেল করত (১০টা `os.getenv('SUPABASE_URL')`, ৪টা মন্তব্যে মৃত ডোমেইন), তাই wire করা যেত না। এর ডোমেইন-রুল `check_hardcoded_deployment_config`-এর subset, যা প্রতিটা `*.vercel.app`/`*.web.app`/`*.onrender.com` literal ধরে।
- `check_hardcoded_deployment_config.py` `WATCH_PATHS`-এ ছিল কিন্তু roster কখনো চালায়নি (৮২টা পুরনো host থাকায় hard gate লাল হতো)। এখন `--check`/`--ratchet` আছে: per-file shrink-only ratchet, baseline `scripts/ci/hardcoded_deployment_config_baseline.json` (৮২ host / ৩৯ ফাইল), `--freeze` দিয়ে ইচ্ছাকৃত পুনর্লিখন। নতুন host দিয়ে mutation টেস্ট: exit 1। `run_all_guards.py` fast lane-এ যুক্ত।
- `cors_policy.py` আর `telegram_config.yaml`-এর মন্তব্য এখন আসল গার্ডকে নির্দেশ করে। `internal_topology_baseline.txt` আর silent-errors baseline থেকে scanner-এর লাইন সরানো।
- **Backlog:** scattered `os.getenv('SUPABASE_URL')` (১০টা) রুলের এখন কোনো গার্ড নেই। দরকার হলে `check_config_control_plane`-এ ratchet হিসেবে আনুন।
  - **হয়ে গেছে (#1863):** core-এ `core/utils/environment.supabase_url()` আর gateway-এ `gateway/service/supabase_settings.supabase_url()` একমাত্র reader; ৯টা call site সেখানে সরানো হয়েছে। `check_config_control_plane.py`-এর `ENDPOINT_ENV_CAPS` shrink-only ratchet (`SUPABASE_URL` cap ০, `DATABASE_URL` ৪, `BACKEND_URL` ৫, `ADMIN_URL` ১, `FRONTEND_URL`/`APP_BASE_URL` ০) এখন নতুন scattered read আটকায়। টেস্ট: `tests/test_config_endpoint_env_ratchet.py`।

### পার্শ্বফল
`check_hardcoded_deployment_config` roster-এ আসায় এর `EXCEPTION_SPECS` path-reference দিয়ে `health_incident_plane_guard`, `validate_frontend_build`, `update_cors_hosts` reachable হলো। রায় অপরিবর্তিত।

- **Baseline:** silent-errors (−15: সরানো ফাইল tests/-এ, যা স্ক্যান হয় না), bandit (−2 finding, একই কারণ), guardian baseline 465 → 451, script index ও README map পুনর্জেনারেট।
- **CSV:** ৬টা `moved_batch10`, ৪টা `kept_batch10`, ১টা `removed_batch10`, ১টা `wired_batch10`, ৪টা reachable নোট।

## ২৫. ব্যাচ ১১: ম্যানুয়াল টুল registry — ৩৫টা টুল নথিভুক্ত

**ফল:** unreachable **77 → 40** (৩৫টা ম্যানুয়াল টুল + ২টা package marker, নতুন ০)। guardian baseline 451 → 414।

### কী করা হলো
- **`docs/runbooks/manual_tools.yml`:** অপারেটর/agent দরকারের সময় যে টুল হাতে চালায় তার SSOT। প্রতিটা entry-তে `path`, `category`, `purpose`, `when`, `command`, `help_safe` আর ঐচ্ছিক `requires` আছে। ১২টা category: browser-session, dev-setup, agent, audit, backup, bridge, release, db, codemod, knowledge, ops, security।
- **Guardian:** registry-টা `_PROTOCOL_DISPATCHERS`-এ যুক্ত (SKILL.md/hooks/constitution-এর মতো)। শুধু `path:` লাইন edge তৈরি করে; purpose/when-এর লেখায় অন্য স্ক্রিপ্টের নাম থাকলেও সেটা বেঁচে ওঠে না।
- **`tests/test_manual_tools_registry.py`:** registry যেন মৃত কোড লুকানোর জায়গা না হয়। পাথ থাকতে হবে, duplicate চলবে না, সব ঘর পূরণ থাকবে, `command` সেই পাথই চালাবে, category বৈধ হবে, `help_safe: true` হলে সোর্সে `--help` handling থাকবে, guardian শুধু `path:` key পড়বে, আর নিবন্ধিত টুল generated map-এ reachable থাকবে। ভুল পাথ দিয়ে mutation: fail।
- **বাগ ঠিক:** `scripts/security/generate_secrets.py --help` আগে `--help` নামের ফাইলে secret লিখত (argv[1]-কে .env পাথ ধরত)। এখন `-h/--help` usage দেখায় (exit 0), অজানা `-` অপশনে exit 2।

### যাচাইয়ে ধরা পড়ল
সবগুলোর `--help` চালিয়ে দেখা হয়েছে (credential ছাড়া, তাই নেটওয়ার্কে কিছু লেখা হয়নি)। ১৪টা টুল `--help` চেনে না, আসল কাজ শুরু করে দেয় (যেমন `system_deep_scan` `.audit_out/` লেখে, `launch_manual_login` Edge খুলতে চায়)। এগুলো registry-তে `help_safe: false` চিহ্নিত, যাতে কেউ না জেনে না চালায়।

### Registry-তে নেওয়া হয়নি: ভাঙা কিন্তু ব্যাচ ৮-এ রাখা (owner সিদ্ধান্ত দরকার)
| টুল | সমস্যা | কেন এখনও আছে |
|---|---|---|
| `scripts/agents/dispatch_task_all_agents.py` | `docs/master_docs/AGENT_SLOT_REGISTRY…` নেই, তাই চালালে ক্র্যাশ; anti-stampede নীতির বিরোধীও | pre-push-এর `check_slot_registry_drift.py` এটা লোড করে |
| `scripts/backup/auto_firestore_backup.py` | Firestore retired | `drill_preflight.py` `EXPECTED_BACKUP_TOOLS`-এ নাম আছে |
| `scripts/ops/sync_modules_list.py` | আউটপুট ডিরেক্টরি নেই, তাই চালালে ক্র্যাশ | `test_module_operational_contracts` নাম ধরে |

এগুলো ঠিক করা বা নির্ভরতাসহ মোছা পরের ব্যাচের কাজ।

- **CSV:** ৩৫টা `registered_batch11`, ২টা `reachable_batch11`।
- **বাকি ৪০ unreachable:** DUP ১৩, PKG ১১, LIVE/MANUAL/REF রাখা ১৫ (ব্যাচ ৮–১০-এর প্রমাণসহ), WIRE ১ (`validate_retrieval`, owner সিদ্ধান্ত)।

## ২৬. ব্যাচ ১২: বাকি ১৩টা DUP + ১১টা PKG

**ফল:** unreachable **40 → 22** (নতুন ০)। guardian baseline 396, guard_inventory register 12 → 9 orphan।

**মূল শিক্ষা:** ১৩টা "DUP"-এর একটাও আসল ডুপ্লিকেট নয়। প্রস্তাবিত বিকল্পের সাথে কিছুটা মিল আছে, কিন্তু প্রতিটার কাজ আলাদা আর প্রতিটার টেস্ট আছে।

| সিদ্ধান্ত | মডিউল | কারণ |
|---|---|---|
| **মোছা (১০)** | `scripts/{bots,core_engine,diagnostics,i18n,kaggle,patches,runner}/__init__.py` | খালি ডিরেক্টরির খালি marker; child module আগের ব্যাচগুলোতে মুছে গেছে |
| | `scripts/{k6,testenv,worktrees}/__init__.py` | ডিরেক্টরিতে শুধু js/sh আছে; Python package হওয়ার দরকার নেই |
| **Registry-তে (৫)** | `credential_bootstrap` | `credential_manager`-এর ত্রুটি-বার্তা নিজেই এটা চালাতে বলে |
| | `agents/self_healing_reporter` | WO #488 operator CLI (`--dry-run`/`--execute`) |
| | `regression_scanner` | `MASTER_KICKOFF_PROMPT` ধাপ ৫ চালাতে বলে (মৃত `--path backend` এখন `core`) |
| | `automation_watchdog` | read-only স্বাধীন watchdog (#4168); schedule-এ জোড়ার প্রার্থী |
| | `service_latency_probe` | read-only latency probe |
| **`tests/specs/ci/`-এ সরানো (৩)** | `self_healing_reporter` (ci), `stale_claim_releaser`, `staggered_rolling_train` | শুধু টেস্টের oracle ("reference implementation")। লাইভ সমতুল্য: `claim_lease`, `hourly_satellite_batcher`। repo-root পাথ `parents[3]`-এ ঠিক করা, README যোগ। guard_inventory register থেকে ৩টা stale entry `--baseline` দিয়ে সরানো (ব্যাচ ১০-এর #1856 ভুল এড়াতে) |
| **রাখা (২)** | `gateway/contracts/__init__.py` | `gateway/Dockerfile` `COPY gateway/contracts/` করে |
| | `role_registry` | S10 `ecosystem_scout_reference`-এর REF জোড়া |
| **Owner সিদ্ধান্ত (৪)** | `scope_gate` | claim-time isolation gate (#109) কখনো জোড়া হয়নি; জুড়লে runtime আচরণ বদলাবে |
| | `incident_fingerprint` | dedup SSOT engine, টেস্ট আছে কিন্তু caller নেই |
| | `auto_bridge_pr_opener` | লঞ্চার (`bridge-intake-instant` job) সরানো হয়েছে; MERGE_PAT লাগে এমন mutator |
| | `render_build_budget_guard` | schedule-এর জন্য বানানো, ডিফল্টে Render `autoDeploy` টগল করে |

**বাকি ২২:**
- owner সিদ্ধান্ত ৪ (উপরে)
- ভাঙা-রাখা ৩: `dispatch_task_all_agents`, `auto_firestore_backup`, `sync_modules_list`
- WIRE ১: `validate_retrieval`
- প্রমাণসহ লাইভ/REF ১৪: route generator ×৩, `check_slot_registry_drift`, `validate_router_imports`, `federation_satellite_sync`, `check_required_secrets`, `push_as_agent`, `lint_plans`, `gateway_shield_reference`, `ecosystem_scout_reference`, `role_registry`, echo-greeter, `gateway/contracts`

ব্যাচ ১২-এর পর অডিটের "যাচাই করা হয়নি" তালিকা খালি।

## ২৭. ব্যাচ ১৩: owner সিদ্ধান্ত বাস্তবায়ন, অডিট অধ্যায় বন্ধ

**ফল:** unreachable **22 → 18** (নতুন ০)। guardian baseline 392।

### Owner অনুমোদন অনুযায়ী মোছা (৪)
| মডিউল | নির্ভরতা যা ঠিক করা হলো |
|---|---|
| `scripts/agents/dispatch_task_all_agents.py` | `check_slot_registry_drift.check_dispatch_script` এখন "must stay deleted" ratchet (`agent_bot_registry`-এর মতো) |
| `scripts/ops/sync_modules_list.py` | sprawl_guard allowlist; সাথে `gateway/tests/test_module_operational_contracts.py` মোছা — `MODULES_LIST.md` ছাড়া এটা চিরকাল skip হতো (backlog-এর "always-skipping test"); full-suite `known_red` 170 → 164 |
| `scripts/backup/auto_firestore_backup.py` | `drill_preflight.EXPECTED_BACKUP_TOOLS` এখন আসল Postgres backup `pg_nightly_backup.py` |
| `scripts/ci/auto_bridge_pr_opener.py` (+ নিজের টেস্ট) | test_parity allowlist, catalog doc, `continuous_agent_loop` বার্তা; S08 চুক্তি `bridge_opener_hardening_reference` (roster self-test) রাখে |

### `automation_watchdog` schedule করা হয়নি
যাচাইয়ে দেখা গেল এর ৩টা signal-এর ২টা পুরনো উৎস পড়ে:
- evaluator signal পড়ে `ai-pr-evaluation.yml`, যা মুছে গেছে (evaluator এখন `unified-pipeline.yml`-এর একটা step)
- heartbeat signal পড়ে `tools/agent_heartbeat/state.json`, যা শুধু লোকালে থাকে

ফলে CI-তে এটা প্রতি রাতে DEGRADED দেখাত, অর্থাৎ শুধু noise। Registry-তে নোট আছে; signal source ঠিক না হওয়া পর্যন্ত এটা ম্যানুয়াল টুল।

### Owner সিদ্ধান্তে রাখা (৪)
`scope_gate`, `incident_fingerprint`, `render_build_budget_guard`, `validate_retrieval`

### নতুন পাওয়া পূর্ব-বিদ্যমান সমস্যা (এই PR-এ ঠিক করা হয়নি)
`docs/master_docs/AGENT_SLOT_REGISTRY.yaml` রেপোতে নেই। তবু `scripts/git/pre-push` Gate 0 (`check_slot_registry_drift`) এর অভাবে fail-closed (exit 1)। ফলে এই hook ইনস্টল করা যে কারো push আটকে যায় (`SKIP_CI_PARITY=1` ছাড়া)। `rules.yml` আর `branch_creation_guard`-ও এই পাথ উল্লেখ করে। YAML ফিরিয়ে আনা হবে নাকি গেট বদলানো হবে, সেটা owner সিদ্ধান্ত।

### অধ্যায়ের সারাংশ
449 → **18**। বাকি ১৮টার প্রতিটা প্রমাণসহ লাইভ/REF, অথবা owner-এর সিদ্ধান্তে রাখা। অডিট অধ্যায় বন্ধ।

### ফলো-আপ (#1863): `automation_watchdog` এখন schedule করা
- **Signal উৎস ঠিক করা:**
  - heartbeat: critical scheduled workflow-এর (`db-backup.yml`, `ops-maintenance.yml`) শেষ *সফল* schedule রান, ৩৬ ঘণ্টা threshold। নাইটলি cron দেরিতে চলে, তাই এই মার্জিন।
  - evaluator: `unified-pipeline.yml`-এর শেষ সফল PR রান। PR কার্যকলাপ না থাকলে idle, finding নয়।
  - লোকাল `state.json` আর মুছে ফেলা `ai-pr-evaluation.yml` আর পড়া হয় না।
- **Schedule:** `ops-maintenance.yml`-এ নতুন `automation-watchdog` arm (nightly + dispatch), `--report-only`। Finding → `::warning::` + step summary, exit 0, কোনো issue তৈরি হয় না।
- **প্রথম লাইভ রানের রায়:** একটাই আসল finding। `ops-maintenance.yml`-এর শেষ সফল schedule রান 2026-11-27-এ; 12-05 থেকে প্রতি রাতে প্রায় ১০টা arm লাল।
- **টেস্ট:** `tests/test_automation_watchdog.py` (চুক্তি টেস্ট)। এন্ট্রিটা `manual_tools.yml` থেকে সরানো (৪০ → ৩৯)।

### ফলো-আপ: slot মডেল অবসর (`AGENT_SLOT_REGISTRY`)
Owner সিদ্ধান্ত: slot মডেল লাগবে না। কাজ ভাগ হয় issue claim আর PR গেট দিয়ে। `docs/master_docs/AGENT_SLOT_REGISTRY.yaml` রেপোর ইতিহাসে কখনো ছিল না।
- **মুছে ফেলা:** `scripts/agents/check_slot_registry_drift.py` (unreachable ১৮ → ১৭) আর `.github/scripts/dev_mode_trigger.sh` (কেউ ডাকত না; registry-তে লিখত)।
- **`scripts/git/pre-push`:** Gate 0 সরানো। ফাইল না থাকায় এটা সবসময় exit 1 দিত, তাই hook ইনস্টল করলেই push আটকে যেত।
- **Branch guard:** slot-registry ছাড়ের ধাপ, `rules.yml`-এর `slot_registry_path` আর `slot_registry_branches()` সরানো। টেস্ট এখন নিশ্চিত করে ছাড়টা আর ফিরে আসেনি।
- **রাখা (লাইভ runtime identity, registry-নির্ভর নয়):** MCP heartbeat-এর slot id (`agent-4` ইত্যাদি), `credential_manager`-এর bot-credential routing, branch guard-এর lane-slot নাম যাচাই, `acquire_lane_slot.sh`। শুধু অস্তিত্বহীন ফাইলের উল্লেখ মন্তব্য থেকে সরানো।
- **হারানো ratchet:** `check_slot_registry_drift` "dispatch_task_all_agents / agent_bot_registry মুছেই থাকবে" যাচাই করত। দুটো ফাইলই নেই, আর architecture-gap guard নতুন unreachable module আটকায়।

