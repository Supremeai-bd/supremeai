# MCP Tower Autonomy Audit — agent 99.99% / admin 0.01% লক্ষ্যের বিপরীতে tool inventory

_তারিখ: ২০২৬-১২-৩০ · Scope: MCP Tower-এর সব surface — Python tools server (14 tools),
memory server (~20 tools), TS control plane (15 adapter family + bridge), edge memory,
policy schema SSoT, agent tool specs (chat surface)_
_প্রশ্ন: agent-রা এখন নিজে কতটুকু করতে পারে, কোন কাজে admin লাগে, কী add করলে_
_autonomy বাড়বে কিন্তু regression তৈরি হবে না_

> **মূল সিদ্ধান্ত:** নিরাপত্তা-কাঠামো ইতিমধ্যে production-grade — dual policy engine
> (R0–R6), fail-closed approval, hash-chain audit, tenant isolation। বাধা এখন **ক্ষমতার
> (capability) অভাব**: agent-রা পড়তে/লিখতে (memory, file) পারে, কিন্তু **code চালানো,
> PR খোলা, deploy rollback, DB migration, লগ দেখা** — এই পাঁচটি মূল কাজ হয় approval-আটকে
> (R2+), নয়তো tool-ই নেই। Chat-এ approval hook না থাকায় R5 execute কার্যত unavailable —
> অর্থাৎ coding agent এখন কোড লিখতে পারে, চালিয়ে দেখতে পারে না। Admin-এর 0.01%-এ নামতে
> হলে approval-queue-র বদলে **sandboxed R1 lane + CI/health gate**-এ ভরসা করতে হবে।

---

## ১. বর্তমান মানচিত্র

### Surfaces
| Surface | কোথায় | কী আছে |
|---|---|---|
| Tools MCP server (Python) | `apps/core/tools/mcp/mcp_server.py` | 14 tools: mesh dispatch/status/release, agent send/inbox/ack, topic subscribe, render deploy-preflight/account-status, skill deps, learning path, audit query/verify |
| Memory MCP server (Python) | `apps/core/memory/mcp_server.py` | Knowledge-graph CRUD, semantic search, document RAG ingest, episodes/tasks, learned facts, session-context build (~20 tools) |
| TS Control Plane | `infra/mcp-control-plane/` (15 adapter: github, render, supabase, cloudflare, infisical, redis, qdrant, firecrawl, gemini, devtools/CDP, harness, memory, notify, misc, ai) | Bridge tools (`bridge_submit_patch`, work queue/order/renew/release), CI evidence tools, db_schema_inspect, browser/CDP |
| Edge memory | `infra/edge-gateway` (`mcpMemory.ts`) | Tenant memory hybrid search (RPC `match_memories` + substring fallback) |
| Chat agent surface | `agent_tool_specs.py` (25 specs) | Browser read (R0), click/fill (R2), execute (R5 → **chat-এ unavailable**) ইত্যাদি |
| Tower route (core API) | `apps/core/api/routes/mcp_tower.py` | Service list/probe/stream (user token), reboot/reboot-all (**admin-only**, fail-closed) |

### Policy SSoT (`config/mcp_policy_schema.json`, দুই engine-এ generated snapshot)
R0 read-only auto · R1 safe-write auto · R2–R6 approval · unknown → **R3 default (fail-closed)** ·
provider×action মানচিত্র (render/supabase/redis/github/memory/mesh/browser/fs/task… 55 tool ম্যাপ করা)।

### Enforcement — যাচাইকৃত (আসল, কাগজে নয়)
- **Python:** `_screen_tool_call` — tenant_id বাধ্যতামূলক (`default` tenant প্রত্যাখ্যাত),
  policy screen প্রাক-কলে, প্রতি কলে agent-attribution + args-fingerprint + **hash-chain audit append**;
  R2+ হলে denial payload + `policy_blocked` audit।
- **TS:** `globalPolicyEngine.evaluateAction` → REQUIRE_APPROVAL হলে HITL request তৈরি হয়;
  override-এ **আসল APPROVED record লাগে** — approval ছাড়া plan চালানোর পথ সরানো হয়েছে।
- **Tower route:** mock-token stub সরিয়ে fail-closed admin dependency।

## ২. Autonomy আজ কোথায় আটকে (99.99% লক্ষ্য বনাম বাস্তব)

**স্বায়ত্তশাসিতভাবে agent যা পারে (R0/R1):** সব read/search/status/health/preflight;
memory store/ingest/remember; mesh task dispatch/ack; agent messaging;
`file_write` (R1 — নিচে ঝুঁকি দেখুন); task create/update; contacts resolve;
browser screenshot/inspect (R0)।

**Admin ছাড়া যা পারে না (R2+ বা missing):**

