# Folder Organization (#2297) — Phase R1 Reconciliation & Ownership Audit (2026-12-15)

Status: **proposal only — কোনো ownership, folder move বা surface approval নয়**।  
Machine-readable SSOT: [`config/ci/reorg_2297_r1_reconciliation.json`](../../config/ci/reorg_2297_r1_reconciliation.json)  
পূর্বের phase-1 প্রস্তাবনা (R1-এ অপরিবর্তিত): [`config/ci/reorg_2297_ownership_manifest.json`](../../config/ci/reorg_2297_ownership_manifest.json) এবং [`docs/architecture/MONOREPO_TRANSITION_2297.md`](../architecture/MONOREPO_TRANSITION_2297.md)।

## ১. Pinned snapshot ও scope

- **Repository / base ref:** `Supremeai-bd/supremeai` · `refs/heads/main` @ **`4e8e62d10078d6a331df044531f8f69fe3152fe5`**
- **Open PRs (snapshot মুহূর্তে):** `0` (Core repo)
- **Out of scope:** Public sync readiness, `supremeai-public` outbound sync, `public-mirror/` rename, production deploy promotion, এবং unrelated security/CI বাগ ফিক্স।
- **Manifest protection:** [`config/ci/reorg_2297_ownership_manifest.json`](../../config/ci/reorg_2297_ownership_manifest.json) (`base_sha: 9ca08c67...`) R1-এ **unilateral approval হিসেবে বদলানো হয়নি**।
- **Tracked tree inventory:** মোট **4,749** tracked file (`core/` 2,276, `tests/` 527, `scripts/` 485, `infrastructure/` 471, `gateway/` 324, `public-mirror/` 183, `docs/` 102, `browser/` 84, `api-schemas/` 26, `config/` 21, `tooling/` 3; `apps/`, `services/`, `packages/`-এ `0`)।
- **`core/` root `.py` বিভাজন (140 tracked / guard flat 138):**
  - `30` টি `sys.modules[__name__]` alias (`#2306`: 4, `#2334`: 26)
  - `11` টি re-export / deprecated / ASGI entrypoint facade (`#2304`: 4, pre-2297: 7)
  - `3` টি বিশেষ ফাইল (`core/__init__.py`, `core/conftest.py`, `core/version.py`)
  - `96` টি non-facade implementation (এগুলো move approval বা progress score নয়)

## ২. `main`-এ ইতিমধ্যে merge হওয়া `#2297` PR-সমূহ

| PR | Commit SHA | Files | সারসংক্ষেপ |
|---|---|---:|---|
| `#2299` | `3cdfa444ee0b` | 4 | Phase 1 architecture inventory |
| `#2304` | `84796d461773` | 27 | Error / request context ও release identity relocation (4 facade) |
| `#2306` | `15423652d4c0` | 23 | Browser session subsystem relocation (4 `sys.modules` alias) |
| `#2308` | `e9950df4cced` | 13 | Golden evaluator → `tooling/evals/golden/` |
| `#2309` | `257be23b3982` | 3 | Ownership proposal manifest |
| `#2326` | `92e88ab2e81e` | 3 | Cross-repo patch sync (`#2320` `test_mcp_tower_runtime_contract.py` সহ) |
| `#2334` | `cac8043ac371` | 126 | `#2328` security fix + একত্রিত `#2305/#2307/#2310/#2312–#2316/#2318` (26 alias) + `#2319` + `#2323` |

## ৩. ১৮টি surviving `agent/*2297*` branch-এর semantic reconciliation

প্রতিটি branch-এর exact `merge-base..tip` diff-কে `origin/main` (`4e8e62d`) বনাম blob-level ও hunk-level যাচাই করা হয়েছে (সম্পূর্ণ 40-char SHA JSON-এ):

| অবস্থা | সংখ্যা | ব্রাঞ্চসমূহ (PR) | সিদ্ধান্ত |
|---|---:|---|---|
| **সম্পূর্ণ absorbed — replay নয়** | 11 | `2297-database-domain-layout` (`#2305`), `2297-full-job-log-pagination` (`#2323`), `arena-2-2297-core-knowledge-policy-domain` (`#2310`), `arena-2-2297-agents-runtime` (`#2312`), `arena-2-2297-agent-supervisor` (`#2313`), `arena-2-2297-agent-mailbox-sentinel` (`#2314`), `arena-2-2297-agent-tool-loop` (`#2315`), `arena-2-2297-agent-tool-specs` (`#2316`), `arena-2-2297-routing-capabilities` (`#2318`), `arena-2-2297-gateway-browser-runtime` (`#2319`), `arena-2-2297-mcp-infrastructure-contract` (`#2320`) | `retire_after_owner_review` (`DEC-6`) |
| **Absorbed (মাত্র ১-লাইন canonical import বাকি)** | 1 | `2297-llm-input-domain` (`#2307`) | `extract_1_line_then_retire` (`REM-3`) |
| **খালি (0 commit ahead)** | 1 | `2297-phase2-contract-boundaries` (কোনো PR নেই) | `retire_after_owner_review` (`DEC-6`) |
| **বাস্তব অবশিষ্ট candidate** | 2 | `2297-runtime-contract-delivery` (`003d29b20400`), `2297-url-policy-mirror-tooling` (`f31798952413`) | `evaluate_in_r2` (`REM-1`, `REM-2`) |
| **ঐতিহাসিক audit / preflight (stale base `fe3d1146`)** | 3 | `2297-core-runtime-audit` (`#2321`), `2297-tooling-config-layout` (`#2322`), `2297-layout-integration` (`#2324`, superseded) | `reference_only` |

