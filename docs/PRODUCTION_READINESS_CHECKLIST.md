# SupremeAI — Production Readiness Checklist

> **Status: HISTORICAL reference.** Most rows were last synced 2026-11-18 against `main` HEAD `473d3cb` via live probes of that date. That SHA and those health readings are now **STALE** — they are NOT proof of current production state. Re-verify every result against a fresh run before treating it as current.
>
> **Evidence-linked format (target).** Each acceptance should eventually carry: `Checker/Test → Environment → Audited/Deployed SHA → Run evidence (CI run / log link) → Observed time → Result`. Per-item evidence is filled in as real runs happen; rows without it are **UNKNOWN**, not proven.
>
> **Result vocabulary:** `PASS` (verified) · `FAIL` (verified broken) · `UNKNOWN` (not verified) · `STALE` (old evidence) · `SKIPPED` (check not run) · `N/A` (not applicable). Legacy checkbox markers have been mapped to `PASS` / `FAIL` / `UNKNOWN`.

---

## A. Infrastructure & Service Health

| # | Check Item | Status | Note |
|---|---|---|---|
| A1 | Render Primary (Core API) — service healthy | PASS | `200` on `/health/live` (2026-11-18) — recovered from earlier `update_failed` |
| A2 | Render CI Runner — response latency normal | FAIL | Last canary reported `503 Service Unavailable` for ci-runner (auxiliary, non-blocking) |
| A3 | Cloudflare Edge Mesh — latency < 400ms | FAIL | 1632ms detected — edge worker check needed |
| A4 | Worker service — healthy | PASS | |
| A5 | Scraper service — healthy | PASS | |
| A6 | MCP service — healthy | FAIL | `/health` returned `503` (2026-11-18); CI now classifies mcp-tower as auxiliary canary |
| A7 | API Shield — healthy | PASS | |
| A8 | Brain service — healthy | PASS | `/health` = `200` for tiny-brain (2026-11-18) |
| A9 | Supabase — healthy | PASS | |
| A10 | Redis — PONG response confirmed | PASS | |
| A11 | Infisical secrets — reachable | PASS | |
| A12 | Kaggle pool — healthy | PASS | |
| A13 | Telegram bot — healthy | PASS | |

---

## B. Deployment Parity (Release Gate)

| # | Check Item | Status | Note |
|---|---|---|---|
| B1 | API Gateway SHA — deployed SHA matches repo HEAD | PASS | Post-deploy canary (run 44335970461) tagged gateway/api OK; live `/healthz` = `200` (SHA not exposed on health endpoint — see B9) |
| B2 | Core service — parity verified | PASS | |
| B3 | MCP service — parity verified | PASS | |
| B4 | Worker service — parity verified | PASS | |
| B5 | Scraper service — parity verified | PASS | |
| B6 | Brain service — parity verified | PASS | |
| B7 | Monorepo SSOT — satellites archived/read-only | UNKNOWN | Confirm all satellite repos archived |
| B8 | Re-audit: release gate PASSED | UNKNOWN | Blocked by B1 |
| B9 | Deployed SHA observable via health endpoint | UNKNOWN | `/healthz` exposes `version` only; add `git_sha` so B1 can be verified without the deploy log |

---

## C. Authentication & User Accounts

| # | Check Item | Status | Note |
|---|---|---|---|
| C1 | Signup flow (Supabase Auth + Firebase) — E2E | UNKNOWN | |
| C2 | Login flow — E2E | UNKNOWN | |
| C3 | SSO login — works | UNKNOWN | |
| C4 | Session refresh — works | UNKNOWN | |
| C5 | Logout — invalidates session | UNKNOWN | |
| C6 | Onboarding flow (adaptive_onboarding flag ON) | UNKNOWN | |
| C7 | Profile routes — save/update verified | UNKNOWN | |
| C8 | Preferences routes — save/update verified | UNKNOWN | |
| C9 | API keys — generate works | UNKNOWN | |
| C10 | API keys — revoke works | UNKNOWN | |
| C11 | API keys — scoping enforced | UNKNOWN | |

---

## D. Chat & AI Interface

