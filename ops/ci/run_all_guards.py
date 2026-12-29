#!/usr/bin/env python3
"""Run all CI guards in one pass (dispatcher; guards stay as separate modules)."""

from __future__ import annotations

import concurrent.futures
import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

GUARDS: list[list[str]] = [
    # Wiring integrity FIRST (#3316): every later roster entry is asserted to
    # reference a script that actually exists in the tree — wiring must not
    # outrun implementation (live instance 2026-10-30: #3268 wiring merged
    # while carrying PR #3257 still waited in the gate).
    ["python", "ops/ci/wiring_integrity_guard.py", "--self-test"],
    ["python", "ops/ci/wiring_integrity_guard.py", "--check"],
    ["python", "ops/ci/root_layout_guard.py"],
    # Phase 1 (#2371): প্রতিটি tracked path manifest zone-এ classify; নতুন
    # unclassified GROUP fail-close (dated shrink-only baseline, group-key ratchet)।
    ["python", "ops/ci/path_zone_inventory.py", "--side", "private", "--guard"],
    ["python", "ops/ci/boundary_sanitization_guard.py", "--self-test"],
    ["python", "ops/ci/cross_platform_invariant_guard.py", "--self-test"],
    ["python", "ops/ci/admin_sovereignty_guard.py", "--self-test"],
    ["python", "ops/ci/satellite_board_guard.py", "--self-test"],
    ["python", "ops/ci/deploy_preflight_guard.py", "--step1-syntax"],
    ["python", "ops/ci/deploy_preflight_guard.py", "--self-test"],
    ["python", "ops/ci/issue_template_guard.py", "--self-test"],
    ["python", "ops/ci/constitution_pointer_guard.py", "--self-test"],
    ["python", "ops/ci/constitution_pointer_guard.py"],
    # adoption Part 1 CLI (graph/baseline generator): self-test only in the
    # roster — the graph/gaps commands are on-demand tools, not merge gates;
    # the roster entry makes the module reachable + inventory-wired (PR #2860 fix).
    ["python", "ops/ci/adoption_ast_tools.py", "--self-test"],
    # adoption roadmap Phase 0: dead_env_report is a report tool (not a gate);
    # self-test roster entry keeps it inventory-wired + graph-reachable — the
    # full scan stays on-demand (it walks the whole tree).
    ["python", "ops/ci/dead_env_report.py", "--self-test"],
    # adoption roadmap: ruff debt ratchet — self-test in roster (fast/offline);
    # the live count --check runs on demand/CI-lane (version-drift documented).
    ["python", "ops/ci/ruff_ratchet.py", "--self-test"],
    # audit roadmap Phase 1.3 (2026-12-28): wildcard-import shrink-only ratchet —
    # নতুন `from x import *` fail-close; baseline config/wildcard_import_baseline.json।
    ["python", "ops/ci/wildcard_import_guard.py", "--self-test"],
    ["python", "ops/ci/wildcard_import_guard.py", "--check"],
    # audit roadmap P0-1 (2026-12-28): MCP release parity evidence is a report
    # tool (not a blocking gate); self-test roster entry keeps it graph-reachable.
    ["python", "ops/ops/mcp_release_parity_evidence.py", "--self-test"],
    # adoption roadmap tools: self-test roster entries keep them wired +
    # reachable; live runs (test selection / diff-coverage) are CI-lane calls.
    ["python", "ops/ci/select_tests.py", "--self-test"],
    ["python", "ops/ci/diff_coverage_gate.py", "--self-test"],
    # roadmap P0-P2 (2026-12-27): registry/ownership/graph/uptime/coverage/
    # brain-benchmark gates. registry+ownership run their real (fast) checks;
    # graph/uptime/coverage run --self-test in the roster (live runs are
    # artifact/nightly/manual lanes); brain benchmark runs its real --check
    # (golden suite eval is ~1s and deterministic).
    ["python", "ops/ci/render_registry_check.py"],
    ["python", "ops/ci/ownership_check.py"],
    ["python", "ops/ci/graph_refresh.py", "--self-test"],
    ["python", "ops/ci/graph_refresh.py", "--check"],
    ["python", "ops/ci/uptime_monitor.py", "--self-test"],
    ["python", "ops/ci/coverage_baseline.py", "--self-test"],
    ["python", "ops/ci/brain_benchmark.py", "--check"],
    ["python", "ops/ci/openapi_breaking_guard.py", "--check"],
    ["python", "ops/ci/security_gate.py", "--self-test"],
    ["python", "ops/ci/mcp_access_policy_guard.py", "--check"],
    ["python", "ops/ci/contract_fuzz_guard.py", "--self-test"],
    ["python", "ops/ci/boundary_contract_sentinel.py", "--self-test"],
    ["python", "ops/ci/fleet_contract_probe.py", "--self-test"],
    # open→core sync staleness guard (#2756): self-test only in the roster —
    # the live check reads two external commit planes and belongs to the
    # cadence lane, not the per-PR roster.
    ["python", "ops/ci/open_core_sync_staleness_watchdog.py", "--self-test"],
    # PR-lane strand tripwire (post-#3418 landing family): self-test only in
    # the roster — the live check reads the tower PR plane and belongs to the
    # cadence lane, same doctrine as the watchdogs above.
    ["python", "ops/ci/pr_preflight_guard.py", "--self-test"],
    ["python", "ops/ci/pr_landing_age_guard.py", "--self-test"],
    # Radar pointer⇄pin co-obligation guard (#3624 class): self-test only in
    # the roster — --check/--check-ref read the git/index planes and belong
    # to the registration-PR author's pre-push step (#3483 literal rule).
    ["python", "ops/ci/radar_pointer_pin_guard.py", "--self-test"],
    ["python", "ops/ci/closure_live_state_gate.py", "--self-test"],
    # Issue lifecycle reconciler (#2119): read-only diagnostic, --self-test only
    # (live reconciliation reads issue/PR state and is operator-run, not a merge gate).
    ["python", "ops/ci/issue_lifecycle_reconciliation.py", "--self-test"],
    ["python", "ops/ci/license_ssot_guard.py", "--check"],
    # বাংলা মন্তব্য (Q2): রুট VERSION SSOT বনাম wrangler.toml / status_publication.py parity গেট।
    ["python", "ops/ci/sync_versions.py", "--self-test"],
    ["python", "ops/ci/sync_versions.py", "--check"],
    # Issue #996 P0.2/P0.3: pre-push changed-file guards carry --self-test so
    # the roster proves their mechanics; the live --files invocations run in
    # .githooks/pre-push sections 17-18 (changed-file scoped by design).
    ["python", "ops/ci/security_pattern_prepass.py", "--self-test"],
    ["python", "ops/ci/test_date_guard.py", "--self-test"],
    # Unified-key plan K1.1: provider-key inventory classifier — hermetic
    # self-test proves config/read/send/chokepoint classification; the live
    # scan's committed JSON is the K1.5 guard's baseline (new call-site = growth).
    ["python", "ops/ci/provider_key_inventory.py", "--self-test"],
    # Unified-key plan K1.5: provider-key growth guard — the K1.1 committed
    # inventory is a shrink-only ratchet: any NEW key call-site beyond the
    # chokepoints FAILs (self-test proves the four fail-closed rules).
    ["python", "ops/ci/provider_key_growth_guard.py", "--self-test"],
    ["python", "ops/ci/provider_key_growth_guard.py"],
    # #2596 E1: operator-facing surfaces must carry no 3rd-party provider
    # keys (#2566 invariant) — .env.example / boot-critical list / fix
    # suggestions / specs required_when; hermetic self-test proves the
    # fail-closed rules on fixture repos.
    ["python", "ops/ci/provider_key_operator_guard.py", "--self-test"],
    ["python", "ops/ci/provider_key_operator_guard.py"],
    # Issue #1051 step 3: silent-exception ratchet. The nightly detector fails
    # only on HIGH, so bare `except:` / `except Exception: pass` (MEDIUM) could
    # grow unchecked. AST count per file, shrink-only committed baseline.
    ["python", "ops/ci/silent_exception_ratchet.py", "--self-test"],
    ["python", "ops/ci/silent_exception_ratchet.py", "--check"],
# Issue #1012 AC5: span-attribute census guard — প্রতিটি call-site key
# config/ci/telemetry_attribute_policy.json-এ ঘোষিত হতে হবে; wiring check
# ঘোষণা ও attr_policy-র আসল আচরণ মিলবে না হলে লাল (নেতিমক self-test সহ)।
    ["python", "ops/ci/telemetry_attr_guard.py", "--self-test"],
    ["python", "ops/ci/telemetry_attr_guard.py", "--check"],
    # Unified-key plan K3.1: key-surface minimap — the one-glance generated map
    # (chokepoints / pending-by-dir / unified-key consumers / CI unified lanes).
    # The committed key_surface_minimap.json is refreshed by --save, never hand-edited.
    ["python", "ops/ci/key_surface_minimap.py", "--self-test"],
    # Anti-Duplication Regression Guard, local lane (Issue #990 owner plan
    # point 1.1): the PR gate runs the fail-closed variant in CI; this roster
    # entry gives pre-push/fast lanes the same protection with an honest loud
    # skip when the jscpd engine or baseline ref is unavailable locally.
    ["python", "ops/ci/detect_new_duplicates.py", "--allow-missing-engine"],
    # Issue #996 P1.1 W0: unified mirror registry lint — proves the mirror SSOT
    # (in-repo + cross-repo entries) stays reason'd, expiry'd and proof-backed,
    # and the decommission wave map stays monotone (#990 Phase 3 vehicle).
    ["python", "ops/ci/mirror_registry_guard.py", "--self-test"],
    ["python", "ops/ci/mirror_registry_guard.py", "--check"],
    # Issue #2369: no duplicate observability stack — telemetry-provider init must
    # live in exactly one canonical module (core/observability/telemetry.py), not
    # a second shadow stack elsewhere in core/.
    ["python", "ops/ci/duplicate_observability_stack_guard.py", "--self-test"],
    ["python", "ops/ci/duplicate_observability_stack_guard.py", "--check"],
    # Batch 3c: Contract 5 lives outside .importlinter because mcp-control-plane
    # is a separate TypeScript package ("Module ... does not exist" if declared
    # there). Self-test + real lint, so the boundary can actually fail.
    ["python", "ops/ci/mcp_boundary_guard.py", "--self-test"],
    ["python", "ops/ci/mcp_boundary_guard.py", "--check"],
    ["python", "ops/ci/contract_codegen_guard.py", "--check"],
    ["python", "ops/ci/bandit_sast_guard.py", "--check"],
    ["python", "ops/ci/check_frontend_secrets.py"],
    ["python", "ops/ci/js_dep_cve_guard.py", "--check"],
    ["python", "ops/ci/py_dep_cve_guard.py", "--check"],
    ["python", "ops/ci/check_dockerfile_security.py", "--from-strict"],
    ["python", "ops/ci/npm_dep_cve_guard.py", "--self-test"],
    ["python", "ops/ci/npm_dep_cve_guard.py", "--check"],
    ["python", "ops/ci/bump_candidate_probe.py", "--self-test"],
    ["python", "ops/ci/mcp_registry_catalog.py", "--self-test"],
    ["python", "ops/ci/docs_link_integrity_guard.py", "--self-test"],
    ["python", "ops/ci/docs_link_integrity_guard.py"],
    # Architecture reachability from live entrypoints (import-graph, not a list).
    ["python", "ops/ci/architecture_gap_guardian.py", "--self-test"],
    ["python", "ops/ci/architecture_gap_guardian.py", "--check"],
    # অডিট ২০২৬-১২-০৯ (P0-১): তিন ম্যানিফেস্টের সমতা + অঘোষিত আমদানির র্যাচেট।
    # প্রোডাকশন ইমেজ শুধু core/requirements.lock ইনস্টল করে; pyproject-এ ঘোষিত
    # ৪৫টি ডিপ সেখানে না থাকায় ইমেজে ফিচার হারিয়েছিল (৩টি রাউটার নীরবে ড্রপ)।
    # এই গার্ড ফাঁকটা আর বাড়তে দেবে না — ঋণ কেবল কমতে পারে।
    ["python", "ops/ci/manifest_parity_guard.py", "--self-test"],
    ["python", "ops/ci/manifest_parity_guard.py", "--check"],
    # বাংলা (#2049): এক SSOT (`config/labels.yml`) — generated ফাইল পুরনো হলে বা guard
    # নিজে ভুল হলে এখানেই ধরা পড়বে। লাইভ `--check` আলাদা লেনে (নেটওয়ার্ক লাগে),
    # nightly reconciliation-এ; এখানে hermetic দুটোই।
    ["python", "ops/ci/generate_label_policy.py", "--check"],
    ["python", "ops/ci/label_invariant_guard.py", "--self-test"],
    ["python", "ops/ci/label_migrate.py", "--self-test"],
    # বাংলা (#2049): "অবাস্তব লেবেল" ধরার আসল পরীক্ষা — ঘোষিত কিন্তু কোথাও অব্যবহৃত
    # লেবেল থাকলে ফেল। নেটওয়ার্ক লাগে না (লাইভ-গণনা টেস্টে বাদ)।
    ["python", "ops/ci/label_usage_audit.py", "--unused"],
    # বাংলা (#2049): "ক্যানন পড়ো, retired ভুলে যাও" — hold-শর্তে দুই নামই থাকতেই হবে।
    ["python", "ops/ci/label_read_completeness_guard.py", "--check"],
    # বাংলা (#2080): committed `core/openapi.json` কোডের চেয়ে পিছিয়ে পড়লে ধরা পড়বে।
    # আগে `validate_openapi.py` কোথাও CI-তে চলত না, তাই ২৭৭টি operation নিখোঁজ ছিল।
    ["python", "ops/ci/openapi_spec_parity_guard.py", "--self-test"],
    ["python", "ops/ci/openapi_spec_parity_guard.py", "--check"],
    ["python", "ops/ci/hoppscotch_parity_guard.py", "--check"],
    ["python", "ops/ci/radar_index_freshness_guard.py", "--check"],
    ["python", "ops/ci/verdict_plane_age_guard.py", "--self-test"],
    ["python", "ops/agents/check_loop_contract_parity.py"],
    ["python", "ops/ci/test_parity_guard.py"],
    # Self-adapting meta-audit engine (2026-12): audits the auditors —
    # discovers orphan tests / stale inventories from the live tree and
    # gates CI on dead-test imports (stale paths surface as ::warning
    # advisories). ~9 s, stdlib-only, --check is flag-classified fast.
    ["python", "ops/lib/codebase_introspect.py", "--check"],
    ["python", "ops/ci/skill_conformance_guard.py", "--self-test"],
    ["python", "ops/ci/skill_conformance_guard.py", "--check"],
    ["python", "ops/ci/ghost_host_guard.py", "--self-test"],
    ["python", "ops/ci/ghost_host_guard.py", "--check"],
    # Config-plane guards. Both existed but were never in this roster AND both
    # crashed on the post-flattening path (backend/core/config_classification.py),
    # so `config/service_registry.yaml` had no working validator at all until
    # 2026-11-19. They are ~0.4 s each and stdlib-only.
    ["python", "ops/ci/generate_agents_md.py", "--check"],
    ["python", "ops/ci/validate_config_registry.py"],
    ["python", "ops/ci/check_config_contract.py"],
    # env SSOT contract: .env.example must equal CONFIG_SPECS-derived output.
    # This was the missing third sibling — the generator kept the pre-flatten
    # `backend/core/...` literal, crashed with FileNotFoundError on every run,
    # and .env.example drifted 57 vars behind the registry unnoticed.
    ["python", "ops/ci/generate_env_example.py", "--check"],
    ["python", "ops/ci/generate_agent_catalog.py", "--check"],
    ["python", "ops/ci/verification_labs.py", "--json"],
    ["python", "ops/eval/validate_eval_set.py", "--check", "apps/core/eval/task_eval_set_v1.json"],
    ["python", "ops/eval/validate_eval_set.py", "--check", "apps/core/eval/task_eval_set_v2.json"],
    ["python", "ops/db/generate_migration_inventory.py", "--check"],
    ["python", "ops/db/redis_ttl_policy_guard.py", "--check"],
    ["python", "ops/ci/service_inventory_owner_guard.py", "--check"],
    # launch_package_guard (#1748): config-এ যে package npx/uvx/pipx/docker দিয়ে চালানো হয়
    # তার প্রতিটি reviewed manifest-এ থাকতে হবে — 14টার মধ্যে 11টা phantom package ধরা
    # পড়েছিল (slopsquatting ঝুঁকি)। --verify-online শুধু full lane-এ (network)।
    ["python", "ops/ci/launch_package_guard.py", "--self-test"],
    ["python", "ops/ci/launch_package_guard.py", "--check"],
    ["python", "ops/ci/launch_package_guard.py", "--verify-online"],
    ["python", "ops/ci/service_entrypoint_census.py", "--self-test"],
    ["python", "ops/ci/service_entrypoint_census.py", "--check"],
    # satellite_residue_guard: #1676 satellite nested-anchor residue detection
    ["python", "ops/ci/satellite_residue_guard.py", "--self-test"],
    # A SARIF upload without `security-events: write` fails only on main (the
    # step is main-only, so PRs stay green) — it did, twice, on 2026-11-19.
    ["python", "ops/ci/sarif_permission_guard.py", "--self-test"],
    ["python", "ops/ci/sarif_permission_guard.py", "--check"],
    # ── Adopted 2026-11-20: written, working, and never executed ─────────────
    # These four were already correct and already passing; they simply had no
    # caller, so every rule they encode was unenforced. Adopted only after
    # running each one — a guard that fails on the current tree would make the
    # roster permanently red, which is how rosters get deleted.
    #   actions_pinning  — every actions/* must be SHA-pinned (supply chain)
    #   migration_safety — alembic revisions must keep upgrade+downgrade
    #   truthy_env_var   — "false"/"0" must not be read as truthy
    #   singleton_inits  — no duplicate module-scope client init
    ["python", "ops/ci/check_actions_pinning.py", "--check"],
    ["python", "ops/ci/check_migration_safety.py", "--check"],
    ["python", "ops/ci/check_truthy_env_var.py", "--check"],
    ["python", "ops/ci/check_singleton_inits.py", "--check"],
    # 2026-12-07 (dead-code audit, WIRE verdict): a second `def`/`class` with
    # the same name silently replaces the first — the bug class that once hid
    # a race-condition fix in a discarded copy of `connect`. The tree reached
    # zero findings when this was wired, so `--check` is strict (read-only).
    ["python", "ops/ci/audit_definition_shadowing.py", "--check"],
    # 2026-12-07 (dead-code audit, WIRE verdict): the backup-restore drill and
    # rollback-rehearsal preflights pointed at runbooks that never existed, so
    # they could only ever FAIL and had no caller. Repointed at the real
    # runbooks; `--check` = self-test + read-only preflight (network-free, no
    # env values read), so renaming a runbook, dropping its RPO/RTO table or
    # evidence-log section, or removing the `rollback_service` lane fails here.
    ["python", "ops/backup/drill_preflight.py", "--check"],
    ["python", "ops/deploy/rollback_rehearsal_preflight.py", "--check"],
    # 2026-12-07 (dead-code audit, WIRE verdict): token-churn gate for model
    # bumps (#1662). `--check` re-validates the committed ledger and every
    # candidate artifact in gateway/model_churn_candidates/; the per-PR bump
    # detection (`--diff-check --base-ref`) runs as its own Tier 1 step.
    ["python", "apps/gateway/model_churn_gate.py", "--check"],
    # 2026-12-07 (dead-code audit, WIRE verdict): eval-pipeline transforms
    # (#1363 AIQ-090 / AIQ-107). Stdlib, offline, deterministic — the
    # `--self-test` probes pin the cost-per-success arithmetic and the PII
    # redaction (emails/phones/bearer tokens/API keys) of feedback → eval cases.
    # No live telemetry feed exists yet (Supabase `task_outcomes` /
    # `feedback_events` are empty), so a nightly run would have nothing to read.
    ["python", "ops/eval/cost_per_task.py", "--self-test"],
    ["python", "ops/eval/feedback_to_eval.py", "--self-test"],
    # Inventory itself: every guard must have a caller (see the tool's docstring).
    ["python", "ops/ci/guard_inventory.py", "--check"],
    # বাংলা মন্তব্য (#1102): token clone gate-এর পাশাপাশি canonical vocabulary-ও অক্ষত রাখি।
    ["python", "ops/ci/duplication_guard.py", "--check"],
    # Infisical raw/standard secret-key parity (#1167, landed via #1311): the live
    # run needs Infisical credentials, so only the offline --self-test gates here.
    # বাংলা: কলার না থাকায় architecture_gap_guardian এটিকে unreachable ধরছিল (সব PR লাল)।
    ["python", "ops/ci/check_secret_parity.py", "--self-test"],
    # 2026-11-20: GitHub enforces structural rules that PyYAML does not. A 26th
    # `workflow_dispatch` input (the limit is 25) made GitHub reject the whole of
    # ops-maintenance.yml — zero jobs on push and on the nightly cron, with no
    # failing step to point at, so the breakage was invisible to the PR that
    # caused it. This guard validates the rules GitHub actually enforces.
    ["python", "ops/ci/workflow_validity_guard.py", "--check"],
    # 2026-11-20: 67 security-sensitive env vars were read in code but absent
    # from the config SSOT. Registered (350 -> 417 keys), so this gate passes
    # now and can hold the line going forward.
    ["python", "ops/ci/check_config_control_plane.py", "--check"],
    # Path resolver: `backend/` has never existed here; the package is `core/`.
    # 101 scripts still hardcode the dead path (measured by --check), so only the
    # self-test gates for now — the resolver's own logic is what needs pinning.
    ["python", "ops/ci/repo_paths.py", "--self-test"],
    # ── Adopted 2026-11-20 (batch 2): proven green on the current tree ───────
    # Each was executed before adoption; all exit 0 on main today, so adding
    # them cannot make the roster red. They were written, merged and never
    # called — the exact pattern `guard_inventory.py` now prevents.
    ["python", "ops/ci/check_critical_invariants.py", "--check"],
    # Dead-code audit batch 10 (#892): WATCH_PATHS listed this guard but the
    # roster never ran it (82 pre-existing hosts made a hard gate red). Now a
    # shrink-only per-file ratchet — new production hosts fail, cleanups pass.
    ["python", "ops/ci/check_hardcoded_deployment_config.py", "--check"],
    # বাংলা (#2080): feature ব্রাঞ্চে force-push ও stale-tree কমিট আটকায়। রোস্টারে
    # শুধু `--self-test` — আসল রায় চলে **hook থেকে** (git stdin-এ রেফ দেয়);
    # CI-তে push হয় না, তাই ওখানে stdin খালি = নিরাপদ skip (fail-closed নয়, কারণ
    # যাচাই করার কিছুই নেই)। ফাঁকটা ছিল এই: main protected ছিল, feature নয়।
    ["python", "ops/ci/push_history_guard.py", "--self-test"],
    # বাংলা (#2110): workflow-এর একমাত্র লেবেল-লেখক — নিজের চুক্তি (404=সফল,
    # 403=লাল, `add`-এ optional নেই) offline self-test-এ প্রমাণ করে।
    ["python", "ops/ci/apply_label.py", "self-test"],
    ["python", "ops/ci/check_gateway_bypass.py", "--check"],
    ["python", "ops/ci/check_import_budget.py", "--check"],
    ["python", "ops/ci/check_react_cleanup.py", "--check"],
    ["python", "ops/ci/check_self_heal_token_usage.py", "--check"],
    ["python", "ops/ci/check_single_frontend.py", "--check"],
    ["python", "ops/ci/contract_parity_guard.py", "--check"],
    ["python", "ops/ci/core_gateway_parity_guard.py", "--check"],
    ["python", "ops/ci/env_mode_guard.py", "--check"],
    ["python", "ops/ci/satellite_trigger_integrity_guard.py", "--check"],
    ["python", "ops/ci/secondary_service_probes.py", "--check"],
    ["python", "ops/ci/skill_plane_parity_guard.py", "--check"],
    # বাংলা মন্তব্য (audit §8/§18): public-mirror-এ নতুন সরাসরি Gemini SDK ব্যবহার আটকাতে।
    ["python", "ops/ci/direct_llm_surface_guard.py"],
    # ── Adopted 2026-11-20 (batch 3): proven green on the current tree ───────
    # The register claimed 56 of the 72 orphans were "crashed". That was my
    # own measurement error: the probe tried only `--check` and read exit 2
    # ("unknown flag") as "broken". Re-probed with four invocations —
    # `--check`, `--self-test`, `--advisory`, and no args — the real split is
    # 45 working, 19 that find genuine violations, 8 genuinely broken.
    #
    # Rule applied here: adopt a guard only in a mode that is READ-ONLY and
    # exits 0 today. Measured, not assumed — each no-arg candidate was run in
    # a throwaway copy of the tree to see whether it writes. A self-test is
    # read-only by construction (it exercises the tool, not the repo).
    #
    # read-only --check, green now:
    # Audit 2026-12-07 (Batch 1.4): mirror drift was "report-only" in
    # ops-maintenance.yml with --strict never passed — it found 1 real drift
    # (`create_issue.py` between ops/agents and ops/maintenance) and
    # exited 0 anyway. `--self-test` proves the mechanics; the live `--strict`
    # run is the actual gate.
    ["python", "ops/ci/mirror_drift_guard.py", "--self-test"],
    ["python", "ops/ci/mirror_drift_guard.py", "--strict"],
    ["python", "ops/ci/build_secret_registry.py", "--check"],
    # B2 (#2074): the shim inventory runs on synthetic fixtures only (read-only,
    # no repo state) — it proves the refcount detectors still fire before anyone
    # trusts a "0 refs, safe to delete" number again.
    ["python", "ops/ci/b2_shim_inventory.py", "--self-test"],
    ["python", "ops/ci/migration_contract.py", "--check"],
    ["python", "ops/ci/pii_redaction_gap_probe.py", "--check"],
    ["python", "ops/ci/schema_contract.py", "--check"],
    # #1915: api-schemas/*.schema.json contract gate (issue #45 সরঞ্জাম) —
    # self-test ফাস্ট-লেনে, লাইভ যাচাই full-লেনে (read-only, deterministic)।
    ["python", "ops/validate_schemas.py", "--self-test"],
    ["python", "ops/validate_schemas.py"],
    #
    # --self-test only: the live check needs repo state a runner lacks, but the guard's own logic is fully exercised:
    ["python", "ops/ci/annotations_census_guard.py", "--self-test"],
    ["python", "ops/ci/check_database_schema.py", "--self-test"],
    ["python", "ops/ci/dependency_parasite_guard.py", "--self-test"],
    ["python", "ops/ci/frontend_performance_guard.py", "--self-test"],
    # Audit 2026-12-07 (Batch 1.1): `.importlinter` existed since 2026-10-28 with
    # `import-linter==2.15` pinned in requirements-dev.txt — but `lint-imports`
    # ran NOWHERE (0 workflows, 0 roster entries), so one contract had been
    # BROKEN unnoticed. This entry is the missing call. It needs the dev dep, so
    # the Tier-1 job installs requirements-dev.txt; `--allow-missing-engine` is
    # deliberately NOT passed here (fail-closed: no engine => exit 2, not green).
    ["python", "ops/ci/import_contract_guard.py", "--check"],
    # Audit 2026-12-09 (P1-5): the same module is imported under several names
    # (`core.database.x` / `database.x`), and 187+ try-blocks swallow the failure
    # with `except Exception` — so a broken short-name import shows up as a
    # silently degraded feature, never an error. The baseline ratchets the
    # current inventory; any NEW offender fails.
    ["python", "ops/ci/import_namespace_guard.py", "--check"],
    # বাংলা (#2226 A3 · #2230 P1): CI parity-twin গার্ডের প্রাইভেট পার্শ্ব — exact-twin
    # ঘোষিত digest-এর সাথে মিলতে হবে; directional-twin-এর ইচ্ছাকৃত পার্থক্য
    # config/ci/ci-parity-twins.private.json sidecar-এ রেকর্ডড (drift = লাল)।
    ["python", "ops/ci/verify_ci_parity_twins.py"],
    # #2473 route scope verification (cross-ref #2369 / #2371): enforce that every
    # declared API route has an explicit auth scope and sensitive prefixes
    # (admin/internal) are never declared public. SSOT = config/ci/route-scopes.json.
    ["python", "ops/ci/verify_route_scopes.py"],
    # #2369 / #1543 scope coverage: every *sensitive* scope in the SSOT must protect a
    # REAL route in the OpenAPI/edge surface (no phantom/mislabeled scopes). Reuses the
    # policy logic from verify_route_scopes.py (single source of truth; audit #2496).
    ["python", "ops/ci/verify_route_scope_coverage.py"],
    # EPIC PY-R1 (#2180) / ধাপ a (#2181): বিন্যাসের shrink-only ratchet। নতুন ফ্ল্যাট
    # মডিউল, নতুন duplicate basename বা নতুন `sys.path` মিউটেশন baseline-এর বেশি হলে
    # লাল — আর `docs/architecture/MODULE_MAP.md` বাসি/হাতে-বদলালে লাল।
    ["python", "ops/ci/module_layout_guard.py", "--self-test"],
    ["python", "ops/ci/module_layout_guard.py", "--check"],
    # Audit 2026-12-09 (P0-2): the test suite ran on Python 3.11 while the
    # production image was python:3.12-slim — 36 CI jobs on a different
    # interpreter than the thing that ships. Drift here is silent in both
    # directions (false green on 3.12-only breakage, false red on 3.11).
    ["python", "ops/ci/runtime_version_guard.py"],
    ["python", "ops/ci/line_budget_guard.py", "--self-test"],
    # Audit 2026-12-07 (Batch 4): file budgets cover KNOWN hotspots; this covers
    # code being ADDED right now. Self-test in the roster (hermetic fixtures);
    # the live --check diffs against the base ref and runs in the PR lane.
    ["python", "ops/ci/new_code_budget_guard.py", "--self-test"],
    ["python", "ops/ci/lockfile_promise_guard.py", "--self-test"],
    ["python", "ops/ci/mcp_tower_conformance_probe.py", "--self-test"],
    ["python", "ops/ci/memory_consolidation_guard.py", "--self-test"],
    ["python", "ops/ci/mission_control_status.py", "--self-test"],
    ["python", "ops/ci/pipeline_timeout_guard.py", "--self-test"],
    ["python", "ops/ci/pr_improvement_regression_guard.py", "--self-test"],
    ["python", "ops/ci/rejected_wo_rescue.py", "--self-test"],
    ["python", "ops/ci/render_build_quota_guard.py", "--self-test"],
    ["python", "ops/ci/satellite_ci_sentinel.py", "--self-test"],
    ["python", "ops/ci/satellite_parity_gate.py", "--self-test"],
    ["python", "ops/ci/secret_scanner_policy.py", "--self-test"],
    ["python", "ops/ci/tower_read_file_artifact_probe.py", "--self-test"],
    ["python", "ops/ci/vendored_tree_guard.py", "--self-test"],
    ["python", "ops/ci/verdict_plane_gap_probe.py", "--self-test"],
    ["python", "ops/ci/workflow_hardening_census_guard.py", "--self-test"],
    # বাংলা মন্তব্য: #2746 — transport-strip ক্ষতি গার্ড (Tailwind arbitrary-class ফ্র্যাগমেন্ট);
    # CI-tooling exact-twin (Rule 10) — দুই রিপোতে byte-অভিন্ন, টুইন ঘোষণা ci-parity-twins.json-এ।
    ["python", "ops/ci/strip_damage_guard.py", "--self-test"],
    ["python", "ops/ci/strip_damage_guard.py", "--check"],
    #
    # report-only audits: exit 0, findings printed, ci-reports/ is gitignored:
    ["python", "ops/ci/check_commit_sizing.py"],
    ["python", "ops/ci/check_free_tier_limits.py"],
    ["python", "ops/ci/check_i18n_keys.py"],
    ["python", "ops/ci/hollow_read_guard.py"],
    ["python", "ops/ci/runner_hierarchy_guard.py"],
    ["python", "ops/ci/sprawl_guard.py"],
    # Issue #1561: ai_verified_memories direct-write guard — runtime choke-point
    # (supabase_rest) + static scan SSOT। self-test চুক্তি-প্রমাণ; --check PR-তেই
    # নতুন direct write-path ব্লক করে (দুই SSOT লেখকের বাইরে)।
    ["python", "ops/ci/ai_memory_write_guard.py", "--self-test"],
    ["python", "ops/ci/ai_memory_write_guard.py", "--check"],
]