### ⚠️ Blind replay করলে যে security/layout regression ফিরবে

Stale `arena-2-2297-*`, `database`, `llm-input` বা `full-job-log-pagination` অন্ধভাবে apply করলে `main`-এর গুরুত্বপূর্ণ ফিক্স **revert** হয়ে যাবে:

1. **`#2328` security fix revert:** `core/api/routes/agent_workspace.py`, `admin_v1.py`, `evolution.py`-এ CodeQL stack-trace-exposure এবং `evolution.py`-এর path-containment check।
2. **`#2337` auth fix revert:** `infrastructure/mcp-control-plane/src/tools/github.tools.ts`-এ `taskStepUpDenial` org-read OTP যাচাই এবং `package.json`-এ `test:step-up-channels`।
3. **`#2306` / `#2334` relocation revert:** `core/agent_chat_loop.py` (6-লাইন alias-এর জায়গায় পুরোনো 557-লাইন ফাইল) এবং `core/api/routes/browser/__init__.py`, `health.py`, `startup/agents.py`, `agent_tools.py`, `agent_tool_policy.py`-এর canonical import।

## ৪. Deduplicated অবশিষ্ট diff (মাত্র ৩টি actionable)

1. **`REM-1` (`agent/2297-runtime-contract-delivery` → R2/R5, 8 non-gen file, `+313/-8`):** isolated Core/Gateway image-এর জন্য `core/security/contract_data/{network-policy,pii-policy}.json` (দুটিই `main`-এর `public-mirror/packages/contracts/`-এর সঙ্গে byte-identical: 2,599 B ও 1,500 B), fail-closed `contract_loader.py`, `contract_parity_guard.py`, `run_guards.py` এবং 3টি টেস্ট। **Merge শর্ত:** `scripts/ci/run_guards.py`-এ `#1012`-এর `telemetry_attr_guard.py` entry বজায় রাখতে হবে।
2. **`REM-2` (`agent/2297-url-policy-mirror-tooling` → R2/R6, 4 non-gen file + stale `MODULE_MAP.md`, `+136/-1`):** `core/url_policy.py` → `browser/url_policy.py` (বর্তমানে byte-identical, 8,154 B) সিঙ্ক টুল `scripts/ops/sync_url_policy_mirror.py`, টেস্ট, doc ও `docs/runbooks/manual_tools.yml`। **Merge শর্ত:** `manual_tools.yml`-এ `#2301`-এর `public_snapshot_inventory.py` রাখুন এবং `MODULE_MAP.md` regenerate করুন।
3. **`REM-3` (`agent/2297-llm-input-domain` → R3/R4, ১ লাইন):** `#2334` merge-এ `core/agents/runtime/agent_chat_loop.py:46` এখনও `from core.prompt_handler import (...)` রেখেছে (উদ্দেশ্য ছিল `core.llm.prompt_utils`)। একইভাবে `core/llm/llm_gateway/__init__.py:50` ও `completion.py:38`-এ relative import `from ...prompt_handler import (...)` আছে। বর্তমানে `sys.modules` alias-এর কারণে runtime-এ অটুট; শুধু import লাইন আপডেট করতে হবে।

*(ঐতিহাসিক `REF-1`/`REF-2`/`REF-3` মিলিয়ে `+14,051` লাইন — যার ~9,305 লাইন `fe3d1146`-এ pinned পুরোনো JSON — এগুলো replay করা হবে না।)*

## ৫. ইতিমধ্যে relocated alias/facade-এ অবশিষ্ট production caller

AST scan-এ (absolute `core.<mod>` + relative `level > 0`; `prod` = non-test, non-`scripts/`):

- **30 `sys.modules` alias-এর মধ্যে 27টিতে `prod = 0`** (তবে টেস্ট/dynamic string রেফারেন্স থাকায় এখনই ডিলিট নয়)। বাকি **3টিতে** live `prod` caller আছে:
  - `core.prompt_handler` (3): `core/agents/runtime/agent_chat_loop.py:46`, `core/llm/llm_gateway/__init__.py:50`, `core/llm/llm_gateway/completion.py:38`
  - `core.browser_session_manager` (1): `browser/live_cast.py:98` (`try/except`-এর ভেতরে guarded, কারণ `browser/` isolated image)
  - `core.effective_policy` (1): `core/tools/browser/session_manager.py:15`
- **#2304 re-export facade (4):** `exceptions`, `failure_fingerprint`, `request_context`-এ `prod = 0`; `core/release_info.py`-এ `prod = 2` (`core/api/routes/health_routes.py:377`, `infrastructure/hf-tiny-brain-space/app.py`)। **সতর্কতা:** `tests/ci/test_deploy_selfheal_wiring.py:73` সরাসরি `"from core.release_info import"` assert করে।
- **Pre-2297 entrypoint/facade:** `core/app.py` ও `core/worker.py` `retain` (deployment entrypoint)। `core/health_check.py` (3 prod), `core/immune_system.py` (3 prod), `core/rules_mutator.py` (1 prod), `core/logging_config.py` (0 AST prod, 3 `dyn_str`), `core/_monitoring_legacy.py` (0 AST prod, 1 `dyn_str`) — R4-এ lifecycle/retirement সিদ্ধান্ত।

*(সম্পূর্ণ 42টি relocation সারির তালিকা ও fan-in [`config/ci/reorg_2297_r1_reconciliation.json`](../../config/ci/reorg_2297_r1_reconciliation.json)-এর `already_relocated_map`-এ।)*

