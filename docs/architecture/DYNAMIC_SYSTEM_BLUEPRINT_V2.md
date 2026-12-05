# SupremeAI — Dynamic System Blueprint v2

> **Status:** v2 (2026-12-04). Supersedes the v1 "True Dynamic System Audit" draft.
> **Phase 0: implemented.** Code is in this branch, and the migration is applied to `xtvkltzmberxekoamala` (see §9).
> **Principle:** the *engine* stays in code. *Data that tunes the engine* moves to a separate Control-Plane DB, behind one `ConfigService` façade. Everything is schema-validated, audited, fails safe, and is portable to the 2nd DB account with zero code changes.

---

## 0. সারসংক্ষেপ (বাংলা)

v1-এ ৮৫টা নতুন টেবিলের প্রস্তাব ছিল। v2 সেটাকে নামিয়ে এনেছে:

- **১টা generic KV টেবিল** (`system_config`): timeout/TTL/limit/cron/timezone-এর মতো সব scalar knob এখানে থাকবে।
- **~৫টা relational টেবিল**: যেখানে row-identity বা join সত্যিই লাগে।
- **`config_audit`**: append-only change log।
- **`api_key_vault`**: encrypted, write-only।

প্রতিটা key-এর schema থাকে কোডে (`core/services/config_registry.py`)। DB-তে থাকে শুধু মান। CI/governance config git-এই থাকছে (auto-PR pattern)।

Phase 0-এ foundation-এর ৪টা bug ঠিক হয়েছে:

- `PUT /config` আসলে কিছুই লিখত না।
- flag cache সবার জন্য প্রথম user-এর ফলাফল দিত।
- `hash()` এক worker থেকে আরেক worker-এ আলাদা bucket দিত।
- schema drift-এর কারণে `tools_registry`-এর প্রতিটা insert fail করত।

---

## 1. Engine vs Data boundary (user point 1)

| Stays in **code** (engine/runtime) | Moves to **Control-Plane DB** (data) |
|---|---|
| Algorithms, pipelines, routers, executors, validators | Numeric knobs: timeouts, TTLs, retry budgets, limits, temperatures, `max_tokens` |
| Pydantic/Zod **schemas** for every dynamic value (`config_registry.py`) | Rules and policies: tool policy, routing policy, crawl allow/blocklists |
| **Safety bounds** (min/max) and tighten-only security floors | Prompts and templates (`prompt_templates` already exists) |
| Fallback defaults (L4) | Routes/presets: LLM presets, model catalog, plans/tiers |
| Migrations (in git, idempotent) | Workflows, schedules (cron expressions), timezone |
| CI / governance / branch protection (**git**, see §6) | Feature flags and rollout percentages |

**Rule:** if changing a value can only make the system *less safe*, then the DB can tighten it but never loosen it below the code floor. Auth floors, CORS, secret classes, and RLS are examples.

---

## 2. Control-Plane DB isolation (user point 2)

**Target:** all dynamic tables live in a dedicated Supabase project (the 2nd account). Agents get **zero** read/write access in production. Only the admin control plane writes. Runtime services read through cached, read-only projections.

**Current agreement (2026-12-04):**

- All build and test work happens on `xtvkltzmberxekoamala`.
- After everything is confirmed, the same migrations run on the 2nd account and the env vars flip.

**Zero-code migration contract:**

