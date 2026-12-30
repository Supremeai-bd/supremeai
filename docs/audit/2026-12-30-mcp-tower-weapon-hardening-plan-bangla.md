# MCP Tower "Weapon" Hardening Plan — full power for agents, mistake-proof by design

_তারিখ: ২০২৬-১২-৩০ · প্রেক্ষাপট: PR #3113 audit → #3116 implementation চলাকালে owner-নির্দেশিত_
_gভীর বিশ্লেষণ: agent-দের সর্বোচ্চ ক্ষমতা, কিন্তু ভুল করার সুযোগ বন্ধ।_
_এই document-এর প্রতিটি "আছে" দাবি code-প্রমাণসহ; "নেই/দুর্বল" অংশে roadmap।_

> **মতবাদ (doctrine):** ক্ষমতা বাড়ানো আর গার্ড বাড়ানো আলাদা কাজ নয় — **একই লেনে** দুটোই।
> Agent-namespace branch-এ সম্পূর্ণ স্বায়ত্ততা (push/delete/PR), কিন্তু blast radius বড় হলে
> (main, foreign branch, merge, secret-আকৃতির content, prod deploy) target-bound HITL।
> গার্ড সবচেয়ে সস্তা কার্যকর স্তরে: policy (R-level) → tool governance → bridge → DB grant →
> মানুষ। Block নয়, বেশিরভাগ ক্ষেত্রে **escalate** (HITL pending + কারণ) — agent আটকায় না, শেখে।

---

## ১. ইতিমধ্যে যা আছে (verified inventory)

### Policy স্তর
| সুরক্ষা | প্রমাণ |
|---|---|
| Dual-engine R0–R6 (Python hand-mirror + TS schema-driven), parity gate 167 combo PASS | `mcp_policy_schema.json` (SSoT) → generated snapshots; `ops/ci/check_mcp_policy_parity.py` |
| Fail-closed default: unknown tool → R3; unknown context → deny | `risk.engine.ts`, `mcp-access.ts:missingContextDenial` |
| DB-driven grants + capability registry (30s TTL, redeploy ছাড়া প্রভাব) | `tool_access_policy`, `tool_capabilities` (SQL: `apps/core/database/supabase/`) |
| DB allow-override (rank≥1), viewer কখনোই নয়; slot verdict + TOTP step-up override-মুক্ত | `tool-access-policy.ts`, `mcp-access.ts:dynamicAllowOverride` |
| Chat bridge: merge/rollback/deploy/delete fragment block (approval UI নেই বলে) | `agent_tools.py:_TOWER_DESTRUCTIVE_FRAGMENTS` |

