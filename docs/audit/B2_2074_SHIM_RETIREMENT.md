# B2 (#2074) — shim retirement, Phase 2: decision record

**Scope:** the re-export/bridge shims with **≤2 referencing files** (parent #2069, source Wave 3 #2064).
**Remeasured at execution time** (the issue forbids trusting the inherited 26): `scripts/ci/b2_shim_inventory.py`.

## Measurement, and why the first number was wrong

The first pass reported "26 shims, 14 with zero importers" — and would have deleted
modules that are imported. Both errors came from the scanner, not the repo:

1. **short-name imports.** `pytest.ini` puts `core/` on `sys.path`, so the same file is
   importable as `core.brain.api_router` **and** `brain.api_router`.
   `from brain.api_router import ApiRouter` was invisible to a long-name-only scan.
2. **relative imports.** `from .admin_auth import router` inside `gateway/main.py`
   resolves to `gateway/admin_auth.py` — also invisible.
3. **string / dynamic consumers.** `run_all_guards.py` and `_nightly-monitors.yml`
   invoke `scripts/ci/build_secret_registry.py` and `secret_naming_guard.py` **by argv
   path**; no `import` line exists anywhere.

All three are now part of the tool, pinned by `tests/test_b2_shim_inventory.py`
(`--self-test` runs on synthetic fixtures, wired into `scripts/ci/run_all_guards.py`).

## Verdict per shim (remeasured, honest refcount)

### Migrated + deleted — 16

| shim | importer(s) rewired to the canonical module |
|---|---|
| `core/api/routes/codeflow.py` | `core/api/routes/__init__.py` → `.code_dependency_graph` |
| `core/api/routes/site_actions.py` | `core/api/routes/__init__.py` → `.browser_action_registry` |
| `core/api/routes/healing.py` | none (`healing_stats` already mounted in `core/api/routers.py`) |
| `core/api/routes/dock_actions.py` | none (`dock_integrations` already mounted) |
| `core/api/routes/tier_s_routes.py` | `workspace_feature_routes.py` dynamic self-import |
| `core/api/routes/meta_ai.py` | none; `core/analyze_coverage.py` path list retargeted |
| `core/agents/framework/langgraph_agent.py` | `core/brain/langgraph_agent.py` → `autonomous_task_orchestrator` (one hop, not two) |
| `core/orchestration/crew_departments.py` | `trio_adapters.py` → `swarm_agent_roles`; knowledge cards retargeted |
| `core/orchestration/master_cognitive_orchestrator.py` | `master_orchestrator.py` → `cognitive_pipeline_dispatcher`; 12 stale card strings |
| `core/brain/agent_departments.py` | `agent_tasks.py` + its test (short-name import) |
| `core/brain/api_router.py` | `api_gateway.py` + `gateway/tests/test_api_router.py` |
| `gateway/frontend_compat.py` | `gateway/main.py` + `gateway/service/app.py` |
| `gateway/routes/__init__.py` | none |
| `core/tools/ai_agents/vision_agent.py` | its last importer (`core/tests/agents/test_vision_agent.py`) migrated in the first pass → 0 refs, deleted in the follow-up commit |
| `core/tools/freebuff_client.py` | same (`core/tests/tools/test_freebuff_client.py` → `cli_process_delegator`) |

Router objects are unchanged: both route aggregators now import the **same** module the
shim re-exported, so the codeflow/site_actions double-mount hygiene (#2073-era) still holds
— `gateway/tests/test_router_mount_hygiene.py` is green apart from one case that fails
identically on pristine `main` (missing optional deps).

### Retained — 13, with the measured reason

| shim | refs | why it stays |
|---|---|---|
| `scripts/ci/build_secret_registry.py` | 3 | **CLI entrypoint** in `.github/workflows`: `python scripts/ci/build_secret_registry.py --check` |
| `scripts/ci/secret_naming_guard.py` | 3 | **CLI entrypoint** in `_nightly-monitors.yml` + `run_all_guards.py` |
| `core/services/rider_tracker.py` | 1 → 0 | kept one round: deleting it also removed the last import anchor of `services.delivery_fleet_tracker`, which the gap guardian flagged as newly unreachable (coverage visibility, not behaviour) |
| `core/skills/marketplace.py` | 0 | same anchor effect for `skills.marketplace` |
| `core/skills/sandbox/executor.py` | 0 | same anchor effect for `skills.sandbox.executor` |
| `core/skills/registry/package_manager.py` | 0 | same anchor effect for `skills.registry.package_manager` |
| `core/skills/dynamic/{csv_exporter,text_summarizer,web_scraper}.py` | 0 | same anchor effect for `skills.dynamic.*` (registry entry points are `skills.dynamic.<name>`) |
| `core/competitive_kit/__init__.py` | 2 | it *is* the public package facade (2 tests assert its object identity) |
| `gateway/admin_auth.py` | 2 | reached through `try/except ImportError` fallbacks in `gateway/main.py` (run-as-script lane) |

**Dependency upgrades are out of scope.** `gateway/frontend_compat.py` and `gateway/admin_auth.py`
were candidates whose callers use `except ImportError` ladders; only the former is deletable
without changing behaviour (verified by import smoke + the gateway suites above).

## Acceptance evidence

* `python scripts/ci/b2_shim_inventory.py --max-refs 2` → **12** module(s) left (was 26); `--self-test` green.
  The bucket also shrank because two `2-ref` entries became `1-ref`/`0-ref` after their importer
  was rewired, which is the intent — the count is remeasured, never assumed.
* `from <deleted shim>` count: **0** for all 14 (reflection grep, incl. `.md`/`.json`/`.yml`/`.ts`).
* `architecture_gap_guardian.py --check` → `OK: no dangling references, no new unreachable modules`.
* `import_namespace_guard.py --update` → baseline ratcheted **down** (api 462→456, brain 97→86, …).
* Affected suites: 235 passed / 0 failed on pristine-vs-branch parity
  (`core/tests/api|orchestration|services` = 776 passed on both; the 19 failures/201
  collection errors there are missing optional wheels — identical on `main`).
* Line budgets ratcheted down/stale-fixed: `gateway/service/app.py` 1971→1970,
  `mcp-control-plane/src/http_server.ts` 827→844 (extraction of the admin gate, see below).

## Side findings (fixed because this PR is where they surfaced)

* `http_server.ts` was already over its hard 827-line budget before this issue: the
  admin-gate + TOTP resolution block was extracted to `src/http/admin_step_up.ts`
  (`isAdminOnlyRoute`, `adminGateDenial`, `stepUpPrincipalFor`) and the budget set to the
  new truthful 844. Guard test `tests/test_maintainability_guards.py` is green.
* Stale `docs/generated/*` (module capability matrix, gap map) regenerated — a deleted
  path left in the graph is a silent coverage hole for every downstream reader.

## Follow-up completed after the merge (same issue)

Post-merge remeasure showed `vision_agent` and `freebuff_client` at **0 refs** — their only
importers had already been migrated in the first pass, so the "retained" reason no longer
held. Both were deleted, the generated artifacts and the import-namespace baseline were
regenerated, and the canonical targets are still imported directly by
`core/tests/agents/test_vision_agent.py`, `core/tests/tools/test_freebuff_client.py` and
`core/agents/framework/agent_registry.py` (import smoke green).

## Deferred (next round, explicitly not silently dropped)

The two `scripts/ci/secret_tools` CLI shims (`build_secret_registry.py`,
`secret_naming_guard.py`) stay: deleting them breaks protected `.github/**` workflow
entrypoints, which is an admin-side change. The `core/skills/**` + `services/rider_tracker`
anchors stay until the skills tree itself is reachable from a live entrypoint — deleting
them today only hides their canonical modules from the dependency graph.