| # | Check Item | Status | Note |
|---|---|---|---|
| D1 | Chat — send message, receive response | UNKNOWN | |
| D2 | Chat — history persists | UNKNOWN | |
| D3 | Chat — branch conversations | UNKNOWN | |
| D4 | SSE streaming chat — works | UNKNOWN | |
| D5 | swarm_stream — works | UNKNOWN | |
| D6 | Chat search — works | UNKNOWN | |
| D7 | Chat export — works | UNKNOWN | |
| D8 | File upload in chat (chat_upload.py) | UNKNOWN | |
| D9 | Voice: WebSocket voice route — real call test | UNKNOWN | |
| D10 | Deep research route — works | UNKNOWN | |
| D11 | Reasoning route — works | UNKNOWN | |
| D12 | Cognitive route — works | UNKNOWN | |
| D13 | meta_ai route — works | UNKNOWN | |
| D14 | Prompt templates — render correctly | UNKNOWN | |
| D15 | Slash commands — route correctly | UNKNOWN | |

---

## E. Agent System

| # | Check Item | Status | Note |
|---|---|---|---|
| E1 | Agent create/edit/delete — works | UNKNOWN | |
| E2 | Agent registry — accurate | UNKNOWN | |
| E3 | Agent workspace — works | UNKNOWN | |
| E4 | Agent tasks — works | UNKNOWN | |
| E5 | Agent actions — works | UNKNOWN | |
| E6 | Agent breeding — works | UNKNOWN | |
| E7 | AI assignment — works | UNKNOWN | |
| E8 | Missions: create → state machine → complete (E2E) | UNKNOWN | |
| E9 | Task gateway — works | UNKNOWN | |
| E10 | Async task router — works | UNKNOWN | |
| E11 | Scheduled tasks — works | UNKNOWN | |
| E12 | HITL: approval_manager — works | UNKNOWN | |
| E13 | HITL: websocket_hitl — works | UNKNOWN | |
| E14 | HITL: SSE stream — works | UNKNOWN | |
| E15 | Session stream — live monitoring works | UNKNOWN | |
| E16 | Session takeover — works | UNKNOWN | |

---

## F. Projects, Files & Workspaces

| # | Check Item | Status | Note |
|---|---|---|---|
| F1 | Project CRUD — works | UNKNOWN | |
| F2 | task_workspace — works | UNKNOWN | |
| F3 | codeflow — works | UNKNOWN | |
| F4 | File upload (with upload_validator) — works | UNKNOWN | |
| F5 | File download — works | UNKNOWN | |
| F6 | Artifacts — persist correctly | UNKNOWN | |
| F7 | GitHub repos.py — works | UNKNOWN | |
| F8 | GitHub webhooks — HMAC signature verified | UNKNOWN | |
| F9 | PR review API — works | UNKNOWN | |
| F10 | IDE trio — works | UNKNOWN | |
| F11 | code_dependency_graph — builds correctly | UNKNOWN | |
| F12 | Markdown tools — works | UNKNOWN | |
| F13 | Share route — public link with correct permissions | UNKNOWN | |

---

## G. Browser, Scraper & Sandbox

| # | Check Item | Status | Note |
|---|---|---|---|
| G1 | Stealth browser: session_manager — works | UNKNOWN | |
| G2 | Stealth browser: vault — works | UNKNOWN | |
| G3 | Browser action registry — works | UNKNOWN | |
| G4 | Scraper E2E — works | UNKNOWN | |
| G5 | selector_healing — works | UNKNOWN | |
| G6 | Crawler admin — works | UNKNOWN | |
| G7 | Sandbox API — works | UNKNOWN | |
| G8 | MicroVM isolation — untrusted code contained | UNKNOWN | |
| G9 | IP blocklist manager — active | UNKNOWN | |
| G10 | Human behavior simulation — active | UNKNOWN | |
| G11 | Internet monitor — works | UNKNOWN | |

---

## H. Memory, Knowledge & RAG

| # | Check Item | Status | Note |
|---|---|---|---|
| H1 | Chat memory — persists across sessions | UNKNOWN | |
| H2 | global_memory — works | UNKNOWN | |
| H3 | Memory MCP — works | UNKNOWN | |
| H4 | Knowledge base: index — works | UNKNOWN | |
| H5 | Knowledge base: hybrid search — works | UNKNOWN | |
| H6 | Knowledge base: semantic search — works | UNKNOWN | |
| H7 | Knowledge base: QA — works | UNKNOWN | |
| H8 | Feature flag: mem0 ON → premium path | UNKNOWN | |
| H9 | Feature flag: mem0 OFF → free fallback | UNKNOWN | |
| H10 | Feature flag: graphiti ON → premium path | UNKNOWN | |
| H11 | Feature flag: graphiti OFF → free fallback | UNKNOWN | |
| H12 | Living brain / living engine — works | UNKNOWN | |
| H13 | Cache predictions — works | UNKNOWN | |