| কাজ | অবস্থা | বাধা |
|---|---|---|
| Code চালিয়ে test করা | `execute_python_code` R5; **chat-এ approval hook নেই → manifest unavailable** | সবচেয়ে বড় autonomy-ব্লকার |
| GitHub PR খোলা/merge | policy map-এ github শুধু commit/push/delete_repo (R2) | PR lifecycle tool নেই (workflow token দিয়ে CI করে, agent সরাসরি নয়) |
| Deploy | render deploy R2 (approval) | blue-green slot awareness আছে, কিন্তু deploy tool-এ health-gate বাঁধা নেই |
| Rollback | **tool-ই নেই** (render actions: restart/deploy/suspend/delete) | ভুল deploy-এর undo ম্যানুয়াল |
| DB migration/backup | supabase actions: insert/update R2, delete R6; migration/backup tool নেই | schema বদল সম্পূর্ণ ম্যানুয়াল |
| Logs দেখা | render/github logs tool tower-surface-এ নেই (CI logs workflow-এ) | incident triage-এ admin |
| CI rerun/failing-check দেখা | TS-এ `ci_evidence/failing_checks` আছে, কিন্তু chat agent surface-এ নেই | repair loop agent নিজে বন্ধ করতে পারে না |
| Secrets | infisical adapter আছে (TS), কিন্তু main policy map-এ নেই | rotation/presence-check ম্যানুয়াল |

## ৩. Regression-risk audit

**শক্তি:** dual-engine parity guard (`check_mcp_policy_parity`), fail-closed default (R3),
hash-chain audit, tenant isolation, args fingerprint, HITL real-record ছাড়া override অসম্ভব।

**ঝুঁকি (ক্রমানুসারে):**
1. **`file_write` R1 auto-allow** — যেকোনো agent কোনো approval ছাড়া ফাইল লেখে। Implementation
   surface ভিন্ন ভিন্ন জায়গায়; **path-root allowlist + secrets-path deny যাচাই করা হয়নি** —
   R1 তালিকায় সবচেয়ে বিপজ্জনক। → workspace-root-এ সীমাবদ্ধ + `.env*`/secrets deny + audit (আছে)।
2. **Deploy-rollback asymmetry** — deploy (R2) আছে, rollback নেই: খারাপ deploy-এর recovery
   ম্যানুয়াল পথে, regression window লম্বা।
3. **Approval queue = shadow bottleneck** — R2+ সবই human; chat-এ approval hook না থাকায়
   request তৈরি হলেও সিদ্ধান্ত UI-তে আটকে থাকে → কার্যত admin 0.01% নয়, queue-নির্ভর।
4. **DB write (R2) dry-run ছাড়া** — insert/update-এর preview/undo নেই; ভুল update = data regression।
5. **Unknown tool → R3** ভালো (fail-closed), কিন্তু policy map-এ নেই এমন আসল tool
   (যেমন Python server-এর audit_query) default R3-তে পড়ে — drift নয়, তবে parity guard
   থাকায় নতুন tool যোগে schema আপডেট বাধ্যতামূলক — সেটাই সঠিক পথ।

## ৪. কী add করা উচিত (99.99% autonomy, regression ছাড়া)

নীতিমালা: **R1 বাড়ানোর আগে sandbox/gate দিয়ে নিরাপদ lane বানাও; R2 tool-এর সাথে**
**dry-run + health-gate + audit বাধ্যতামূলক করো।** Approval থাকে R5/R6-এ (data ধ্বংস, prod delete)।

### P0 — এখনই দরকার (autonomy-র মূল বাধা ভাঙে)
| Tool | Risk | Regression guard |
|---|---|---|
| `render_logs_tail` (service, শেষ N লাইন) | R0 | read-only; PII mask বিদ্যমান sanitation দিয়ে |
| `ci_failed_checks` + `ci_rerun_failed` (chat surface-এ যোগ) | R0 / R1 | rerun শুধু failed job; একই commit-এ সর্বোচ্চ ২ rerun (loop guard) |
| `github_pr_create` (branch+d diff থেকে) | R2 | branch protection + CI green ছাড়া merge নয় (policy-তে enforce); agent নিজে merge করতে পারবে না এই ধাপে |
| `render_rollback` (previous deploy id) | R2 | health-check পাস করা deploy-ই target; deploy tool-এর সাথে জোড়া |
| `sandbox_execute` (isolated container, CPU/mem/time cap, network-off default) | **R1 (sandbox lane)** | code লেখার স্বাধীনতা, prod ছোঁয়ার ক্ষমতা শূন্য sandbox-এ; R5 `execute_python_code` prod-পথে R5-ই থাকুক |

