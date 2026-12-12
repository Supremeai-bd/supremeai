# Ownership table — writer-conflict invariants (#2077)

**Purpose:** one place that answers *who owns each decision, who may call it, and what is
only low-level I/O* — so two writers can never silently fight over the same state.
**Structure:** decision-domain owner · allowed orchestration callers · low-level I/O are
kept apart on purpose (this is NOT a flat list of every label-touching file).

This doc is **parsed by** `tests/ci/test_writer_conflict_invariants.py` (C3, #2077).
Backticked paths are machine-read: `- owner: \`path\`` and `- \`path\`` bullets inside a
section. Every path listed here must exist on disk; every file the suite detects as a
writer/importer must be classified here. Scan date: 2026-12-10 (`origin/main@210d172`).

---

## 1. Rank ordering

- **Decision:** queue rank = position in the ordered PR list (1..N), synced as
  `queue:rank-<N>` labels; rank-1 lands, others wait — semantics documented in
  `config/pr_pipeline_queue.yaml`.
- **Owner (decision + label sync):** `scripts/ci/sync_pr_queue_labels.py`
  (single writer since C1 #2075: push-hold `no-pr` removal and rank-label sync live here).
- **Allowed orchestration callers:**
  - `scripts/ci/pr_queue_consolidation.py`
  - `scripts/ci/pr_recovery_gate.py`
  - `scripts/ci/bounded_pr_recovery.py`
  - `scripts/ci/owner_approval.py`
  - `scripts/ci/ai_value_hold.py`
  - `.github/workflows/pr-queue-controller.yml`
  - `.github/workflows/pr-queue-events.yml` (labeled wake / base retarget relay)
  - `.github/workflows/unified-pipeline.yml`
- **Low-level I/O:** `scripts/ci/label_github_io.py` (raw GitHub label calls).

## 2. Label set

- **Decision (what labels exist / mean):** `config/labels.yml` (SSOT) →
  `scripts/ci/generate_label_policy.py` → `infrastructure/mcp-control-plane/sidecars/issue_label_policy.json`.
- **Owner (enforcement):** `scripts/ci/label_invariant_guard.py` (reuse — C3 adds **no**
  second registry).
- **Low-level I/O:** `scripts/ci/label_github_io.py`.
- **Workflow-side single writer (#2110):** `scripts/ci/apply_label.py` — the only path
  a `.github/workflows/*.yml` step may use to add/remove/ensure a label; idempotent
  (404 on remove = success), fail-closed (403/5xx = red), and never `|| true`. The
  invariant `tests/ci/test_writer_conflict_invariants.py::
  test_workflows_never_mutate_labels_inline` keeps inline raw label API calls at zero.
  Measured cost of the old bypass (PR #2143): a 403 on `hold:owner-review` removal was
  swallowed by `|| true`, the label stayed, and the resulting mis-state surfaced as
  `hold:ci-failed` on the PR — a label bug wearing a "CI failed" name.
- **Allowed orchestration callers** (detected label writers, classified by subsystem):

  Queue / PR lifecycle:
  - `scripts/ci/sync_pr_queue_labels.py`
  - `scripts/ci/pr_queue_consolidation.py`
  - `scripts/ci/owner_approval.py`
  - `scripts/ci/pr_recovery_gate.py`
  - `scripts/ci/bounded_pr_recovery.py`
  - `scripts/ci/issue_queue_manager.py`
  - `scripts/ci/apply_cross_repo_patch.py`
  - `scripts/ci/mark_branch_state.py`
  - `scripts/ci/mirror_parent_linker.py`
  - `scripts/ci/tracker_freshness.py`
  - `scripts/ci/create_group_issue.py`

  Constitution gates (`.github`):
  - `.github/scripts/constitution/report_gate_outcome.py`
  - `.github/scripts/constitution/auto_close_on_failure.py`
  - `.github/scripts/constitution/template_gate.py`
  - `.github/workflows/unified-pipeline.yml`
  - `.github/workflows/_nightly-hygiene.yml`

  Control plane (mcp sidecars / tools):
  - `infrastructure/mcp-control-plane/sidecars/issue_lifecycle.py`
  - `infrastructure/mcp-control-plane/sidecars/release_stale_holds.py`
  - `infrastructure/mcp-control-plane/src/tools/integrations.tools.ts`

  Issue agents:
  - `scripts/agents/gh_label_ensure.py`

- **Detected by the writer-pattern scan but explicitly NOT live writers** (guards /
  policy prose — classified so the invariant stays honest):
  - `scripts/ci/label_read_completeness_guard.py` (reads workflow text; its own
    `--add-label` strings are fixtures/detection patterns)
  - `scripts/ci/label_usage_audit.py` (classifier over label names, no mutations)
  - `.github/constitution/rules.yml` (policy prose mentioning label mechanics)

## 3. Approval jurisdiction — the three ledgers

Each subsection: owner (decision surface) · jurisdiction · low-level I/O · allowed
callers (production import scan; tests excluded). The suite asserts this mapping
**matches imports** both ways (no unlisted importer, owner really imports its ledger).

### `core/models/pending_tasks.py` — queued worker-job approvals

- **Owner (decision surface):** `core/api/routes/approval_manager.py`
- **Jurisdiction:** queued jobs (CODE_PUSH / VPN_SWITCH / …), 24h approval TTL,
  compare-and-set transitions, tenant binding (AUD-4 hardening in the module).
- **Low-level I/O:** self-contained SQLite inside the module (no separate store).
- **Allowed callers:**
  - `core/api/routes/approval_manager.py`
  - `core/api/routes/admin_dashboard/endpoints_command.py`
  - `core/circles/centers/admin_center.py`
  - `core/services/hitl/engine.py`

### `core/adaptive_engine/_store.py` — ecosystem storage helper

- **Owner (decision surface for approvals):** `core/adaptive_engine/approval_workflow.py`
- **Jurisdiction:** approval *decisions* inside adaptive_engine live in
  `approval_workflow.py`; `_store.py` itself is storage only (WAL SQLite helper,
  auto-create, column migration) — **not** a decision surface.
- **Low-level I/O:** `core/adaptive_engine/_store.py`
- **Allowed callers:**
  - `core/adaptive_engine/_store.py`
  - `core/adaptive_engine/approval_workflow.py`
  - `core/adaptive_engine/capability_registry.py`
  - `core/adaptive_engine/deployment_tracker.py`
  - `core/adaptive_engine/governance.py`
  - `core/adaptive_engine/health_model.py`
  - `core/adaptive_engine/learning_loop.py`
  - `core/adaptive_engine/resource_registry.py`
  - `core/adaptive_engine/source_governance.py`
  - `core/adaptive_engine/task_engine.py`
  - `core/connection_registry.py`
  - `core/ecosystem/standalone_admin.py`
  - `core/ecosystem/standalone_deps.py`
  - `core/ecosystem/standalone_public.py`
  - `core/ecosystem/standalone_app.py`
  - `core/ecosystem/users.py`

### `core/services/hitl/hitl_ledger.py` (package `core/services/hitl/`) — HITL approvals

- **Owner (decision surface):** `core/services/hitl/engine.py`
- **Jurisdiction:** human-in-the-loop approvals; audit trail is an append-only
  hash-chain ledger (Supabase → Firestore fallback).
- **Low-level I/O:** `core/services/hitl/hitl_ledger.py`
  (via `core/security/cryptographic_ledger.py`).
- **Allowed callers:**
  - `core/services/hitl/engine.py`
  - `core/services/hitl/dispatch.py`
  - `core/services/hitl/resume_token.py`
  - `core/services/hitl/hitl_ledger.py`
  - `core/api/routes/hitl_admin.py`
  - `core/self_evolution/auto_skill_creator.py`
  - `core/services/contacts/hitl_bridge.py`

## 4. Python version

- **Canonical:** `core/Dockerfile` (`FROM python:3.12-slim`).
- **CI single source:** `.python-version` (the only place a CI python version is
  written since C2 #2076).
- **Owner (enforcement):** `scripts/ci/runtime_version_guard.py`
  (missing `.python-version` → fail-closed; drift → red).
- **Allowed callers (read the source, never write a version):**
  - `.github/actions/python-setup/action.yml`
  - `.github/actions/setup-backend/action.yml`
  - `.github/actions/deep-audit/action.yml`
  - `.github/workflows/*.yml` (only via the `python-setup` composite or
    `python-version-file`; acceptance grep: no inline `python-version` literals)
- **TODO:** none — C2 merged; suite asserts the guard + acceptance grep stay green.

## 5. Env fallback chains

- **Registry:** `scripts/ci/env_registry.json` (canonical names + `is_alias` entries).
- **Scanner / findings:** `scripts/ops/wiring_atlas.py --check`
  (runs in `fast-gate`; surfaces alias/registry drift — suite reuses it, no new registry).
- **Asserted today:** registry self-consistency (every alias's `canonical` exists;
  non-alias entries are self-canonical) and `wiring_atlas --check` = zero critical/high.
- **TODO (would fail today — deliberately NOT asserted):** code-level chains
  `os.getenv("A") or os.getenv("B")` vs the registry. Scan 2026-12-10: **47** distinct
  chains; **36** have ≥1 member missing from `env_registry.json`
  (e.g. `DATABASE_URL`/`SUPABASE_DB_URL`, `ENCRYPTION_KEY`/`SUPREMEAI_CREDENTIAL_ENC_KEY`);
  **11** have both members registered but not alias-linked
  (e.g. `MCP_ADMIN_KEY`→`MCP_API_KEY`, `SUPABASE_SERVICE_ROLE_KEY`→`SUPABASE_ANON_KEY`);
  **0** are alias-consistent. Follow-up: teach the registry about semantic fallback
  pairs (or register the missing names), then promote this to a hard assertion.

---

## Suite contract

`tests/ci/test_writer_conflict_invariants.py` (fast-lane, `fast-gate`):

1. label writers (tight mutation-pattern scan) ⊆ classified paths above;
2. python version: `runtime_version_guard` green + workflow acceptance grep = 0;
3. ledger sections: production importers ⊆ listed callers, listed owner ∈ importers,
   every listed path exists;
4. env: registry self-consistency + `wiring_atlas --check` green + §5 TODO present.