1. **One client seam: `core/database/control_plane_client.py` (`control_plane_handle`, landed on 2026-12-05).** Every Python control-plane read and write goes through it. That covers `SupabaseDB.set_config`/`set_feature_flag`/`get_config`/`is_feature_enabled`/`get_configs_by_category`, the flags admin, the `tools_registry` route and seed, `skill_recommender`, and `feature_flag_service`. The TS side follows the same rule (`control-plane-db.ts` `loadConfig`). Resolution order:
   1. `CONTROL_PLANE_SUPABASE_URL` + `CONTROL_PLANE_SUPABASE_KEY` → a dedicated project (the 2nd account).
   2. Only `CONTROL_PLANE_SUPABASE_KEY` set → a dedicated key on the primary URL.
   3. Neither set → primary Supabase `service_client` (today's behaviour).
   4. **Fail-closed:** URL set but key missing → `ConfigBackendUnavailable` (503). The primary service-role key is never sent to a different project.

   > The env name is `CONTROL_PLANE_SUPABASE_KEY` (the canonical name in `config_classification.py`). The earlier `…_SERVICE_KEY` wording in this doc was wrong. Redis: when `CONTROL_PLANE_REDIS_URL` is set it is used with `CONTROL_PLANE_REDIS_TOKEN`, as a pair; it is never mixed with the Upstash token.
2. **Self-contained migrations.** `core/database/migrations/20261204_control_plane_config_phase0.sql` does not depend on any app-schema table. That is why it uses its own `config_audit` and not `audit_logs`. It is `CREATE … IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS` throughout, and it was proven idempotent by a second run on prod.
3. **Write path = RPC.** `public.config_set` and `public.config_flag_set` are granted to `service_role` only. EXECUTE is revoked from `PUBLIC`, `anon` and `authenticated`.
4. **Agent isolation, enforced by credentials and not by convention.** Agents never receive the control-plane service key. Runtime gets a read-only role, or reads through `ConfigService` → Redis.

---

## 3. Storage model: 1 KV + ~5 relational (user point 3)

### 3.1 Generic KV: `system_config` (canonical, singular)

- **Columns (live, after Phase 0):** `key` PK, `value` jsonb, `category`, `description`, `id` uuid, `is_active`, `version`, `created_at`, `updated_at`, `updated_by`.
- **Holds:** every scalar or small-object knob, including timeouts, TTLs, timezone/cron strings, limits, LLM params and UI micro-controls.
- **Schema:** one `ConfigDefinition` per key in `config_registry.py`. It defines type, min/max, allowed values, public/private, and `restart_required`. Unknown keys are **rejected** (fail closed).
- **Read path:** `ConfigService.get_config`, which falls through four levels in order:
  - L1: Redis `sys_config:*`, 300 s.
  - L2: DB.
  - L3: last-known-good.
  - L4: registry default.
- **Write path:** `ConfigService.set_config` runs four steps in order:
  1. Validate.
  2. `config_set` RPC: row lock → `expected_version` check → upsert, `version+1` → `config_audit` row.
  3. `invalidate()`: delete the Redis key and refresh L3.
  4. On a version mismatch, return HTTP 409.
- **✅ Fork resolved (2026-12-05, `20261205_control_plane_kv_unify.sql`, applied live).** `system_config` (singular) is canonical. `system_configs` (plural, from #1695) is now an **auto-updatable view** (`security_invoker`, `config_key = key`, `config_value = value`):
  - The TS `select` and upsert (`?on_conflict=config_key`) work unchanged, and every write lands in one table.
  - **Version bump + `config_audit` + `pg_notify('config_changed', 'system_config:<key>')` now live in triggers.** The same rule applies on every path: RPC, view, ORM or direct SQL. `config_set` no longer writes its own audit row, so there is no double audit.
  - TS `recordControlPlaneAudit` still writes action-level events to `audit_logs`. Config **value** history is in `config_audit` (single source).
  - Reversible: `DROP VIEW system_configs` and re-run the old `CREATE TABLE`. The table had 0 rows; the migration would have copied any rows first.
  - `config_registry` (#1699, typed `config_type` rows: label_policy/docs_source/…) is not a generic KV. It is a typed policy table, so it stays separate.

### 3.2 Relational tables (only where identity/joins are real)

| # | Table | Why relational | Status |
|---|---|---|---|
| 1 | `feature_flags` | per-flag allow-lists, rollout %, audit per flag | ✅ exists. Phase 0 added `created_at`, `updated_at`, `updated_by` and the RPC. |
| 2 | `tools_registry` (+ `tool_access_policy`) | ~197 tool registrations; per-tool risk, schema, handler; policy joins to roles/clients | ✅ registry schema unified (PK `tool_id`). Policy table in Phase 2. |
| 3 | `mcp_clients` | per-client profile/scopes | ✅ exists (`MCP_CLIENT_REGISTRY_BACKEND=supabase`). Phase 2: profile-enum drift fix. |
| 4 | `plans` | one source of truth for tiers, price, rpm/tpm and quotas | Phase 1. Highest priority, because 5 sources conflict today (§8). |
| 5 | `ai_models` | model catalog, cost, capabilities, provider | Phase 1. Replaces 117 hardcoded model IDs in 40 files. |

**Support tables (not "config"):**

| Table | Purpose | Status |
|---|---|---|
| `config_audit` | append-only, all control-plane writes | ✅ Phase 0 |
| `api_key_vault` | encrypted keys (§4) | Phase 1 |
| `prompt_templates`, `provider_configs`, `tenant_limits`, `crawl_policies` | already live; fold behind `ConfigService` readers | — |

v1 proposed separate tables per domain: `ui_behavior_configs`, `cache_tuning`, `cron_configs` and similar. **v2 rejects these.** They are all KV keys with registry schemas, for example `ui.page_size` (5–200) or `cron.daily_learner` (cron-validated string).

---

## 4. `api_key_vault` (user point 4)

- **Reuse what exists.** Do not start a new crypto stack.
  - `core/security/secure_credential_store.py` already has `RotatingFernet`, the `EncryptionProvider` abstraction and fail-closed `CredentialEncryptionUnavailableError`.
  - `SUPREMEAI_CREDENTIAL_ENC_KEY` is the KEK.
  - `user_contributed_api_keys` (live) already stores `encrypted_key`, `key_fingerprint` (unique) and `key_hint`.
- **Correction:** Fernet is AES-**128**-CBC + HMAC-SHA256, not AES-256. If AES-256 is a hard requirement, add an `AESGCMProvider` (AES-256-GCM, 96-bit nonce, `key_id` for rotation) behind the same `EncryptionProvider` interface. Alternatively, use `supabase_vault`, which is already installed on the project.
- **Proposed columns:** `id`, `provider`, `scope` (platform|tenant|user), `owner_id`, `ciphertext`, `key_id` (which KEK), `fingerprint` (sha256, unique), `hint` (last 4), `status` (active|revoked|rotating), `last_verified_at`, `created_by`, `created_at`, `rotated_at`.
- **Guards:**
  - The KEK is **never** stored in a DB.
  - The API is write-only. Admins see the hint, never the plaintext.
  - Decrypt happens only in the server process that makes the provider call.
  - Every read and rotation writes a `config_audit` row with `table_name='api_key_vault'`. No values are logged.

---

## 5. Sections 11–32: storage class per area (user point 5)

Each section gets one storage class: **KV** (registry key), **REL** (one of the §3.2 tables), **GIT** (stays in repo), **SECRET** (vault/env), or **CODE** (engine, not dynamic).

| § | Area | Class | Concrete keys / tables | Guard |
|---|---|---|---|---|
| 11 | LLM presets & context engine | KV + REL(`ai_models`) | `llm.preset.<name>` {model, temperature, max_tokens}. Today's legacy keys `guardian_ai_temperature`, `daily_learner_max_tokens`, `swarm_max_tokens` and `self_improve_max_tokens` are registered in Phase 0. | temperature 0–2; max_tokens ≤ model limit |
| 12 | Voice / video / multimodal | KV | `llm_max_tokens_video` (registered), `media.max_upload_mb`, `voice.default_voice` | bounds |
| 13 | Billing / credits / FinOps | REL(`plans`) + KV | `model_cost_per_1k` (registered), `finops.daily_budget_usd` | price ≥ 0; plan change audited |
| 14 | Cache / storage / DB tuning | KV | `cache.ttl.<domain>`; 87 TTL literals → keys incrementally | TTL 1 s–7 d |
| 15 | Webhooks / bots | KV + SECRET | `webhook.retry_max`, `webhook.timeout_s`; signing secrets → vault | SSRF: block private/loopback URLs |
| 16 | Observability / circuit breakers | KV | `circuit_breaker_configs`, `health_monitor_thresholds`, `middleware_health_threshold` (all registered) | thresholds 0–1 |
| 17 | Workers / cron / queues | KV | `cron.<job>` (cron-validated string), `system.timezone`, `worker.concurrency` | cron parser validation; tz in IANA list |
| 18 | Desktop (Tauri) / VS Code | KV (public) | `client.min_version`, `client.update_channel` | semver validation |
| 19 | Chaos / canary / rollout | REL(`feature_flags`) | rollout % + allow-lists. ADV flags fold in at Phase 1. | 0–100; sha256 bucket (Phase 0) |
| 20 | Search / scraping | KV + existing `crawl_policies` | `search.max_results`, `scrape.timeout_s` | bounds |
| 21 | Sandbox / code execution | KV | `sandbox.timeout_s`, `sandbox.memory_mb` | tighten-only ceiling in code |
| 22 | Email / notification templates | existing `prompt_templates`-style table | — | template variable whitelist |
| 23 | P2P / federation | KV | `federation.enabled`, `federation.peers_max` | — |
| 24 | Guest onboarding / UX limits | REL(`plans`) guest tier | — | — |
| 25 | GitHub governance / global TTLs | **GIT** for governance; KV for runtime TTLs | `rules.yml`, `owner_approvers.json` stay in git | auto-PR pattern only |
| 26 | Web-learning allow/blocklist | existing `crawl_policies` (REL) | domain allow/block rows | domain syntax validation; blocklist wins |
| 27 | Prompt / response formatting | existing `prompt_templates` | — | length bounds |
| 28 | Errors / retries / fallbacks | KV | `retry_budget_max_tokens`, `retry_budget_refill_rate`, `runtime.retry_count` (registered); `provider.fallback_order` | bounds; fallback models must exist in `ai_models` |
| 29 | File / PDF / OCR / diff | KV | `files.max_mb`, `ocr.languages` | bounds |
| 30 | Auth / session / lockout | KV, **tighten-only** | `auth.session_ttl_min`, `auth.lockout_threshold` | DB may lower the TTL or raise strictness, never loosen below the code floor |
| 31 | UI micro-controls (public) | KV (public) | `ui.page_size`, `ui.toast_ms`, `navigation.user` (registered, now list-settable) | 5–200 etc. |
| 32 | **Root meta-profiles** | KV | `system_modes.active` ∈ {normal, degraded, maintenance, lockdown}; `environment_presets.<env>` = a bundle of key overrides | A preset can only reference registered keys. Switching presets is one audited write, and lockdown is tighten-only. |

**`system_modes` / `environment_presets`:**

- A *preset* is a named JSON object of `{key: value}` overrides. Every value is validated through the same registry.
- Activating one is a single `config_set('system_modes.active', …)`, with the full diff in `config_audit`.
- `ConfigService` resolves values in this order: explicit key → active preset → registry default.

---

## 6. What stays in git (not DB)

- `.github/constitution/rules.yml`, gates, `owner_approvers.json`, `config/ci/*`, branch/merge policy, `pr_pipeline_queue.yaml`.
- These change through the existing **auto-PR** pattern: `agent_rule_updates` → `scripts/ci/apply_agent_rule_proposals.py` → PR → owner review.
- Secrets never go in the KV table. Schemas and migrations stay in git.

---

## 7. Guards C1–C14 (v2 wording)

| Guard | v2 implementation |
|---|---|
| C1 schema validation | Registry `ConfigDefinition.validate`; Pydantic models on flag/tool endpoints. **Done.** |
| C2 fail closed | Unknown key → 422; unknown flag in PUT → 404; permissions deny by default. **Done** for config and flags. |
| C3 existence | Fallback models/tools must exist in `ai_models`/`tools_registry` (Phase 1/2) |
| C4/C13 idempotency | RPC upserts; migration idempotent. **Done.** |
| C5 priority | key → preset → default (Phase 1) |
| C6 audit | `config_audit`, atomic with the write, actor from the admin token. **Done** (v1 said `audit_logs`; v2 uses its own portable table). |
| C7 HITL R4+ | tool policy changes for risk ≥ R4 need approval (Phase 2) |
| C8/C9 redaction/SSRF | vault hint-only; webhook URL validation (Phase 1) |
| C10/C11 rate limit / kill switch | `system_modes.active=lockdown` (Phase 1) |
| C12/C14 drift / secret-class | sha256 pin of tool descriptors (Phase 2) |
| **New C15: optimistic concurrency** | `expected_version` → 409. **Done.** |
| **New C16: honest failure** | no silent success. Missing backend → 503, missing RPC → 503 with migration hint. **Done.** |

---

## 8. Phase plan

| Phase | Scope | Exit criteria |
|---|---|---|
| **0 ✅** | Schema unify (`system_config`, `feature_flags`, `tools_registry`); `PUT /config` hardening; flag cache + `hash()` fix; `config_audit` + RPCs | Code + tests in this branch; migration applied and verified on prod; 0 new test reds |
| 1 | `ControlPlaneClient` + `CONTROL_PLANE_*` env; **plans** (merge 5 sources: `plans.ts` Pro $29/120 rpm, `pricing_tiers.json`, `tenant_admin.py` 200 rpm, `tenant_rate_limiter.py` 500 rpm, `rate_limiter.py`); `ai_models`; single flag system (env/DB/ADV/LaunchDarkly → DB + env kill-switch); `api_key_vault`; `system_modes` | One plan source; no hardcoded model ID outside the catalog seed |
| 2 | MCP tool registry + `tool_access_policy`; fix Zod `toolProfile` enum drift and `mcp_hub.update_client` profile; replace the 5× `roleRank < N` literals | Policy-driven tool visibility, audited |
| 3 | Operational keys: migrate timeout/TTL literals (383/87) incrementally into registry keys; Redis pub/sub invalidation | Each migrated literal has a registry entry + test |
| Cut-over | Run the same migrations on the 2nd account; flip `CONTROL_PLANE_*`; revoke agent credentials | Zero code diff at cut-over |

---

## 9. Phase 0: what was done (2026-12-04)

### 9.1 Bugs found and fixed

1. **`PUT /config/{key}` was a no-op in production.** `config_routes.db` was a test stub: `get_config` always returned `None` and `set_config` did nothing. Nothing ever replaced it, so GET always returned 404 and PUT returned `success` without writing.
   - **Fix:** the wrapper now delegates to the real Supabase client and raises `ConfigBackendUnavailable` (503) when none exists.
2. **The `SupabaseDB` retry wrapper swallowed write errors.** It retries 3× and then returns `None`.
   - **Fix:** control-plane writers are excluded and raise typed errors (`core/services/config_errors.py`).
3. **`PUT /config` had no validation, audit, version bump or cache invalidation, and `set_config` always overwrote `category` with "general".**
   - **Fix:** registry validation, atomic `config_set` RPC, `ConfigService.invalidate()`, and `expected_version` with 409 on conflict.
4. **Flag cache was keyed by flag name only, with no TTL.** The first user's allow-list result was served to everyone, and other workers never refreshed.
   - **Fix:** the key is `(flag, user)`, with a TTL of `SUPREMEAI_FLAG_CACHE_TTL_SECONDS` (default 60 s, matching the MCP TS cache).
5. **`ADV_FLAGS` used `abs(hash(...))`, which is process-salted.** The same user could be ON in one worker and OFF in another.
   - **Fix:** `rollout_bucket()` uses sha256 `"{flag}:{user}"`, the same scheme as `is_feature_enabled`.
6. **Schema drift:**
   - `tools_registry` live PK is `tool_id`, but the admin route, `seed_tools_registry.py` and `skill_recommender` used `id` + `dependencies`. Every insert failed, which is why the table had 0 rows.
   - `feature_flags` has no `id`, `created_at` or `updated_at`, but the admin endpoint wrote them and `PUT /feature-flags/{numeric id}` could never match a row.
   - `system_config` `is_active`/`version`/`id` were nullable with no defaults.
   - Bootstrap DDL in `supabase_client.py` declared SERIAL ids and TEXT values.
   - **Fix:** everything is aligned to live, and the migration makes the columns NOT NULL with defaults.
7. **Registry tuple keys (`navigation.user`, `provider.fallback_order`) could never be set from JSON** because a JSON list is not a tuple. Bools were accepted for `(int, float)` keys.
   - **Fix:** the validator normalises lists and rejects bools.

### 9.2 Live DB changes (`xtvkltzmberxekoamala`)

The migration is `control_plane_config_phase0`, verified after apply:

- `system_config`: `id`/`is_active`/`version`/`created_at` are NOT NULL with defaults; `updated_by` added; unique index on `id`.
- `feature_flags`: `created_at`, `updated_at`, `updated_by` added.
- `tools_registry`: `dependencies`, `updated_at`, `updated_by` added; `created_at` changed to timestamptz; `status` NOT NULL default `active` with a CHECK constraint.
- `config_audit` created with RLS on and UPDATE/DELETE/TRUNCATE revoked.
- `config_set` / `config_flag_set` created; EXECUTE for service_role only (`anon`/`authenticated` = false).
- Functional dry run passed before apply: version 1→2, conflict 40001, 4 audit rows, category preserved, allow-list clear. A second run proved idempotency.

### 9.3 Tests

- New: `core/tests/services/test_control_plane_phase0.py` (31 tests).
- Updated to the new contract: `test_api_config_routes.py` (4), `test_api_new_endpoints.py` (1), `test_feature_flags_endpoint.py` (fake gets `set_feature_flag`). No test was skipped or deleted.
- Regression check: 48 related test files, before vs after → **0 new failures**. The 43 pre-existing sandbox failures are the same set.
- `rls_rbac_auditor` findings: 124 → 121.

---

## 10. Owner decisions pending

1. ~~**KV table fork**~~ → **resolved by default** with the recommended option (§3.1, compatibility view; reversible). If the owner prefers the alternative (`system_configs` canonical), only the view and triggers need reversing.
2. AES-256-GCM provider vs Fernet (AES-128) vs `supabase_vault` for `api_key_vault`.
3. The three flag-accessor tests (`browser_use_enabled`/`openhands_enabled` "retired") are still red, as before Phase 0. Product decision: retire the accessors or update the tests?
4. Read access for `system_config`: RLS is on with no policies. As of 2026-12-05, `SupabaseDB` reads go through the seam (service_role), so they work today. The decision is still open: should the runtime get a separate read-only role (least privilege) before the 2nd-account cutover?

## 11. v1 corrections (kept for traceability)

- `mcp-clients.json` lives at `core/config/`.
- `core/browser/` and `core/uploads/` do not exist.
- `PUBLIC_PATHS` is already a setting.
- MCP clients already have a Supabase store.
- Dead files: `compliance-rules.yml`, `audit-rules.yml`, `docker-limits.yml`, `kilo.json`, `mcp-clients.json`.
- v1 §11–31 had no phase; they are now mapped in §5/§8.
- `CONTROL_PLANE_*` env vars did not exist; they are added in Phase 1.