#: Guards that are cheap (sub-second, stdlib + PyYAML only) and catch the classes
#: of breakage a PR actually introduces: wiring, config plane, architecture
#: reachability, docs/index freshness. Everything else is a repo-wide audit whose
#: findings change on merge to main, not on a feature branch — those belong to the
#: nightly lane (``--full``), not to every PR.
#:
#: Measured: the whole roster is ~31 s, so this split exists to keep a PR's
#: feedback loop honest (a 5-minute Tier 1 that always times out gets skipped by
#: humans), not because the full set is expensive.
FAST_SUFFIXES = (
    "--self-test",
    "--check",
    "--check-required-names",
    "--step1-syntax",
    "--from-strict",
    "--verify-client-contracts",
    # Issue #990: the duplicate-regression guard's local-lane invocation —
    # read-only check that skips LOUDLY (exit 0) when jscpd/npx or the baseline
    # ref is unavailable. CI keeps its own fail-closed invocations (no flag).
    "--allow-missing-engine",
)


#: Roster entries whose fail-closed variant already runs as a dedicated PR-gate
#: step (unified-pipeline runtime-readiness) — skipped in the PR lane only.
PR_GATE_DEDICATED = (
    ["python", "ops/ci/detect_new_duplicates.py", "--allow-missing-engine"],
)


