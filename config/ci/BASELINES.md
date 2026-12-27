# CI Baselines Index

> Why: the repo carries many shrink-only ratchet baselines. This index is the
> map owners asked for (Simplification Plan P5): every `*baseline*.json`, the
> guard that consumes it, and its recorded provenance. Baselines may only ever
> **shrink** — regenerate via the owning guard's own flag (`--update` /
> `--baseline` / `--write-baseline`), never by hand-editing entries or growing
> the floor. Applied migrations and generated data registries are NOT baselines
> and are intentionally absent here.

Snapshot measured at main `a209feef` (2026-12-27). Keep this table in sync
when adding a baseline (docs-only index; no guard enforces it yet).

| Baseline file | Consumer guard(s) | Provenance |
|---|---|---|
| `.github/constitution/baseline.json` | `.github/constitution/rules.yml` | — |
| `apps/core/evaluation/swe_benchmark/baseline.json` | `apps/core/evaluation/swe_benchmark/ci_gate.py` | — |
| `apps/gateway/model_churn_baseline.json` | `ops/ci/run_guards.py`, `apps/gateway/model_churn_candidates/README.md` | — |
| `config/brain_benchmark_baseline.json` | `ops/ci/brain_benchmark.py` | — |
| `config/ci/full-suite-baseline.json` | `ops/ci/full_suite_ratchet_gate.py`, `ops/ci/nightly_bisect.py` | — |
| `config/ci/import-time-baseline.json` | `ops/ci/import_time_ratchet.py`, `tests/ci/test_import_time_ratchet.py` | — |
| `config/ci/import_namespaces_baseline.json` | `ops/ci/import_namespace_guard.py` | — |
| `config/ci/module_layout_baseline.json` | `ops/ci/ci_basic_autofix.py`, `ops/ci/module_layout_guard.py` | measured_at_sha=d6dd06e76 |
| `config/ci/path_zone_gaps.baseline.json` | `ops/ci/path_zone_inventory.py`, `ops/ci/run_guards.py` | dated=2026-12-21 |
| `config/ci/script_health_baseline.json` | `ops/quality/script_health_auditor.py` | — |
| `config/ci/undeclared-deps-baseline.json` | `ops/ci/manifest_parity_guard.py`, `tests/ci/test_manifest_parity_guard.py` | — |
| `config/coverage_baseline.json` | `ops/ci/coverage_baseline.py` | — |
| `config/openapi_parity_baseline.json` | `ops/ci/base_refresh_reuse.py`, `ops/ci/openapi_spec_parity_guard.py` | — |
| `config/ruff_baseline.json` | `ops/ci/ruff_ratchet.py` | — |
| `infra/mcp-control-plane/architecture_gap_baseline.json` | `ops/ci/adoption_ast_tools.py`, `ops/ci/architecture_gap_guardian.py` | — |
| `ops/ci/bandit_sast_baseline.json` | `ops/ci/bandit_sast_guard.py`, `tests/ci/test_evaluation_tooling_layout.py` | — |
| `ops/ci/contract_fuzz_baseline.json` | `ops/ci/contract_fuzz_guard.py` | — |
| `ops/ci/cross_repo_clone_baseline.json` | `ops/ci/detect_new_duplicates.py` | generated_at=2026-11-30T00:33:24.769218+00:00 |
| `ops/ci/dockerfile_from_baseline.json` | `ops/ci/check_dockerfile_security.py` | — |
| `ops/ci/docs_link_integrity_baseline.json` | `ops/ci/constitution_pointer_guard.py`, `ops/ci/docs_link_integrity_guard.py` | — |
| `ops/ci/hardcoded_deployment_config_baseline.json` | `ops/ci/check_hardcoded_deployment_config.py` | — |
| `ops/ci/js_dep_cve_baseline.json` | `ops/ci/js_dep_cve_guard.py` | — |
| `ops/ci/npm_dep_cve_baseline.json` | `ops/ci/bump_candidate_probe.py`, `ops/ci/npm_dep_cve_guard.py` | — |
| `ops/ci/py_dep_cve_baseline.json` | `ops/ci/bump_candidate_probe.py`, `ops/ci/py_dep_cve_guard.py` | — |
| `ops/ci/radar_index_freshness_baseline.json` | `ops/ci/radar_index_freshness_guard.py` | — |
| `ops/ci/silent_exception_ratchet_baseline.json` | `ops/ci/silent_exception_ratchet.py` | — |
| `ops/ci/skill_conformance_baseline.json` | `ops/ci/skill_conformance_guard.py` | — |
| `ops/ci/test_parity_baseline.json` | `ops/ci/test_parity_guard.py` | — |
| `ops/ops/architecture_baseline.json` | — | — |
| `ops/ops/architecture_gap_baseline.json` | `ops/ci/adoption_ast_tools.py`, `ops/ci/architecture_gap_guardian.py` | — |
| `ops/ops/duplication_baseline.json` | `ops/ci/test_parity_guard.py` | — |
| `ops/ops/feature_parity_baseline.json` | `.github/workflows/_nightly-audits.yml`, `apps/gateway/tests/routes/test_traffic_live_quota.py` | — |
| `ops/ops/observability_baseline.json` | — | generated_at=2026-09-17T18:25:58.228349+00:00 |
| `ops/ops/silent_errors_baseline.json` | `.github/workflows/_nightly-db-security.yml` | generated_at=2026-12-24T00:21:03+00:00 |