---

## I. Integrations, MCP & Marketplace

| # | Check Item | Status | Note |
|---|---|---|---|
| I1 | Integrations — connect/disconnect each connector | UNKNOWN | |
| I2 | MCP hub — works | UNKNOWN | |
| I3 | MCP marketplace — works | UNKNOWN | |
| I4 | mcp_tower route — works | UNKNOWN | |
| I5 | Skills marketplace — works | UNKNOWN | |
| I6 | Plugin submissions — works | UNKNOWN | |
| I7 | tools_registry — works | UNKNOWN | |
| I8 | n8n webhooks — works | UNKNOWN | |
| I9 | CDC webhooks — works | UNKNOWN | |
| I10 | CI webhooks — works | UNKNOWN | |
| I11 | webhooks_ai — works | UNKNOWN | |
| I12 | BYOC API — works | UNKNOWN | |
| I13 | Kaggle route — works | UNKNOWN | |
| I14 | Cloud mesh — works | UNKNOWN | |
| I15 | Mesh mailbox — works | UNKNOWN | |
| I16 | Mesh tasks — works | UNKNOWN | |

---

## J. Billing, Payments & Tiers

| # | Check Item | Status | Note |
|---|---|---|---|
| J1 | Subscription plan upgrade flow — works | UNKNOWN | |
| J2 | Subscription plan downgrade flow — works | UNKNOWN | |
| J3 | Payment webhook — verified | UNKNOWN | |
| J4 | Escrow service — transaction test passed | UNKNOWN | |
| J5 | Usage metrics — accurate | UNKNOWN | |
| J6 | Quota enforcement (rate_limit_quota) — active | UNKNOWN | |
| J7 | cost_guard — active | UNKNOWN | |
| J8 | Tier-S route permissions — enforced | UNKNOWN | |

---

## K. Admin Auth & Dashboard

| # | Check Item | Status | Note |
|---|---|---|---|
| K1 | Admin login — works | UNKNOWN | |
| K2 | JIT OTP via Discord — works | UNKNOWN | |
| K3 | JIT OTP via Email — works | UNKNOWN | |
| K4 | JIT OTP Discord fallback to Email — works | UNKNOWN | |
| K5 | All admin dashboard pages — load correctly | UNKNOWN | |
| K6 | Realtime dashboard — live data showing | UNKNOWN | |
| K7 | admin_god (super-admin guard) — enforced | UNKNOWN | |
| K8 | Tenant admin — works | UNKNOWN | |
| K9 | Access control — enforced | UNKNOWN | |
| K10 | admin_decisions — works | UNKNOWN | |

---

## L. Admin Operations & Governance

| # | Check Item | Status | Note |
|---|---|---|---|
| L1 | admin_llm — model routing control works | UNKNOWN | |
| L2 | admin_routing — works | UNKNOWN | |
| L3 | advanced_router — works | UNKNOWN | |
| L4 | admin_policies — enforced | UNKNOWN | |
| L5 | execution_policies — enforced | UNKNOWN | |
| L6 | MCP policy allowlist — active | UNKNOWN | |
| L7 | HITL admin — works | UNKNOWN | |
| L8 | external_agents_admin — works | UNKNOWN | |
| L9 | simulator_admin — works | UNKNOWN | |
| L10 | Ecosystem admin — works | UNKNOWN | |
| L11 | Crawler admin — works | UNKNOWN | |
| L12 | render_preflight_admin — works | UNKNOWN | |
| L13 | Maintenance mode — works | UNKNOWN | |
| L14 | Healing / healing_stats — active | UNKNOWN | |
| L15 | syncguard — active | UNKNOWN | |
| L16 | CI dashboard — data showing | UNKNOWN | |
| L17 | traffic_monitor — active | UNKNOWN | |
| L18 | service_topology — accurate | UNKNOWN | |

---

## M. Admin Analytics & Learning

| # | Check Item | Status | Note |
|---|---|---|---|
| M1 | Analytics dashboard — data showing | UNKNOWN | |
| M2 | Metrics dashboard — data showing | UNKNOWN | |
| M3 | Usage dashboard — data showing | UNKNOWN | |
| M4 | admin_evaluation — feedback loop works | UNKNOWN | |
| M5 | admin_learning — works | UNKNOWN | |
| M6 | merge_learning — feedback recorded | UNKNOWN | |
| M7 | Feedback route — user reports reach admin | UNKNOWN | |
| M8 | Intelligence insights — works | UNKNOWN | |
| M9 | Evolution route — works | UNKNOWN | |