## ৬. Ownership, boundary guard ও disposition সারসংক্ষেপ

- **CODEOWNERS:** [`.github/CODEOWNERS`](../../.github/CODEOWNERS)-এ default owner `@SaifulHaqueNiloy`। উল্লেখযোগ্য finding: ফাইলটির explicit path rule-গুলো এখনও পুরোনো `backend/` path নির্দেশ করে (R6/R8-এ পর্যালোচনাযোগ্য; R1-এ অপরিবর্তিত)।
- **Boundary guard (`boundary_sanitization_guard.py --files`):** 42টি canonical ফাইলের মধ্যে **18টি flagged**:
  - Flagged relocated directory (6টি `#2297` + 1টি pre-2297): `core/errors/`, `core/deployment/`, `core/health/`, `core/knowledge/`, `core/policy/`, `core/routing/`, `tooling/` (এবং root target `core/ast_security_scanner.py`, `core/ip_blocklist_manager.py`)।
  - Clean directory: `core/agents/runtime/`, `core/database/`, `core/llm/`, `core/tools/browser/`, `core/monitoring/`।
  - *নীতি:* এগুলো `main`-এ tracked থাকলেও [`scripts/ci/boundary_sanitization_guard.py`](../../scripts/ci/boundary_sanitization_guard.py)-এর allowlist owner/security রিভিউ ছাড়া বাড়ানো যাবে না।

| Cluster / Surface | Phase | Owner role | Proposed target | Disposition | Approval state |
|---|---|---|---|---|---|
| Knowledge / indexing (6 ফাইল; `embeddings` 11 prod) | R3 | Knowledge; security | `core/knowledge/` | `canonicalize` | `HOLD` (owner + boundary) |
| Routing / orchestration (7 ফাইল; v1/v2 আলাদা) | R3 | Routing & orchestration | `core/routing/` | `canonicalize` | `HOLD` (owner + boundary) |
| Security / MCP (13 ফাইল; `secret_utils` 14 prod) | R3 | Security & MCP | `core/security/`, `core/mcp/` | `defer` | `HOLD` (security review) |
| Shared runtime primitives (`config` **231** prod, `degraded_mode` 18, `http_client` 13) | R4 | Core platform | root facade retain | `retain` | `HOLD` (R4 audit) |
| Boot / lifecycle entrypoints (`main`, `app`, `worker`, `worker_service`) | R4/R5 | Core runtime & deploy | root retain | `retain` | `not_approved` |
| 4 runtimes (`core/`, `gateway/`, `browser/`, `infrastructure/mcp-control-plane/`) | R5 | সংশ্লিষ্ট service; security | `services/*` (ঐচ্ছিক) | `defer` | `not_approved` |
| Contracts (`api-schemas/`, 26 ফাইল) | R2 | Producers & consumers | retain / `packages/contracts/` | `retain` | `not_approved` |
| Tooling / CI / config (`scripts/`, `config/`, `.github/`) | R6 | CI / ops / governance | `.github/` root; `tooling/*` ঐচ্ছিক | `defer` | `not_approved` |

*(14টি generated artifact-এর `source_of_truth`, generator ও owner JSON-এর `generated_artifacts_inventory`-এ।)*

## ৭. Baseline checks (`main@4e8e62d`) ও সীমাবদ্ধতা

- **পরিবেশ:** Python `3.11.2` (repo `.python-version` = `3.12`), Docker **অনুপস্থিত**, অস্থায়ী `/tmp/r1-venv`-এ শুধু `pytest 9.2.0` ও `PyYAML` (app lock dependencies নেই — **পূর্ণ CI-সমতুল্য নয়**)।
- **GitHub Actions (`4e8e62d`):** 40 check-run → 13 `success`, **1 `failure`**, 26 `skipped`। ব্যর্থ job: `Tier 1: Scoped governance & contracts` (`152908043633`, step: fast-lane guard roster)।
- **Local PASS (13 কমান্ড):** `module_layout_guard --check` (flat 138, dup 125, sys.path 149), `import_namespace_guard --check` (502 file, 1,108 short-name, 191 swallowing try), `contract_parity_guard` (`--check` ও `--self-test` 3/3), `public_surface_guard`, `generate_agents_md --check`, `generate_mcp_policy --check` (`2afc53b349f85474`), `hoppscotch_parity_guard --check`, `sync_deployment_config --check`, `generate_label_policy --check`, `workflow_validity_guard --check`, `run_all_guards --fast --early only` (4/4), এবং `pytest --noconftest` (`tests/ci/test_reorg_ownership_manifest.py` + 3টি চুক্তি/লিংক টেস্ট → 17 passed; নতুন [`tests/ci/test_reorg_2297_r1_reconciliation.py`](../../tests/ci/test_reorg_2297_r1_reconciliation.py) সহ PR যাচাইয়ে চালানো হয়েছে)।
- **Honest SKIP (1):** `contract_codegen_guard --check` (`datamodel-codegen` PATH-এ নেই)।
- **Env-blocked (1):** `tests/ops/test_*relocation*.py` → 39 passed, 33 failed, 2 skipped, 1 collection error — সব ব্যর্থতাই `ModuleNotFoundError` (`pydantic`, `cryptography`, `fastapi`); `0 AssertionError`।
- **Pre-existing `main@4e8e62d` FAIL (3 — R1 scope-এর বাইরে, ফিক্স করা হয়নি):**
  1. `docs_link_integrity_guard.py --check`: [`docs/MASTER_SIMPLIFICATION_PLAN.md`](../MASTER_SIMPLIFICATION_PLAN.md) → `../core/brain/performance_aware_router.py` (missing-file)।
  2. `check_config_control_plane.py --check`: unclassified security-sensitive ENV refs `MCP_STEPUP_TELEGRAM_BOT_TOKEN`, `MCP_STEPUP_WHATSAPP_TOKEN` (`#2337` থেকে)।
  3. `line_budget_guard.py --self-test`: `infrastructure/mcp-control-plane/src/http_server.ts` 813L > 806L।