def is_fast(cmd: list[str]) -> bool:
    """A roster entry is fast when it only runs a self-test or a read-only check.

    Entries with no flag at all are live generators (``generate_env_example.py``
    with no ``--check`` writes files); they stay in the full lane so a PR cannot
    be blocked by a step whose job is to *produce* output.
    """
    return any(arg in FAST_SUFFIXES for arg in cmd[1:])


# বাংলা মন্তব্য: ভারী হোল-ট্রি অডিট ও বাহ্যিক নেটওয়ার্ক গেটগুলো সিআই/নাইটলির জন্য বরাদ্দ, লোকাল প্রি-পুশে নয়
HEAVY_OR_NETWORK = {
    "architecture_gap_guardian.py",
    "deploy_preflight_guard.py",
    "py_dep_cve_guard.py",
    "npm_dep_cve_guard.py",
}


def is_emergency(cmd: list[str]) -> bool:
    """Emergency checks for local pre-push: real integrity & security checks only.

    Excludes self-test test fixtures of the guard scripts themselves and heavy whole-tree sweeps.
    """
    if not is_fast(cmd):
        return False
    if any(arg == "--self-test" for arg in cmd[1:]):
        return False
    if any(h in cmd[1] for h in HEAVY_OR_NETWORK):
        return False
    return True