---

## N. Studio UI

| # | Check Item | Status | Note |
|---|---|---|---|
| N1 | Login → Dashboard → Chat → Agent → Settings (full user journey) | UNKNOWN | |
| N2 | Admin UI: all admin pages load | UNKNOWN | |
| N3 | TypeScript typecheck — 0 errors | UNKNOWN | |
| N4 | Visual QA — no broken layouts | UNKNOWN | |
| N5 | i18n Bengali (bn) — complete | UNKNOWN | |
| N6 | i18n English (en) — complete | UNKNOWN | |
| N7 | Accessibility — passes | UNKNOWN | |
| N8 | Mobile BFF (mobile_bff.py) — mobile view correct | UNKNOWN | |

---

## O. Database & Storage

| # | Check Item | Status | Note |
|---|---|---|---|
| O1 | 150 tables schema review — all synced | UNKNOWN | |
| O2 | Alembic migrations — synced with schema | UNKNOWN | |
| O3 | RLS policies — verified on every user-facing table | UNKNOWN | |
| O4 | MinIO/storage — file persistence works | UNKNOWN | |
| O5 | Redis cache invalidation — works | UNKNOWN | |
| O6 | Redis 5-account rotation — works | UNKNOWN | |

---

## P. Security (All Layers)

| # | Check Item | Status | Note |
|---|---|---|---|
| P1 | Gitleaks — zero findings | UNKNOWN | |
| P2 | Semgrep — zero findings | UNKNOWN | |
| P3 | GitHub secret scanning — zero findings | UNKNOWN | |
| P4 | Gateway: prompt injection detection — active | UNKNOWN | |
| P5 | Gateway: input sanitization — active | UNKNOWN | |
| P6 | Gateway: secret masking — active | UNKNOWN | |
| P7 | Gateway: stealth_webhook — tested | UNKNOWN | |
| P8 | OTP channel: secret masking in logs — confirmed | UNKNOWN | |
| P9 | Error responses: sanitized (no stack traces) | UNKNOWN | |
| P10 | Rate limiting — active | UNKNOWN | |
| P11 | Circuit breaker — active | UNKNOWN | |
| P12 | tool_pruner — active | UNKNOWN | |
| P13 | CORS — restricted to allowed origins | UNKNOWN | |
| P14 | Auth middleware — protects all private routes | UNKNOWN | |
| P15 | Protected paths guard — tested | UNKNOWN | |

---

## Q. CI/CD & Deploy Pipeline

| # | Check Item | Status | Note |
|---|---|---|---|
| Q1 | unified-pipeline.yml: 7 PR guards — all green | UNKNOWN | |
| Q2 | Python matrix — all pass | UNKNOWN | |
| Q3 | Auto-landing (squash merge) — works | UNKNOWN | |
| Q4 | Satellite dispatch/sync — works | UNKNOWN | |
| Q5 | 4-level runner tier failover — tested | UNKNOWN | |
| Q6 | Bridge intake: work_claim → patch → gated PR (E2E) | UNKNOWN | |
| Q7 | Zero-residue auto-prune — confirmed | UNKNOWN | |

---

## R. Monitoring, Alerts & Testing

| # | Check Item | Status | Note |
|---|---|---|---|
| R1 | Telemetry — active | UNKNOWN | |
| R2 | performance_metrics — collecting | UNKNOWN | |
| R3 | Grafana dashboard — data showing | UNKNOWN | |
| R4 | Telegram alert bot — incident notification delivered | UNKNOWN | |
| R5 | Full pytest suite — green | UNKNOWN | |
| R6 | Evals suite — green | UNKNOWN | |
| R7 | Adversarial suite — green | UNKNOWN | |
| R8 | Coverage threshold — met | UNKNOWN | |

---

## S0. Route Coverage (Routes Not Covered Above)

> These routes exist in `gateway/routes/` and must be verified before production sign-off.