## ৮. Owner decision gate ও R1 Exit

- `DEC-1` (R3/R6): 7টি flagged relocated directory + 2 root target-এর boundary surface রিভিউ।
- `DEC-2` (R2): `api-schemas/` retain বনাম `packages/contracts/`, এবং `REM-1` / `REM-2` গ্রহণ বা বর্জন।
- `DEC-3` (R3): knowledge/indexing, routing/orchestration ও (security রিভিউ সাপেক্ষে) security/MCP-এর owner ও destination।
- `DEC-4` (R4): 30 `sys.modules` alias ও 9 non-entrypoint facade-এর support window/retirement নীতি।
- `DEC-5` (R5): `services/`-এ physical move (`HOLD` — owner approval + Docker/Render প্রমাণ ছাড়া নয়)।
- `DEC-6` (R1 cleanup): `REM-3` নেওয়ার পর 13টি absorbed/empty `agent/*2297*` branch মুছে ফেলার অনুমোদন।

**Rollback (R1):** `git revert` — কেবল docs, compact JSON ও একটি CI test যোগ/হালনাগাদ হয়েছে; কোনো runtime কোড, schema, baseline বা approval status বদলায়নি। (R2–R6 প্রতি-ব্যাচ rollback JSON-এর `per_batch_rollback`-এ।)

**R1 Exit status:** Current-tree reconciliation, 18-branch SHA pin, deduplicated diff, consumer inventory, baseline ও rollback **সম্পন্ন** (PR `#2340`, `eef8b703` হিসেবে `main`-এ merged)।

## ৯. Owner সিদ্ধান্ত রেকর্ড ও R2/`REM-3` প্রয়োগ (2026-12-15)

`main@eef8b7034e7a97c28c7a7027526a836c47c67209` (PR `#2339` `8014a27b` ও PR `#2340` `eef8b703` merge-এর পর)-এর ওপর owner-এর ছয়টি সিদ্ধান্ত রেকর্ড করা হয়েছে:

| ID | স্ট্যাটাস | সিদ্ধান্ত ও প্রয়োগ-সীমা |
| --- | --- | --- |
| `DEC-1` | `approved_for_r3_r6` | ৭টি flagged ডিরেক্টরি ও ২টি root টার্গেটের boundary surface রিভিউ ও ফিক্স R3/R6-এ। |
| `DEC-2` | `approved_for_r2` | `REM-1` (vendored `network-policy.json`, `pii-policy.json`) ও `REM-2` (`sync_url_policy_mirror.py`) **এই R2 PR-এ প্রয়োগ**। `api-schemas/` রুটেই থাকছে (`packages/contracts/` move অনুমোদিত নয়)। |
| `DEC-3` | `approved_for_r3` | knowledge/indexing, routing/orchestration ও security/MCP-এর owner/destination অনুমোদিত (আলাদা atomic R3 ব্যাচে; security/MCP-এর আগে security রিভিউ বাধ্যতামূলক)। |
| `DEC-4` | `approved_for_r4` | ৩০টি `sys.modules` alias ও ৯টি facade নির্দিষ্ট support window শেষে ধাপে ধাপে রিমুভ নীতি (`core.config`/`core.db`/ASGI entrypoint retain থাকবে)। |
| `DEC-5` | `hold` | Docker/Render প্রমাণ ছাড়া `services/`-এ physical move **HOLD**। |
| `DEC-6` | `approved_after_rem3_merge` | `REM-3` (`core/agents/runtime/agent_chat_loop.py:46` → `core.llm.prompt_utils`) **এই R2 PR-এ প্রয়োগ**; `main`-এ merge হওয়ার পর ১৩টি absorbed/empty `agent/*2297*` ব্রাঞ্চ মুছে ফেলা হবে। |

- **Baseline হালনাগাদ (`#2339`):** `check_config_control_plane.py --check` ও `line_budget_guard.py --self-test` উভয়ই এখন `PASS`। কেবল `docs_link_integrity_guard.py` (`docs/MASTER_SIMPLIFICATION_PLAN.md`) আগের মতোই pre-existing `FAIL`।
- **`AGENTS.md` Protocol 6:** `REM-2`-এর পৃথক `URL_POLICY_MIRROR_MAINTENANCE.md` তৈরি না করে রক্ষণাবেক্ষণ নির্দেশনা সরাসরি বিদ্যমান [`docs/architecture/MONOREPO_TRANSITION_2297.md`](../architecture/MONOREPO_TRANSITION_2297.md)-এ যোগ করা হয়েছে।
- **Branch cleanup (`DEC-6`):** `scripts/ci/cleanup_stale_branches.py`-এর `AGENT_PREFIXES`-এ `agent-` থাকলেও `agent/` নেই, এবং একক-ব্রাঞ্চ সেশন নিয়ম অনুযায়ী এই PR থেকে অন্য কোনো remote ব্রাঞ্চ push/delete করা হয়নি। `REM-3` merge হলে ১৩টি পিন-করা SHA যাচাই করে ব্রাঞ্চগুলো মুছতে হবে।

