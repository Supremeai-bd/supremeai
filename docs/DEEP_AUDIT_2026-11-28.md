# Deep System Audit — 2026-11-28

> **প্রশ্ন:** *আমাদের আগে থেকেই কী কী আছে — এবং সেগুলো fix, wire বা slight improve করলে
> আজই কী কী "can have" হয়ে যায়?*
> **Method:** measured, not read — প্রতিটি দাবির সাথে ফাইল/টেস্ট রেফারেন্স; reachability
> `docs/generated/architecture_gap_map.json` (2,187 modules, 77.5% reachable) থেকে।
> Branch: `arena/a538bdfb-supremeai` @ `dae5c1b` (PR #972-এর সাথে ল্যান্ড করবে)।

## 1. যা ঠিক করা হলো (এই অডিটেই, PR #972-এ)

| ID | খুঁটি | Fix / Wire | Evidence |
|----|-------|-----------|----------|
| D1 | Chat path-এ web grounding আর URL-open fetch **পরপর** চলত — ধীর scrape সংবাদ-search-কে আটকে দিত | **Improve:** `_fetch_untrusted_web_contexts` — `asyncio.gather`-এ concurrent, per-task fail-open | `gateway/service/app.py`, `gateway/tests/test_untrusted_context_concurrency.py` (4 tests) |
| D2 | `/api/v1/capabilities/execute` ছিল **শুধু chat-passthrough**; অথচ core-এ আসল capability orchestrator আছে আর gateway-র কাছেই `_forward_agent_request` relay আছে | **Wire:** agent-tool flag + `CORE_API_URL` থাকলে core orchestrator-এ relay (real execution); core-র 401/403/404 মিররর হয় — **policy-reject কখনো fallback নয়**; unreachable হলে আগের honest passthrough | `gateway/service/app.py` (`execute_capability_alias`), `gateway/tests/test_capability_relay.py` (4 tests) |
| D3 | `CAPABILITY_REALITY_MATRIX.md` §2/§3.4-এ নতুন wired capabilities-কে "not possible" বলা হচ্ছিল | **Fix (docs):** §1-এ web-grounding + URL-open rows, §2 dual-mode, §3.4 updated, guards টেবিলে ৩টা নতুন pin | `docs/CAPABILITY_REALITY_MATRIX.md` |
| D4 | `test_epistemic_telemetry_snapshot_and_recording` **origin/main-এও fail** — দুই-identity import bug: app `service.epistemic_router` resolve করে, test `gateway.service.epistemic_router` → আলাদা telemetry_collector instance, `record_sanitizer` ভুল instance-এ পড়ত | **Fix:** test import-এ app-এর dual-import parity (try `service.*` first) | `gateway/tests/test_epistemic_router.py` (6/6 green) |

## 2. Audit-এ যা ঠিকই wired/healthy পাওয়া গেছে (re-check করা)

- **Gateway services**: `user_memory_engine` (memory_store.py:617 থেকে called), `source_discovery_chat`,
  `epistemic_router` (mounted), `route_arbiter`, `adaptive_routing`, `response_guard`, `trivial_input`,
  `request_trace`, `stream_sanitizer`, `web_engine_health` + `free_model_discovery` (startup tasks,
  app.py:551-554) — সব active import path-এ।
- **Memory pipeline**: 3-tier store + durable extraction + consented personal-memory ingestion — wired।
- **Env registry**: 427 canonical keys; `generate_env_example --check` + `validate_config_registry` PASS।
- **Capability contracts**: core `ExecutionResult`/`VerificationResult` schema-সহ real dispatch আছে।
- **37 নতুন test** (relay 4 + concurrency 4 + আগের 29) এই branch-এ; related suites 57+ green।

## 3. ইচ্ছাকৃত ব্যতিক্রম (পরিবর্তন করা হয়নি — convention-consistent)

- `CORE_API_URL`, `RENDER_API_URL` canonical registry-তে নেই — infra-level deploy env; registry
  শুধু product-facing keys cover করে (RENDER_SCRAPER_URL-এর মতো legacy ব্যতিক্রমও আছে)।
- `app.py`-র 73টা pre-existing ruff নোটিশ (BLE001 blind-except ইত্যাদি) — deliberate fail-open
  pattern; এই branch-এর edits **0 নতুন** error যোগ করেছে (main-এর সাথে diff করে যাচাই)।
- 493 unreachable module (gap map) — এর বেশিরভাগ standalone entrypoint (browser satellite,
  ghost tower, worker) যা process হিসেবে চলে; import-graph unreachable মানেই dead নয় (Rule 13)।

## 4. যা এখনো "can have" নয় — Owner Action Queue-তে

- **OA-005**: চ্যাটে browser-satellite **screenshot preview** (image hosting + studio rendering লাগবে;
  text-level URL-open v1 এখন live)।
- **OA-006**: Phase C **weekly digest** infra (web grounding-এর cache/research ডেটা থেকে)।
- আগের queue: OA-001 (eval endpoint secret), OA-002 (rules UI), OA-003 (Supabase secrets), OA-004
  (search provider key)।

## 5. Honesty note

এই অডিট chat-relay সীমা অপসারণ করেনি: model এখনো tool-call করতে পারে না (deterministic pre-fetch
হলো gateway-র নিজের কাজ)। Matrix-এর "not possible today" তালিকা তাই মূলত অক্ষত — শুধু যেটা
সত্যিই হয়েছে সেটা আপডেট হয়েছে।