| # | Check Item | Status | Note |
|---|---|---|---|
| S0a | `access.py` — route loads, auth guard active | UNKNOWN | |
| S0b | `capabilities.py` — workspace capabilities return correctly | UNKNOWN | |
| S0c | `circles.py` — works | UNKNOWN | |
| S0d | `config_routes.py` — config endpoint returns correct values | UNKNOWN | |
| S0e | `public_config.py` — public config safe (no secrets exposed) | UNKNOWN | |
| S0f | `control_plane.py` — control plane route works | UNKNOWN | |
| S0g | `conversations.py` — conversation listing/management works | UNKNOWN | |
| S0h | `dock_actions.py` — dock actions work | UNKNOWN | |
| S0i | `dock_integrations.py` — dock integrations work | UNKNOWN | |
| S0j | `email.py` — email sending route works | UNKNOWN | |
| S0k | `events.py` — events route works | UNKNOWN | |
| S0l | `graph.py` — graph route works | UNKNOWN | |
| S0m | `internal.py` — internal route locked down (not publicly accessible) | UNKNOWN | |
| S0n | `kernel_dispatch.py` — kernel dispatch works | UNKNOWN | |
| S0o | `llm_gateway_routes.py` — LLM gateway routes work | UNKNOWN | |
| S0p | `media.py` — media upload/serve works | UNKNOWN | |
| S0q | `plugins.py` — plugin management route works | UNKNOWN | |
| S0r | `site_actions.py` — site actions work | UNKNOWN | |
| S0s | `social_growth.py` — social growth route works | UNKNOWN | |
| S0t | `web_ai_proxy.py` — web AI proxy works | UNKNOWN | |
| S0u | `workspace_capabilities.py` — works | UNKNOWN | |
| S0v | `workspace_feature_routes.py` — feature flags per workspace correct | UNKNOWN | |
| S0w | `zero_cost.py` — zero cost route works | UNKNOWN | |

---

## S. Cost, Docs & Final Gate

| # | Check Item | Status | Note |
|---|---|---|---|
| S1 | Render free minutes budget reviewed (364 min remaining) | UNKNOWN | |
| S2 | OpenAPI schema — up to date | UNKNOWN | |
| S3 | CONSUMERS.md — up to date | UNKNOWN | |
| S4 | FAQ — up to date | UNKNOWN | |
| S5 | Rollback plan — documented and tested | UNKNOWN | |
| S6 | Disaster recovery runbook — tested | UNKNOWN | |
| S7 | system_parity_audit — release gate PASSED | UNKNOWN | |

---

## T. System-Level Production Checks (Missing from Original — Critical)

| # | Check Item | Status | Note |
|---|---|---|---|
| T1 | All required env vars set in production (Infisical/Render) | UNKNOWN | DATABASE_URL, REDIS_URL, SUPABASE_URL, OPENAI_API_KEY, NEXTAUTH_SECRET etc. |
| T2 | SSL/TLS — all endpoints HTTPS, certs not expired | UNKNOWN | |
| T3 | CORS — wildcard `*` NOT active in production | UNKNOWN | Must be restricted to known origins only |
| T4 | k6 load test — API handles expected concurrent users | UNKNOWN | scripts/k6/ |
| T5 | Cold start time — Render service responds within 30s after sleep | PASS | Verified: Cloudflare Keepwarm Mesh Worker (`supremeai-render-keepwarm`) pings all 6 Render nodes on a 5-min cron; live mesh probe passed with 240ms elapsed time (2026-11-18) |
| T6 | Database backup — restore tested successfully | UNKNOWN | |

---

## U. Resilience, Safety & Ops Hardening

| # | Check Item | Status | Note |
|---|---|---|---|
| U1 | Database connection pool exhaustion test | UNKNOWN | High-traffic pool starvation & pgBouncer limit check |
| U2 | Idempotency of payment & billing webhooks | UNKNOWN | Event ID deduplication to prevent double-charging/credits |
| U3 | File-upload virus/malware scanning & MIME validation | UNKNOWN | ClamAV / polyglot file & SVG XSS execution prevention |
| U4 | Graceful shutdown & SIGTERM handling | UNKNOWN | In-flight SSE streams & agent tasks not dropped during deploys |
| U5 | Log retention policy & automated PII/secret scrubbing | UNKNOWN | Compliance and zero credential leakage in telemetry |
| U6 | Third-party API key zero-downtime rotation drill | UNKNOWN | OpenAI, Supabase, Anthropic keys rotatable without outage |
| U7 | Frontend bundle size & performance budget | UNKNOWN | Next.js chunks, Core Web Vitals (LCP/INP), size budget |
| U8 | MCP tool-name contract & schema tests | UNKNOWN | Dotted vs snake_case naming & parameter regression test |