### Tool governance স্তর
| সুরক্ষা | প্রমাণ |
|---|---|
| Repo allowlist (supremeai/supremeai-public) + safe-branch (main/master head ব্লক) | `integrations.tools.ts:assertAuthorizedRepo/assertSafeBranch` |
| Branch-ownership lock (২h claim; অন্য agent-এর branch-এ লেখা ব্লক) | `claimBranch/assertBranchWriteAllowed` (#1099) |
| Branch-namespace autonomy: agent/bridge/feature/chore/fix/docs/refactor স্বায়ত্ত, বাইরে HITL | `pushFileHitlReasons` |
| Target-bound HITL: approval নির্দিষ্ট target-এ বাঁধা, cross-target replay ব্যর্থ | `gateTargetedWrite` (merge_pr, delete_monitor, এখন delete_file) |
| Content-binding HITL: push approval নির্দিষ্ট content-hash-এ বাঁধা | `pushFileBinding/assertPushApprovalBinding` |
| Double-base64 করাপশন guard (#2911) | `looksLikeDoubleEncodedBase64` |
| Slug/branch/path safety (`assertSafeFilePath`, traversal ব্লক) | `integrations.tools.ts:219` |
| Post-merge branch cleanup (event-driven) | `events/command_router.ts` |
| Mutation rate-limit | `lib/mcp_rate_limit.ts` + `test_mcp_mutation_rate_limit` |
| Slot live re-authorization প্রতি privileged কলে (demotion সঙ্গে সঙ্গে কার্যকর) + audit | `mcp-access.ts:toolAccessErrorAsync` (#48) |
| Hash-chain audit (Python MCP servers) + HITL audit events | `mcp_audit.py`, `recordSlotAudit` |
| Kill switch (cloud), restore drill | আগের audit batch থেকে wired |

### UX/discovery স্তর
Catalog (role-filtered, DB-aware) → describe (full contract) → invoke; chat-এ
`mcp_tower_catalog/describe/invoke` — agent নিজেই capability খুঁজে নেয়, hallucinate করে না।

## ২. এই round-এ যোগ হলো (PR #3116 commit 3)

| # | কাজ | কেন weapon-grade |
|---|---|---|
| 1 | `github.push_file` schema R1 (আগে implicit R3) | Policy স্তর tool governance-এর সাথে মিলল — agent-branch push আর executor/policy-তে আটকায় না; foreign-branch/secret HITL tool-স্তরেই |
| 2 | `github.delete_file` টুল (Contents DELETE) | মোছার জন্য local git লাগত না — একই governance, target-bound HITL foreign branch-এ |
| 3 | Secret-content scan → HITL escalate | Credential-আকৃতির diff (private key/AKIA/gh-token আকৃতি) branch নির্বিশেষে মানুষের চোখে; label-only reason, content কখনো লগ হয় না; block নয় বলে fixture-এর fake key-ও approve করে যেতে পারে |
| 4 | `create_pr` stale-base drift info | Base এগিয়ে থাকলে `behindBy`+note ফেরত — agent পুরনো base-এ কাজ এগিয়ে নেওয়ার আগেই টের পায়; compare ব্যর্থ হলে unknown (PR অক্ষত) |
| 5 | Bridge argument-aware ব্যতিক্রম | Chat agent agent-namespace branch-এ file মুছতে পারে (টুল governance-ই গার্ড); foreign branch এখনো bridge-block |

## ৩. ফাঁক ও Roadmap (impact ক্রমে)

### P0 — পরের কাজ (ভুলের সবচেয়ে বড় জানালা)
1. **Deploy health-gate + auto-rollback।** আজ `buildRenderDeployAction.verifyFn`
   সত্যিকারভাবে **simulate** করে (`return true`) — deploy সফলতার প্রমাণ নেই।
   কাজ: deploy-এর আগে শেষ-good deployId সংরক্ষণ → status poll → health endpoint →
   fail হলে `rollbackServiceDeploy` স্বয়ংক্রিয় (audit + HITL-pending নয়, policy-automated
   undo — rollback টুল এখন আছেই)। Guard: health flap-এ rollback-loop cap (সর্বোচ্চ ১)।
2. **CI repair loop agent-সম্পূর্ণ করা।** `github.get_failed_logs`, `github.workflow_runs`,
   `github_rerun_workflow` (seed-এ safe/R2) আছেই — যাচাই বাকি: chat bridge-এ এগুলো
   পৌঁছায় কিনা (`rerun` fragment-এ নেই ✓)। কাজ: failed-checks থেকে সরাসরি
   "rerun failed jobs" এক-কল অভিজ্ঞতা + loop-guard (একই commit-এ সর্বোচ্চ ২ rerun)।
3. **Stale-base প্রতিরোধ শক্ত করা।** create_pr warning হয়েছে; পরের ধাপ: `create_branch`
   response-এ `baseHeadSha` ফেরত দেওয়া + `push_file`-এ branch-এর base-এর বর্তমান
   head-এর সাথে তুলনা (drift থাকলে response-এ `baseDrift` সতর্কতা — push ব্লক নয়)।

### P1 — autonomy সম্পূর্ণ করতে
4. **Supabase migration dry-run/apply টুল**: schema diff preview (R0) → backup-first →
   apply (R3 HITL)। এখন DB বদল সম্পূর্ণ ম্যানুয়াল।
5. **Env var SET (write-only HITL)**: মান কখনো echo নয়, শুধু "set করা হয়েছে" নিশ্চিতি;
   approval target-bound। Presence-check (agent) → set-request (HITL) একই flow।
6. **Argument-aware bridge পরিসর বাড়ানো**: `action.render_deploy` dry_run=true chat
   থেকে অনুমোদন (preview), execute এখনো fragment-block — deploy-preview agent নিজে দেখতে পারে।
7. **Python MCP servers-এ dynamic policy**: `tools/mcp` ও `memory/mcp` এখন static
   `evaluate_tool` ব্যবহার করে — `evaluate_tool_with_dynamic_policy`-এ স্যুইচ (TS-এর সাথে একই DB)।
8. **Sandbox lane-এর Docker provider ডিফল্ট**: local runner-এর সৎ সীমা (network isolation
   নয়) — production-এ Docker/E2B lane-কে R1 ডিফল্ট করা, local শুধু dev-এ।

### P2 — সময়ের সাথে বুদ্ধিমান
9. **Approval mining**: একই tool/target বারবার (>N) approve হলে admin-কে এক-ক্লিকে
   DB grant প্রস্তাব (dashboard) — approval fatigue কমে, audit trail থেকে সিদ্ধান্ত।
10. **Error-budget autonomy**: per-tool ব্যর্থতার হার বাড়লে স্বয়ংক্রিয়ভাবে DB grant
    দিয়ে R1→approval-এ নামানো (admin চাইলে off)।
11. **Branch-claim দৃশ্যমানতা**: agent নিজের/অন্যের claim দেখার read tool (conflict এড়াতে)।
12. **Secret rotation request flow**: মেয়াদ-শেষ secret (infisical metadata) থেকে
    admin-HITL rotation request — মান কখনো agent-এর হাতে নয়।

## ৪. Mistake-proofing checklist (ভুল → গার্ড → স্তর)

| ভুলের ধরন | গার্ড | স্তর |
|---|---|---|
| Main-এ সরাসরি push/delete | assertSafeBranch + repo allowlist | Tool |
| অন্য agent-এর branch নষ্ট | Ownership claim lock (২h) | Tool/State |
| পুরনো base-এ PR খোলা | create_pr baseDrift warning | Tool (info) |
| Secret diff-এ কমিট | Secret-scan → HITL escalate | Tool |
| ভুল PR merge | Target-bound HITL + policy R2 + bridge block | তিন স্তর |
| Approval অন্য target-এ replay | approvalTarget / content-hash binding | Tool |
| Encoded-blob করাপশন | Double-base64 guard | Tool |
| Agent-এর হাতে prod deploy | Executor R2 HITL (initiate ≠ execute) | Executor |
| খারাপ deploy থেকে পুনরুদ্ধার নেই | rollback HITL টুল (auto-health-gate P0) | Tool/Roadmap |
| Credential চুরি করে tool চালানো | Slot live re-auth + step-up TOTP | Access layer |
| Role বাড়াতে deploy | DB grants/capabilities (≤30s) | Data layer |
| Audit ছাড়া কাজ | Hash-chain audit + HITL audit | Cross-cutting |

> সারাংশ: আজকের Tower-এ "পূর্ণ ক্ষমতা" দেওয়া হয়েছে ঠিক সেখানেই যেখানে blast radius
> branch-সীমাবদ্ধ — আর প্রতিটি বড় ধাপে target-bound HITL। বাকি সবচেয়ে বড় জানালা হলো
> deploy verification (fake verifyFn) — সেটাই P0-তে সবার আগে। তারপর CI loop ও
> stale-base-এর বাকি অংশ; DB/migration/env-set ক্ষমতা HITL-ঢাকা পথে আসবে, কখনো খালি নয়।

---

## বাস্তবায়ন অগ্রগতি (২০২৬-১২-৩০, PR #3116 round 4)

P0 তিনটিই সম্পন্ন:

1. **Deploy health-gate + auto-rollback ✅** — `buildRenderDeployAction` এখন:
   deploy-এর আগে live deployId ক্যাপচার → POST → status poll (`live` পাস,
   terminal-fail/timeout-এ fail) → ব্যর্থ হলে executor-এর rollback ধাপে
   `POST /rollback`-এ আগের live deploy-এ ফেরত। Deploy POST 5xx-ও আর success
   হিসেবে গণ্য হয় না (আগের কোড `res.ok` পরীক্ষা করত না)। Poll/timeout env-টিউনযোগ্য
   (`RENDER_DEPLOY_POLL_MS`, `RENDER_DEPLOY_VERIFY_TIMEOUT_MS`)।
2. **CI repair loop ✅** — যাচাই করে দেখা গেল `github.rerun_workflow`
   (failed_only সহ) আগেই ছিল, কিন্তু `assertWorkflowRunMutator` সব workflow
   mutation-এ admin চাইতো — agent failed logs দেখেও rerun করতে পারত না।
   এখন guard দক্ষতা-ভিত্তিক: rerun/rerun-failed-jobs = agent+ (idempotent),
   approve/cancel = admin (trust/disruption সিদ্ধান্ত)। Org allowlist অক্ষত।
3. **Stale-base পূর্ণতা ✅** — `create_branch` response-এ `baseBranch`+
   `baseHeadSha` (fork-time head); `push_file`-এ সফল PUT-এর পর main-এর সাথে
   compare করে `baseDrift` (behindBy/aheadBy/status/note) — create_pr-এর একই
   fail-soft প্যাটার্ন, push কখনো ব্লক নয়।

বাকি: P1 (migration dry-run/apply, env-set HITL, bridge deploy-preview,
Python servers dynamic wiring, sandbox Docker default) ও P2 (approval mining,
error-budget autonomy) — §৩-তেই পরিকল্পনা অক্ষত আছে।

---

## বাস্তবায়ন অগ্রগতি (২০২৬-১২-৩০, weapon round 2 — PR #3116-এর পরের PR)

PR #3116 merge-এর পর বাকি P1/P2 (migration টুলটি owner-নির্দেশে বাদ) + একটি
field incident থেকে আসা payload-cap পুনর্নকশা সম্পন্ন:

**Payload-cap পুনর্নকশা (lockfile incident থেকে)** — 520K `package-lock.json` Tower
দিয়ে push করা যাচ্ছিল না: আসল বাধা ছিল dispatch-এর `MCP_TOOL_PAYLOAD_MAX_BYTES`
ডিফল্ট **256KB hard-refuse** (transport ছিল আগেই 1MB)। এখন স্তরবদ্ধ:
dispatch hard-cap 2MB (env-টিউনযোগ্য) → transport 2MB (+ chunked-encoding
streaming byte-count guard, আগে bypass ছিল) → tool-স্তরে `push_file`-এর
decoded আকার >256KB (`TOWER_PUSH_FILE_OVERSIZE_BYTES`) হলে **content-hash-bound
HITL** (refusal নয় — admin approve করলেই একই push যায়), >1MB
(`TOWER_PUSH_FILE_MAX_CONTENT_BYTES`, GitHub Contents API ceiling) হলে honest
refusal। Workflow ফাইল যাচাই: owner সিদ্ধান্তে (২০২৬-১২-২৬) agent-namespace
branch-এ `.github/` সহ সব ফাইল autonomous — বাধা ছিল শুধু payload cap-টাই।

**P1 সম্পন্ন:**
5. **Env var SET ✅** — `action.render_set_env_var` executor-action (R2 HITL):
   মান শুধু closure-তে; parameters/audit-এ শুধু SHA-256 hash; presence-verify;
   ব্যর্থ হলে rollback আগের মান ফেরত/নতুন key মুছে দেয়; override-এ
   service/key/value-hash binding (deploy-এর চেয়ে শক্ত)।
6. **Bridge deploy-preview ✅** — argument-aware ব্যতিক্রম: `dry_run is True`
   (confirm/overrideRequestId ছাড়া) হলে `action.render_deploy` chat থেকে
   preview পায় (live service + latest deploy সারসংক্ষেপ, agent+ স্তরে);
   execute fragment-block-ই থাকে।
7. **Python MCP servers dynamic policy ✅** — `tools/mcp` ও `memory/mcp`
   এখন `evaluate_tool_with_dynamic_policy` (একই Supabase `tool_access_policy`,
   ~15s cache); DB না থাকলে static canonical-এ fail-open।
8. **Sandbox Docker default ✅** — production-এ `sandbox_execute` Docker→E2B
   chain ডিফল্ট (host-side AST+firewall gate-সহ); local শুধু dev-এ বা operator
   opt-in (`SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK=1`); সব output-এ
   `isolation=` সৎ লেবেল। Render-এ Docker নেই বলে cloud chain-ই বাস্তব পথ।

**P2 সম্পন্ন:**
9. **Approval mining ✅** — `tool_policy_mining_report` (admin, read-only):
   একই tool/target বারবার (>N, zero reject) approve হলে DB grant প্রস্তাব
   (প্রয়োগ `tool_policy_set`-এ admin-ই করে; mining কখনো লেখে না)।
10. **Error-budget autonomy ✅** — per-action সাম্প্রতিক ব্যর্থতার হার budget
    (ডিফল্ট: ≥5 samples, ≥3 failures, rate >0.34, window 20) cross করলে
    R0/R1 auto-allow → REQUIRE_APPROVAL (PolicyEngine); সাফল্য জমলে সারে;
    admin off-switch `ERROR_BUDGET_AUTONOMY_ENABLED=0`। পরিধি: executor-action
    (audit যেখানে লেখা হয়)।
11. **Branch-claim visibility ✅** — `github.branch_claims` read tool (R0):
    লাইভ claim তালিকা + agentId filter (push-এর আগে conflict দেখা)।
12. **Secret rotation request ✅** — `infisical.request_rotation`: age-based
    candidate (metadata-only) → admin HITL → audited confirmation; মান বদলানো
    admin dashboard-এই (Tower-এ value-write পথ ইচ্ছাকৃতভাবে নেই)।
    সাথে P0-2-এর বাকি **rerun loop-guard** ✅ (একই run-এ agent-tier rerun
    ডিফল্ট সর্বোচ্চ ২/window, `GITHUB_RERUN_LOOP_CAP`; admin exempt)।

**বাকি (ভবিষ্যৎ):** P1-4 migration dry-run/apply টুল (owner পরে করবেন),
>1MB ফাইলের git-blob push/read flow, dashboard-এ mining প্রস্তাবের one-click
UI (এখন API/report), direct-tool failure audit (error-budget-এর পরিধি বাড়াতে)।

---

## Single-rule consolidation (২০২৬-১২-৩০, owner directive — weapon plan-এর উপরে)

Owner-এর স্পষ্ট নির্দেশ: **একটাই rule** — (ক) client name DB-তে match করলে
Tower access, না করলে নেই; (খ) access পাওয়ার পর role অনুযায়ী DB-তে দেওয়া
tool-set-ই পাবে। সব over-engineering hard-remove করা হলো:

**মুছে দেওয়া হয়েছে:** static classification RBAC gate, `requiredScope` +
`role_scopes` scope gating, capability-lanes mapping ও `capability_lanes_list`
টুল, auto-register guest সৃষ্টি, GitHub handler-এর repo-read scope check,
DB-তে dot-form/spaced duplicate grant ও lanes grant।

**থেকে গেছে (plan doctrine অনুযায়ী authorization নয়):** entry-তে identity
যাচাই (নাম-match/credential/slot, admin-এ email+password), executor R-level
HITL, tool governance (repo/branch/content-binding)।

**Prod DB অবস্থা (যাচাইকৃত):** arena-1/arena-2 দুজনেরই role=`agent`, active;
agent grants 146 (27 নতুন যোগ, duplicate 0); `tool_capabilities` 95 row
seed-sync (deploy stale secret/R4 → internal/R2)। Seed ফাইল:
`control_plane_tool_access_seed.sql`।

বাকি সীমা: Python evaluator DB একদম খালি থাকলে static canonical-এ fallback
(bootstrap) — prod DB-তে grant থাকলেই strict single rule চলে।

**Size-gate একীকরণ (২০২৬-১২-৩০, owner প্রশ্ন):** oversize-এ দুই নিয়ম ছিল —
>256KB HITL, >1MB hard refusal ("admin approve-ও করবে আবার block-ও করবে")।
এখন একটাই gate: >256KB = content-hash-bound HITL। Approval-এর পর যেকোনো
আকার publish হয় — ≤1MB Contents PUT, >1MB Git blob/tree/commit flow
(`pushViaGitTree`)। Size দিয়ে refusal আর নেই (transport safety cap 8MiB
env-টিউনযোগ্য অপরিবর্তিত infra সীমা)।