## ১০. PR `#2341` মার্জ, `DEC-6` ক্লিনআপ, `DEC-4` উইন্ডো ও R3 Batch 1a (2026-12-15)

- **PR `#2341`:** `9b9757d748c3378d4e163dab4747d532732d4019` হিসেবে `main`-এ মার্জ (`REM-1`, `REM-2`, `REM-3` এবং `DEC-1..6` রেকর্ড সম্পন্ন)।
- **`DEC-6` সম্পন্ন:** অনুমোদিত ১৩টি absorbed/empty `agent/*2297*` ব্রাঞ্চ `origin` থেকে মুছে ফেলা হয়েছে (`git ls-remote` দিয়ে যাচাইকৃত)। অবশিষ্ট ৫টি ব্রাঞ্চ: ৩টি `historical_audit_reference_only` ও ২টি `REM-1`/`REM-2` ব্রাঞ্চ (`#2341`-এ absorbed; আলাদা অনুমোদন পেলে মোছা যাবে)।
- **`DEC-4` support window পিন:** **`30 দিন` (`2026-12-15` → `2027-01-14`) অথবা `2টি release cycle` (যেটি পরে হয়)** — এর আগে কোনো `sys.modules` alias বা facade মুছে ফেলা হবে না।
- **`DEC-1` (`core/knowledge/`):** বিদ্যমান সব ফাইল (8টি) ও নতুন সরানো ৩টি ফাইলে `boundary_sanitization_guard.py`-এর Layer-1/2 content স্ক্যানে `0 violations` পাওয়া যাওয়ায় [`scripts/ci/boundary_sanitization_guard.py`](../../scripts/ci/boundary_sanitization_guard.py)-এর `APPROVED_SUBTREES["core"]`-এ `"knowledge"` যোগ করা হয়েছে।
- **R3 Batch 1a (`cluster-knowledge-indexing` — অংশ ১/২):** `< 100,000` char PR diff সীমা (`rules.yml` / `#1766`) মানতে ব্যাচটি দুই ভাগে ভাগ করা হয়েছে:
  - **সরানো (৩টি, thin `sys.modules` alias সহ):** `core/code_indexer.py`, `core/markdown_indexer.py`, `core/context_synthesizer.py` → `core/knowledge/*.py`। সব ২টি production caller ও ২টি test caller canonical পথে হালনাগাদ। চুক্তি টেস্ট: [`tests/ops/test_knowledge_indexing_relocation.py`](../../tests/ops/test_knowledge_indexing_relocation.py)।
  - **পুনঃশ্রেণিবিন্যাস (সরানো হয়নি):** `core/memory_manager.py` হলো `FreeTierMemoryManager` (Render 512MB `psutil`/`gc` RAM গার্ড — knowledge/RAG মেমোরি নয়, `test_memory_ownership_1093.py:8`)। তাই এটিকে `core/knowledge/`-এ না সরিয়ে monitoring/health পর্যালোচনা বা R4-এর জন্য রাখা হয়েছে।
  - **R3 Batch 1b (পরবর্তী PR):** `core/unified_memory.py` ও `core/embeddings.py` (563L > 450L `new_code_budget_guard` সীমা; `_STOPWORDS` টেবিলটি আলাদা `core/knowledge/_embedding_stopwords.py`-এ ভাগ করে ও সংশ্লিষ্ট caller-সহ পরবর্তী ব্যাচে সরানো হবে)।

## ১১. PR `#2343` মার্জ ও R3 Batch 1b (2026-12-15)

- **PR `#2343`:** `c016890090265a87e90d48a89c576584b45cd4a4` (R3 Batch 1a মার্জ)।
- **R3 Batch 1b (`cluster-knowledge-indexing` সম্পন্ন):** `core/unified_memory.py` → `core/knowledge/unified_memory.py` (291L, `store_long_term_memory` → `_store_long_term_with_summary` ডেলিগেশন) এবং `core/embeddings.py` → `core/knowledge/embeddings.py` (393L) + `core/knowledge/_embedding_stopwords.py` (21L, 157 stopword, `embeddings._STOPWORDS` হিসেবে re-export)।
- **Alias ও Caller:** ৬-লাইনের `sys.modules` shim বহাল (`33 → 35`, `DEC-4` উইন্ডো পর্যন্ত)। ১৪ prod, ৭ test ও ৩ script/guard (`check_gateway_bypass.py:54` সহ) caller `core.knowledge.*`-এ হালনাগাদ; [`test_knowledge_indexing_relocation.py`](../../tests/ops/test_knowledge_indexing_relocation.py) সম্প্রসারিত। `core/memory_manager.py` ও `silent_errors_baseline.json` অপরিবর্তিত; ৫টি `DEC-6` অবশিষ্ট ব্রাঞ্চ অপরিবর্তিত।

## ১২. R3 Batch 2a — `core/routing/` (PR 1/7, base `70f56582`)