def is_pr_lane(env) -> bool:
    """PR-এর CI: pull_request, অথবা queue-র Rank-1 wake যা PR branch-এ workflow_dispatch চালায়।

    বাংলা (২০২৬-১২-০৯ root cause): আগে শুধু pull_request-এ index-check বাদ ছিল; dispatch-এ চলত, তাই
    লেখকরা _INDEX.md regenerate করে commit করত — header-এর timestamp/count প্রতিটি PR-কে অন্য সবার সাথে
    conflict করাত (#1999/#2001/#2002 একসাথে hold:merge-conflict)। main/schedule-এ check অক্ষত।
    """
    event = env.get("GITHUB_EVENT_NAME", "")
    return event == "pull_request" or (event == "workflow_dispatch" and env.get("GITHUB_REF", "") != "refs/heads/main")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fast",
        action="store_true",
        help="self-tests and read-only checks only (PR lane)",
    )
    parser.add_argument(
        "--full", action="store_true", help="every guard (nightly / main lane)"
    )
    parser.add_argument(
        "--emergency",
        "--pre-push",
        action="store_true",
        help="critical integrity & security checks for fast local pre-push (<15s)",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=1,
        help="number of parallel processes to run guards (default 1 for sequential)",
    )
    parser.add_argument("--list", action="store_true", help="print the selected commands")
    parser.add_argument("--early", choices=("only", "skip"), default=None,
                        help="CI split: only/skip run_guards.EARLY_CHECKS (fatal-gate runs them first)")
    parser.add_argument(
        "--no-path-filter",
        action="store_true",
        help="disable changed-files path-filter on --fast (full fast lane)",
    )
    args = parser.parse_args(argv)

    if args.emergency:
        # Emergency lane stays UNFILTERED (fail-closed): critical integrity
        # checks must all run on every pre-push regardless of changed paths.
        selected = [c for c in GUARDS if is_emergency(c)]
        label = "emergency pre-push lane"
    elif args.fast:
        selected = [c for c in GUARDS if is_fast(c)]
        label = "fast lane"
        # G1 (reaudit 2026-11-26): path-filter the PR fast lane when we can
        # derive changed files. Fail-OPEN to the full fast lane on any error
        # so a git hiccup never weakens the gate. run_guards.py stays the
        # filter SSOT (it imports GUARDS from this module — lazy import here
        # avoids a circular import at module load).
        if not args.no_path_filter:
            try:
                import run_guards as _rg

                _changed = _rg.changed_from_git()
                if _changed:
                    selected, _total = _rg.select("fast", _changed)
                    label = (
                        f"fast lane (path-filtered {len(selected)}/{_total}, "
                        f"changed={len(_changed)})"
                    )
            except Exception as _exc:  # fail-open by design
                print(
                    f"path-filter unavailable ({_exc}); running full fast lane",
                    file=sys.stderr,
                )
    else:
        selected = GUARDS
        label = "full roster"

    if is_pr_lane(os.environ):
        # বাংলা: PR-এ _INDEX.md ছোঁয়া বন্ধ — মার্জের পর main/ops-এ অটো-রিজেনারেট হয়।
        selected = [c for c in selected if "ops/ops/generate_script_index.py" not in c]
        # বাংলা (P3): PR-এ jscpd দু'বার চলত (~২৫–৪০s করে) — এই local-lane entry আর runtime-readiness-এর
        # fail-closed "Anti-Duplication Regression Guard" step। PR gate সেই step-ই (engine না থাকলে লাল,
        # loud-skip নয়), তাই PR lane-এ এখানে আর নয়; local/pre-push/nightly lane অপরিবর্তিত।
        selected = [c for c in selected if c not in PR_GATE_DEDICATED]

    if args.early:
        import run_guards as _rg_early

        selected = _rg_early.split_early(selected, args.early)
        label += f" [early {args.early}]"

    if args.list:
        for cmd in selected:
            print(" ".join(cmd))
        return 0

    print(f"=== {label}: {len(selected)}/{len(GUARDS)} guards ===")

    failed = 0
    failures: list[str] = []

    if args.jobs > 1 and len(selected) > 1:
        # বাংলা মন্তব্য: থ্রেডপুল এক্সেকিউটর দিয়ে ইন্ডিপেনডেন্ট গার্ডগুলোকে সমান্তরালে দ্রুত চালানো
        def _exec_cmd(cmd_item: list[str]) -> tuple[list[str], int, str]:
            c = [sys.executable, *cmd_item[1:]] if cmd_item[0] == "python" else cmd_item
            r = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
                c,
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            out = (r.stdout or "") + (r.stderr or "")
            return cmd_item, r.returncode, out

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(_exec_cmd, c) for c in selected]
            for fut in concurrent.futures.as_completed(futures):
                c_item, ret, output = fut.result()
                name = " ".join(c_item[1:])
                if ret != 0:
                    failed += 1
                    failures.append(name)
                    print(f"FAIL (exit {ret}): {name}")
                    if output.strip():
                        for line in output.strip().splitlines()[:10]:
                            print(f"    {line}")
                else:
                    print(f"EXIT 0: {name}")
                    # বাংলা: সফল কমান্ডও তার কাজের অংশ স্কিপ করতে পারে।
                    for line in output.splitlines():
                        if any(marker in line.upper() for marker in ("SKIP", "AUTH_GATED")):
                            print(f"    {line}")
    else:
        for cmd in selected:
            cmd = [sys.executable, *cmd[1:]] if cmd[0] == "python" else cmd
            print(f"=== {' '.join(cmd)} ===")
            r = subprocess.run(cmd, cwd=REPO_ROOT, check=False)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            if r.returncode != 0:
                failed += 1
                failures.append(" ".join(cmd[1:]))
                print(f"FAIL (exit {r.returncode})")
            else:
                print("OK")

    print(f"\n{len(selected) - failed}/{len(selected)} guards exited 0 ({label}; inspect output for skipped checks)")
    if failures:
        print("\nFAILED:")
        for name in failures:
            print(f"  - {name}")
            if os.environ.get("GITHUB_ACTIONS") == "true":
                # বাংলা: annotation-এ কোন guard লাল — log ছাড়াই দেখা যায় (self-heal/AI review/মানুষ সবাই পড়ে)।
                print(f"::error title=Guard failed::{name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