### P1 — autonomy সম্পূর্ণ করতে
| Tool | Risk | Guard |
|---|---|---|
| `supabase_migration_dryrun` + `apply` | R0 / R3 | dry-run diff আগে; apply-এ backup-first (নিচের) |
| `supabase_backup_create` | R2 | restore আলাদা R3 tool, কখনো একসাথে নয় |
| `feature_flag_toggle` (allowlisted flags) | R1 | শুধু schema-তে তালিকাভুক্ত flag; প্রতি toggle audit + auto-revert timer |
| `cache_invalidate` (key pattern, allowlist) | R1 | flushall (R5) থেকে আলাদা; pattern allowlist |
| `secrets_presence_check` (মূল্য নয়, আছে/মেয়াদ) | R0 | মান কখনো ফেরত নয় — triage স্বয়ংক্রিয়, leak শূন্য |
| `deploy_with_health_gate` — render deploy-এর wrapper: blue-green slot health + smoke পাস ছাড়া promote নয় | R2 | tower slot awareness (#3024) ইতিমধ্যে আছে; auto-rollback on health fail (policy-automated, তবু audited) |

### P2 — 0.01%-এর কাছাকাছি (সিদ্ধান্ত-স্তর)
- **In-chat approval UI/hook** — R2 request chat-এই approve করা যায় এমন flow (বর্তমানে সবচেয়ে বড় ঘর্ষণ)।
- **Auto-merge on green**: agent PR + CI green + guardian pass → merge-bot (R2, policy-তে) — মানুষ শুধু ব্যতিক্রম দেখে।
- **Error-budget-based autonomy**: control-plane-এ per-tool success-rate; ব্যর্থতা বাড়লে স্বয়ংক্রিয় R1→R2 downgrade।

## ৫. সারাংশ রায়

নিরাপত্তা-ভিত্তি (policy, audit, tenant, HITL) **99.99% লক্ষ্যের জন্য ইতিমধ্যে সঠিক** —
ঘাটতি capability-তে: agents পড়তে-লিখতে পারে, কিন্তু **চালাতে, খুলতে (PR), ফেরাতে (rollback),
দেখতে (logs)** পারে না। P0 পাঁচটি tool (logs, CI repair, PR create, rollback, sandbox execute)
যোগ করলে coding/repair/deploy loop পুরোটা agent-নিজে বন্ধ করতে পারবে; মানুষ থাকবে
শুধু R3+ সিদ্ধান্তে (migration apply, data ধ্বংস/পরিবর্তন) — সেটাই 0.01%-এর বাস্তব রূপ।
একই সাথে `file_write` R1-এর scope শক্ত করা (workspace allowlist) P0-এরই অংশ।

---

## সংশোধনী (errata, ২০২৬-১২-৩০ — owner verify-র পর)

**§২-এর "GitHub PR খোলা/merge — tool নেই" দাবিটি ভুল ছিল।** যাচাই করে দেখা গেছে:
`github.create_pr`, `github.update_pr` ও `github.merge_pr` TS Tower-এ **আগেই ছিল**
(`integrations.tools.ts`) — `merge_pr` target-bound HITL gate-সহ। এই audit Python
policy-map + chat-spec surface দেখে TS tools মিস করেছিল। আসল অবস্থা ছিল: tools আছে,
কিন্তু policy schema-তে explicit action না থাকায় দুটোই default R3 (create-ও
approval-আটকে), আর chat bridge-এর destructive fragments-এ `merge` ছিল না।

**Implementation (এই PR-এই করা):**
- Policy SSoT: `github.create_pr`/`update_pr` = **R1** (agent স্বায়ত্ত), `github.merge_pr` = **R2**
  explicit REQUIRE_APPROVAL; `render.rollback` = R2, `render.list_deploys` = R0;
  `agent_tools.sandbox_execute` = R1। দুই snapshot regenerate + parity gate PASS
  (gate-এর legacy path bug-ও সারানো — main-এই ভাঙা ছিল)।
- Chat bridge: `_TOWER_DESTRUCTIVE_FRAGMENTS`-এ `merge` + `rollback` — chat agent
  merge চেষ্টাই করতে পারে না; PR খোলা যায়, merge শুধু admin HITL।
- `render.rollback` tool (নতুন): target-bound `gateTargetedWrite` HITL — প্রথম কলে
  pending, admin approve-এর পর একই target-এ retry-তেই execute; replay-protected।
- `sandbox_execute` (R1 lane): `LocalSandboxRunner` workspace-write tier-এর উপর —
  env-scrub (secret leak যাচাইসহ), cwd-জেল, timeout, output cap; raw prod execute
  R5-ই থাকে। সৎ সীমা: process-local confinement, OS network isolation নয়।
- `file_write` hardening: deny-list-এ key-material (`.pem/.key/.p12/.pfx/.ssh/.aws/
  private_key` ইত্যাদি) + 1M char content cap (আগে workspace jail + মৌলিক secret
  fragments ছিল — এই audit-এর "scope যাচাই করা হয়নি" মন্তব্যটি আংশিকভাবে ভুল ছিল)।