- **PR `#2345`:** `893b834a088bc2edd8a38aa10261010775b49e0f` (R3 Batch 1b মার্জ; `#2346` `70f56582`-এ পূর্বের similarity-lock ফিক্স)।
- **সরানো (৪টি, ৬-লাইনের `sys.modules` alias সহ, `35 → 39`):** `intent_router`, `intent_router_v2` (পৃথক শ্রেণি বহাল; ডুপ্লিকেশন এড়াতে `score_action_keywords` / `chat_fallback_action` / `select_best_action` শেয়ার), `ai_routing` (`parents[2]`/`parents[1]` আপেক্ষিক পাথ হালনাগাদ), `dag_planner` → `core/routing/`। সব caller (`gateway/service/compat/admin_platform.py:116` সহ) ও টেস্ট হালনাগাদ।
- **`DEC-1` (`core/routing/`):** `0` Layer-1/2 violation নিশ্চিত করে [`boundary_sanitization_guard.py`](../../scripts/ci/boundary_sanitization_guard.py)-এ `"routing"` যুক্ত। `bandit_sast_baseline.json` ও `silent_errors_baseline.json`-এ `core/ai_routing.py` → `core/routing/ai_routing.py` (1:1)। চুক্তি টেস্ট: [`test_routing_orchestration_relocation.py`](../../tests/ops/test_routing_orchestration_relocation.py)।

## ১৩. R3 Batch 2b — `core/routing/task_router.py` (PR 2/7, base `35f292e0`)

- **PR `#2348`:** `35f292e0ce055034c59dbc93a80529cd2ce798b4` (R3 Batch 2a মার্জ; `#2347` `5e287ff0`-এ deploy reconciliation ledger-এর ওপর রিবেস ও `intent_router_v2.py` `py/polynomial-redos` ফিক্সসহ)।
- **সরানো (১টি, ৬-লাইনের `sys.modules` alias সহ, `39 → 40`):** `core/task_router.py` → `core/routing/task_router.py` (৪৫০L সীমার মধ্যে রাখতে মডেল/ধ্রুবক `core/routing/_task_router_models.py`-এ বিভক্ত; পূর্বের lease-grant/verify ডুপ্লিকেশন `_grant_lease_locked` ও `_require_active_lease_locked`-এ একীভূত)। ৪টি prod (`mesh.py`, `mesh_tasks.py`, `github_webhook.py`, `mcp_server.py`) ও ৩টি test caller হালনাগাদ।
- **বেসলাইন/টেস্ট:** `scripts/ops/silent_errors_baseline.json`-এ `core/task_router.py:521` → `core/routing/task_router.py:369` (1:1); [`test_routing_orchestration_relocation.py`](../../tests/ops/test_routing_orchestration_relocation.py)-এ `task_router` যুক্ত।

## ১৪. R3 Batch 2c-i — `multi_platform_orchestrator` (PR 3a, base `1b22e3b0`)

- **PR `#2350`:** `1b22e3b06b26f70031ae288f2595c23cee1862b2` (R3 Batch 2b মার্জ)।
- **বিভাজন নোট:** `rules.yml`-এর `< 100,000` char diff সীমা কঠোরভাবে মানতে Batch 2c দুটি অংশে ভাগ করা হয়েছে — 2c-i (`multi_platform_orchestrator`) ও 2c-ii (`kaggle_orchestrator`)।
- **সরানো (১টি, ৬-লাইনের `sys.modules` alias সহ, `40 → 41`):** `core/multi_platform_orchestrator.py` → `core/routing/multi_platform_orchestrator.py` (ব্যাকট্র্যাকিং রেজেক্সের বদলে `O(n)` লিনিয়ার fenced-block স্ক্যানার — `py/polynomial-redos` প্রতিরোধ)। `web_ai_proxy.py` ও ৩টি test caller হালনাগাদ।
- **বেসলাইন/টেস্ট:** `bandit_sast_baseline.json` (`B404`/`B603`) ও `silent_errors_baseline.json` (`286,308 → 386,408`) 1:1 রিনেম; [`test_routing_orchestration_relocation.py`](../../tests/ops/test_routing_orchestration_relocation.py)-এ `multi_platform_orchestrator` ও লিনিয়ার পার্সার টেস্ট যুক্ত।

## ১৫. R3 Batch 2c-ii — `kaggle_orchestrator` (PR 3b, base `cbbc1fdc`)

- **PR `#2352`:** `cbbc1fdc6bb70cde51c43f86bdf763a0f5d33aff` (R3 Batch 2c-i মার্জ)।
- **সরানো (১টি, ৬-লাইনের `sys.modules` alias সহ, `41 → 42`; `cluster-routing-orchestration` ৭/৭ সম্পন্ন):** `core/kaggle_orchestrator.py` → `core/routing/kaggle_orchestrator.py` (dispatch failure লগ `status_code`/`type(e).__name__`-এ সীমিত) + `core/routing/_kaggle_kernel_template.py` (৩টি LoRA রেসিপি `_run_lora_finetune`-এ একীভূত, `404L → 315L`)। ২টি prod (`kaggle.py`, `worker_service.py`) ও ১টি test (`test_kaggle_orchestrator_dual_brain.py`) caller হালনাগাদ।
- **বেসলাইন/টেস্ট:** `bandit_sast_baseline.json` (`B107`) ও `env_registry.json` (`CALLBACK_TOKEN`) 1:1 রিনেম; [`test_routing_orchestration_relocation.py`](../../tests/ops/test_routing_orchestration_relocation.py)-এ `kaggle_orchestrator` ও `KERNEL_TEMPLATE` কম্পাইল টেস্ট যুক্ত।

## ১৬. R3 Batch 3a — `core/security/` (৪টি মডিউল, PR 4, base `60193b1e`)

