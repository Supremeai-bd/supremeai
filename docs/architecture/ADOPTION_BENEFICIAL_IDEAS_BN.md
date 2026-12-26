# Beneficial Ideas Implementation — DeepSeek Harness Audit থেকে SupremeAI-এ

> উৎস: `uploads/`-এর ৩টি audit report (top harnesses comparison, SupremeAI vs DeepSeek,
> DeepSeek adoption report)। নীতি অনুযায়ী **আইডিয়া নেওয়া হয়েছে, কোড কপি করা হয়নি** —
> সব বাস্তবায়ন এই repo-র নিজের Python/FastAPI আকৃতিতে, stdlib-only, flag default OFF।
> Cordis/`dsh` dependency, claude-code copy — ইচ্ছাকৃতভাবে **নেওয়া হয়নি** (YAGNI/license)।
>
> স্থানীয় প্রমাণ: adoption suite **140/140 PASS** (`PYTHONPATH=apps:apps/core python3 -m unittest discover -s tests -p 'test_adoption_*.py'`),
> existing compaction/chat-loop/tool-loop test **41 PASS** (pytest), ruff clean (নতুন+সংশোধিত ফাইলে)।

## Slice অনুযায়ী যা যোগ হলো (একটা করে implement → test → verify)

| Slice | Canonical path | Flag (default OFF) | Wiring অবস্থা |
|---|---|---|---|
| 1. Context engine | `core/knowledge/context_compaction.py` (spill, pruner, hard-budget compaction, image-offload, image caps), `spill_stores.py` (File + Upstash Redis REST), `compaction_summarizer.py` (LLM + extractive fallback) | `SUPREMEAI_CONTEXT_ENGINE_ENABLED` | ✅ **Wired**: `agent_chat_loop._observation_for_history` — flag ON হলে বড় observation spill হয়ে locator যাবে, OFF হলে আগের `_truncate` হুবহু |
| 2. LoopGuard + Hooks | `core/agents/runtime/loop_guard.py` (repeat reminder/block + timeout), `hooks.py` (tool_pre modify/block, tool_post observe) | `SUPREMEAI_LOOP_GUARD_ENABLED`, `SUPREMEAI_HOOKS_ENABLED` | ✅ **Wired (guard)**: `tool_loop` গেটের পরে — blocked হলে `status=loop_guard_blocked`, timeout হলে `status=timeout`, reminder result-এ যায়। Hooks registry প্রস্তুত; registration source (settings) এলে tool_loop-এ বসবে |
| 3. Lazy skills catalog | `core/agents/skill_catalog.py` (+ `from_manifest_dicts` adapter — আসল `SkillManifest` dict shape থেকে) | `SUPREMEAI_SKILL_CATALOG_ENABLED` | Library ready; system-prompt glue (`skill_librarian`) PR-এ |
| 4. Capability seam + SSOT + credentials | `core/policy/capability_seam.py`, `ssot_provider.py` (store অচল হলে **fail-closed deny**), `profiles.py`; `core/security/write_only_vault.py` (write-only masked, `.env` isolation), `env_vault.py` (Infisical env pattern) | `SUPREMEAI_CAPABILITY_SEAM_ENABLED`, `SUPREMEAI_CREDENTIAL_SEAM_ENABLED`, `SUPREMEAI_PROFILES_ENABLED` | Library ready; Tower TS seam একই Definition/Provider/Consumer ধাঁচে (`infra/mcp-control-plane` TS source-এ, `dist/`-এ নয়) |
| 5. Session events | `core/session_events/event_log.py` (append-only, replay, fork, search, checkpoint), `sqlite_store.py`; `core/models/agent_session_event.py` + migration `infra/supabase/migrations/20261227000000_agent_session_events.sql` | `SUPREMEAI_SESSION_EVENTS_ENABLED` | Library + DB schema ready; orchestrator dual-write PR-এ |
| 6. LLM retry/failover + recipes | `core/llm/llm_gateway/retry_failover.py` (TokenMeter, retry ≤5 backoff, fallback chain), `core/skills/recipes.py` (YAML/JSON) | `SUPREMEAI_LLM_FAILOVER_ENABLED`, `SUPREMEAI_RECIPES_ENABLED` | Library ready; gateway `complete_fn` seam-এ বসবে |
| 7. Subagents + Plan→Approve + Jobs | `core/orchestration/subagent_tree.py`, `plan_act.py`, `core/jobs/runtime.py` | `SUPREMEAI_SUBAGENTS_ENABLED`, `SUPREMEAI_PLAN_ACT_ENABLED`, `SUPREMEAI_JOBS_ENABLED` | Library ready |
| 8. Telemetry/schema/attachments | `core/observability/telemetry_redaction.py` (consent→redact→transport), `core/storage/schema_catalog.py`, `attachments.py` (sha256, integrity) | `SUPREMEAI_TELEMETRY_ENABLED`, `SUPREMEAI_SCHEMA_CATALOG_ENABLED`, `SUPREMEAI_ATTACHMENTS_ENABLED` | Library ready |
| 9. Tiered sandbox + TS map + workspace context | `core/sandbox/runner.py`, `providers.py` (Local + Bwrap; bwrap না থাকলে loud failure), `core/evaluation/ts_repo_map.py`, `core/knowledge/workspace_context.py` | `SUPREMEAI_SANDBOX_RUNNER_ENABLED` ইত্যাদি | Library ready; existing async `SandboxProvider` registry-এর পাশে tiered স্তর |
| 10. Phase 0 + corpus | `core/evaluation/repo_map.py`, `gap_baseline.py`, `session_corpus.py`; standalone `ops/ci/adoption_ast_tools.py` | `SUPREMEAI_REPO_MAP_ENABLED` ইত্যাদি | Ops script চলমান প্রমাণিত (knowledge dir-এ graph 129 nodes)। CI artifact step (`.github`, protected) বাকি |

সাথে ৪টি flat alias (`core/context_compaction.py`, `core/loop_guard.py`, `core/skill_catalog.py`,
`core/capability_seam.py`) — repo-র thin-alias pattern অনুযায়ী।

## Flag চালু করার ক্রম (প্রস্তাবিত PR স্লাইস)

1. **PR-1 Phase 0:** `ops/ci/adoption_ast_tools.py` fallback + CI-তে existing
   `sync_graph_to_memory.py` / `architecture_gap_guardian.py` artifact step।
2. **PR-2:** LoopGuard (already wired, flag flip) + spill (already wired, flag flip)।
3. **PR-3:** Skill catalog glue + compaction summarizer gateway-তে + image caps gateway-তে।
4. **PR-4:** Capability seam + SSOT provider + session events (migration সহ) + corpus CI।
5. **PR-5:** Sandbox providers + subagents/jobs/telemetry/schema/attachments/profiles।

## সৎ সীমাবদ্ধতা

- Redis spill live credential দিয়ে যাচাই হয়নি (fake transport-এ command/auth যাচাই)।
- Bwrap live confinement হয়নি (argv তৈরি পর্যন্ত) — provider bwrap না থাকলে loud fail করে, silent fallback নয়।
- Session-event Postgres store একই interface-এ পরে; এখন SQLite/File/JSONL store প্রমাণিত।
- TS repo map regex-ভিত্তিক; tree-sitter provider একই interface-এ বসবে।
- Hooks-এর registration source ও gateway image-cap wiring পরের PR-এ (শুধু library প্রস্তুত)।