- **PR `#2353`:** `60193b1eeff2d42e267fed331bd1a6732540555d` (R3 Batch 2c-ii মার্জ; `cluster-routing-orchestration` ৭/৭ সম্পন্ন)।
- **সরানো (৪টি, ৬-লাইনের `sys.modules` alias সহ, `42 → 46`):** `api_key_vault`, `ast_security_scanner`, `ip_blocklist_manager`, `upload_validator` → `core/security/` (ইতিমধ্যেই `APPROVED_SUBTREES["core"]`-এ অনুমোদিত; `DEC-1`-এর ২টি flagged root target নিষ্পন্ন)। `secret_utils`, `secret_policy`, `url_policy`, ও `firebase_auth` রুটেই রাখা (`core.security.__init__`-এর eager `fastapi`/`core.config` ইমপোর্টের কারণে)।
- **Caller/বেসলাইন/টেস্ট:** `core/immune_system.py`, `core/rules_mutator.py`, `gateway/service/compat/admin_platform.py:103` (`_core("core.security.api_key_vault")`), ৫টি `upload_validator` prod caller, ও ৫টি test caller হালনাগাদ; `scripts/ci/provider_key_inventory.json` 1:1 রিনেম; নতুন চুক্তি টেস্ট [`test_security_mcp_relocation.py`](../../tests/ops/test_security_mcp_relocation.py)।

## ১৭. R3 Batch 3b-i — `core/mcp_runtime/` (`mcp_allowlist`, `mcp_audit`, `mcp_client`, PR 5, base `0d1794ab`)

- **PR `#2355`:** `0d1794ab19434241378ed79efe06ec04eb1f8493` (R3 Batch 3a মার্জ)।
- **নামকরণ (`core/mcp_runtime/`):** `core/Dockerfile` `WORKDIR=/app` `core/`-এ সেট করায় `core/mcp/` তৈরি করলে PyPI `mcp==1.30.0` প্যাকেজ শ্যাডো হতো — তাই `core/mcp_runtime/` ব্যবহার করা হয়েছে (`test_security_mcp_relocation.py`-এ গার্ডেড)।
- **সরানো (৩টি, ৬-লাইনের `sys.modules` alias সহ, `46 → 49`):** `mcp_allowlist` (`102L`), `mcp_audit` (`audit_tool_call` এখন `MCPAuditEntry(*args, **kwargs)`-এ ডেলিগেট করে, পূর্বের ১৪-প্যারামিটার ডুপ্লিকেশন অপসারিত; `core.database.supabase_client` পূর্ণ পাথ), ও `mcp_client` (`229L`, Streamable HTTP fallback লগ `type(exc).__name__`-এ সীমিত; `../../infrastructure/mcp-control-plane/src/index.ts` পাথ অক্ষুণ্ণ)।
- **নিরাপত্তা/বেসলাইন/টেস্ট:** `boundary_sanitization_guard.py`-এ `"mcp_runtime"` যুক্ত (`0` Layer-1/2 violation); `tiny_brain_pr_guard.py`-এর `AGENT_PATHS`-এ `"core/mcp_runtime/mcp_allowlist.py"` যুক্ত (পূর্বের `core/mcp_allowlist.py`-ও বহাল); `env_registry.json` (`9`টি এন্ট্রি) 1:1 রিনেম; `import_namespaces_baseline.json` নিচে র‍্যাচেট (`database: 123 → 121`, `swallowed: 191 → 189`)। ১০টি prod ও ৬টি test caller হালনাগাদ।

## ১৮. R3 Batch 3b-ii — `mcp_policy` ও `mcp_policy_schema_generated` (PR 6, base `0a071078`)

- **PR `#2356`:** `0a0710789fe5dcb36b1a17fe66e97c815da76e64` (R3 Batch 3b-i মার্জ)। **গুরুত্বপূর্ণ CI পর্যবেক্ষণ:** `PR Checks (Tier 1)`-এ `Enforce Semgrep invariants` ধাপটি পূর্ব-বিদ্যমান `core/skill_manager.py:173`-এর `exec(...)` (`supremeai-no-raw-eval`) ধরে ব্যর্থ হয় (১-লাইন import বদলানোয় ফাইলটি স্ক্যান হয়েছিল); তবে `.github/workflows/ci-pr.yml:485`-এ `auto-merge` জবের `if: !cancelled()` এবং `main`-এ `required_status_checks.checks: []` থাকায় `tests`/`codeql`/`edge-gateway` চলার আগেই PR `#2356` auto-merge হয়ে যায়। এই CI নিরাপত্তা-ফাঁক মালিকের কাছে আলাদাভাবে রিপোর্ট করা হয়েছে এবং `0a071078`-এর ওপর PR 6-এ পূর্ণ Tier 1/2/CodeQL পুনরায় চালানো হচ্ছে।
- **সরানো (২টি, ৬-লাইনের `sys.modules` alias সহ, `49 → 51`; `cluster-security-mcp` ৯/৯ অনুমোদিত মডিউল সম্পন্ন; R3-এর মোট ২১/২১ (knowledge ৫ + routing ৭ + security/MCP ৯) অনুমোদিত রিলোকেশন সম্পন্ন):** `mcp_policy` (পূর্বের ডুপ্লিকেট ৬৩-এন্ট্রি `TOOL_PROVIDER_ACTION` ডিক্ট সরিয়ে সরাসরি `mcp_policy_schema_generated.TOOL_PROVIDER_ACTION` SSoT থেকে নেওয়া হয়েছে) ও `mcp_policy_schema_generated` → `core/mcp_runtime/`।
- **জেনারেটর/প্যারিটি/ওয়ার্কফ্লো:** `scripts/ci/generate_mcp_policy.py` (`PY_OUT`), `scripts/ci/check_mcp_policy_parity.py`, `.github/workflows/ci-pr.yml` ও `.github/workflows/unified-pipeline.yml` (উভয় `tower` `paths-filter`-এ পুরনো shim ও নতুন `core/mcp_runtime/` পাথ উভয়ই রাখা)। ৪টি prod (`agent_tool_policy`, `memory/mcp_server`, `tool_loop`, `tools/mcp/mcp_server`) ও ৫টি test caller হালনাগাদ; [`test_security_mcp_relocation.py`](../../tests/ops/test_security_mcp_relocation.py)-এ `mcp_policy` + `mcp_policy_schema_generated` alias ও `TOOL_PROVIDER_ACTION` প্যারিটি যোগ।

## ১৯. R4–R8 ক্লোজআউট — অবশিষ্ট caller, `DEC-1` সম্পূর্ণতা ও চুক্তি টেস্ট (PR 7/8, চূড়ান্ত, base `be1f7383`)

- **PR `#2358`:** `be1f7383dcd76eac82494e3744d24f7cb8fb7c44` (R3 Batch 3b-ii মার্জ; **R3-এর ২১/২১ অনুমোদিত রিলোকেশন সম্পন্ন**)। **স্বচ্ছ CI নোট:** `#2358`-এ সব গার্ড, Semgrep ও Critical Security Suite পাস করে; তবে `.github/workflows/ci-pr.yml` স্পর্শ করায় `Verify Python runtime lock coverage (without upgrades)` ধাপটি চালু হয় এবং অসম্পর্কিত `#2357` (`99d38bb`)-এ `gateway/requirements.txt` ছাড়া `gateway/requirements.lock`-এ `sqlglot==27.29.0` যোগ করায় ব্যর্থ হয়। পূর্বোক্ত `ci-pr.yml:485` (`if: !cancelled()`) + ফাঁকা `required_status_checks.checks`-এর কারণে `tests`/`codeql`/`edge-gateway` ছাড়াই এটি auto-merge হয়। এই চূড়ান্ত PR-টি `.github/workflows/` বা `core/skill_manager.py` স্পর্শ করে না, তাই `be1f7383`-এর ওপর পূর্ণ Tier 1 + Tier 2 + CodeQL + Edge-Gateway চলবে।
- **R4 (সামঞ্জস্যতা ও অবশিষ্ট caller):** `DEC-4` সাপোর্ট উইন্ডোর (`2026-12-15` → `2027-01-14` বা ২ রিলিজ সাইকেল) ভেতরে **০টি** shim মুছে ফেলা হয়েছে। অবশিষ্ট ১২টি প্রোডাকশন/অপস caller (`browser/live_cast.py`, `core/llm/llm_gateway/{__init__,completion}.py`, `core/tools/browser/session_manager.py`, `core/agents/internet_monitor_agent.py`, `core/api/routes/admin_dashboard/endpoints_health.py`, `core/tools/social/telegram_bot/admin_handlers.py`, `scripts/ops/supreme_ops.py`, `core/autonoguard_engine.py`, `core/orchestration/swarm_agent_roles.py`, `core/self_evolution/self_evolution_agent.py`, `core/security/protection/honeypot.py`) ক্যাননিকাল পাথে হালনাগাদ করা হয়েছে (এখন ৫১টি `sys.modules` alias-এই **`0`টি** prod importer; `core/release_info.py`-এর ২টি caller ইচ্ছাকৃতভাবে পিনড)।
- **R5 (রানটাইম — `DEC-5` HOLD):** `services/` তৈরি করা হয়নি (Docker/Render প্রমাণ ছাড়া HOLD)। ৪টি রানটাইমের (`core`, `gateway`, `browser`, `mcp-tower`) ম্যাট্রিক্স ও অফলাইন পাথ-চুক্তি [`test_reorg_2297_r4_r6_contracts.py`](../../tests/ops/test_reorg_2297_r4_r6_contracts.py)-এ পিন করা হয়েছে।
- **R6 (`DEC-1` সম্পূর্ণতা ও টুলিং অডিট):** অবশিষ্ট ৫টি ফ্ল্যাগড ডিরেক্টরি (`core/deployment/`, `core/errors/`, `core/health/`, `core/policy/`, `tooling/` — মোট ২৬টি ফাইল) আগে স্ক্যান করে **`0`টি** Layer-1/2 violation নিশ্চিত করে [`boundary_sanitization_guard.py`](../../scripts/ci/boundary_sanitization_guard.py)-এ যোগ করা হয়েছে (`DEC-1` → `completed_r3_r6`)। `scripts/` (`87`টি executable, `5`টি scheduled workflow) সরানো `not_approved`; `.github/` রুটেই বহাল। `tests/test_tiny_brain_guard.py`-এ `"core/mcp_runtime/mcp_allowlist.py"` যুক্ত।
- **R8 (ক্লোজআউট ও ডক):** [`core/README.md`](../../core/README.md), [`MONOREPO_TRANSITION_2297.md`](../architecture/MONOREPO_TRANSITION_2297.md), [`reorg_2297_r1_reconciliation.json`](../../config/ci/reorg_2297_r1_reconciliation.json) (`phase: "R8"`, `status: "r1_r8_complete_with_scoped_holds"`), ও [`test_reorg_2297_r1_reconciliation.py`](../../tests/ci/test_reorg_2297_r1_reconciliation.py) চূড়ান্ত অবস্থায় হালনাগাদ। স্যান্ডবক্সে MCP Tower টুল নেই (শুধু `git`, `gh`, `supabase`)।
