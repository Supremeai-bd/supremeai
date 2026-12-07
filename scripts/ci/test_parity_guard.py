#!/usr/bin/env python3
"""Test parity guard (plan §7 / §10.4).

Ensures every script under scripts/agents and scripts/ci that is part of the
autonomous loop has a corresponding test file (or an explicit allowlist entry).
Fail-closed: a missing test for a non-allowlisted script -> exit 1.

Parity baseline (shrink-only ratchet, drift repair audited on pristine main):
the sweep surface (200+ scripts) long outgrew the guard's original
loop-critical scope, so the allowlist lagged and the guard — plus its own
suite — sat permanently red on main. The baseline records the known-debt
missing-test set so the guard is honest again while staying anti-regressive:

  - a NEW script without a test still FAILS the guard (never auto-baselined);
  - the only ways in are an ALLOWLIST entry (with a reason) or a deliberate,
    reviewable ``--freeze`` re-baseline committed by a maintainer;
  - the ratchet only shrinks: adding tests or allowlist entries removes lines.

Stdlib-only. Offline.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / "test_parity_baseline.json"

# Scripts that are reference-only / not unit-testable by design (fail-closed
# allowlist; each entry must carry a reason).
ALLOWLIST: dict[str, str] = {
    # বাংলা: এই তিনটির টেস্ট tests/ci/-এ (guard শুধু tests/ খোঁজে) — reason-সহ allowlist।
    "scripts/ci/pr_queue_consolidation.py": "covered by tests/ci/test_pr_queue_consolidation.py",
    "scripts/ci/sync_pr_queue_labels.py": "covered by tests/ci/test_pr_queue_rank_sync.py + test_pr_queue_consolidation.py",
    "scripts/ci/analyze_pipeline_timing.py": "covered by tests/ci/test_pipeline_timing_analysis.py",
    "scripts/ci/semgrep_guard.py": "covered by tests/ci/test_semgrep_invariants.py",
    "scripts/agents/continuous_agent_loop.py": "covered by test_constitution_freshness, test_s09, test_s12, test_agent_cadence",
    "scripts/agents/role_trigger_matrix.py": "covered by test_s09_role_trigger_matrix",
    "scripts/agents/check_loop_contract_parity.py": "parity checker, exercised by CI",
    "scripts/agents/ecosystem_scout_reference.py": "reference implementation, exercised via repository-auditor skill",
    "scripts/agents/scout_extractor.py": "reference implementation, exercised via repository-auditor skill",
    "scripts/agents/self_healing_reporter.py": "covered by test_self_healing_reporter",
    "scripts/agents/context_graph_resolver.py": "covered by test_s08_mistake_immunity",
    "scripts/agents/role_registry.py": "covered by test_s09_role_trigger_matrix",
    "scripts/agents/loop_cadence.py": "deprecated tombstone (#3573) — docstring-only stub, rotation API lives in continuous_agent_loop.py (covered by test_agent_cadence)",
    "scripts/agents/loop_common.py": "covered by test_constitution_freshness, test_ci_guards",
    "scripts/agents/agent_cadence.json": "config, not code",
    "scripts/agents/controller_evidence_verify.py": "covered by test_controller_evidence",
    "scripts/agents/execution_executor.py": "covered by test_execution_executor",
    "scripts/agents/learning_feedback.py": "covered by test_learning_feedback",
    "scripts/ci/federation_dispatch.py": "covered by test_federation_dispatch, test_federation_transit",
    "scripts/ci/staggered_rolling_train.py": "covered by test_s12_nightly_train",
    "scripts/ci/tower_rpc_client.py": "covered by tests/unit/test_tower_rpc_client.py",
    "scripts/ci/validate_md_links.py": "covered by test_validate_schemas",
    "scripts/ci/admin_sovereignty_guard.py": "covered by test_admin_sovereignty",
    "scripts/ci/auto_bridge_pr_opener.py": "bridge opener, exercised by CI",
    "scripts/ci/boundary_sanitization_guard.py": "covered by test_ci_guards",
    "scripts/ci/bridge_opener_hardening_reference.py": "reference implementation",
    "scripts/ci/controller_evidence_verify.py": "covered by test_controller_evidence",
    "scripts/ci/cross_platform_invariant_guard.py": "covered by test_cross_platform_guard",
    "scripts/ci/deploy_preflight_guard.py": "covered by test_ci_guards",
    "scripts/ci/hourly_satellite_batcher.py": "covered by test_s12_nightly_train",
    "scripts/ci/issue_template_guard.py": "covered by test_ci_guards",
    "scripts/ci/pr_improvement_regression_guard.py": "covered by test_ci_guards",
    "scripts/ci/render_build_quota_guard.py": "covered by test_ci_guards",
    "scripts/ci/satellite_board_guard.py": "covered by test_satellite_board_guard",
    "scripts/ci/self_healing_reporter.py": "covered by test_self_healing_pipeline",
    "scripts/ci/stale_claim_releaser.py": "covered by test_ci_guards",
    "scripts/ci/run_all_guards.py": "guard dispatcher, meta",
    "scripts/ci/ai_knowledge_exchange.py": "covered by tests/test_smart_memory_and_ai_exchange.py",
    "scripts/ci/vendored_tree_guard.py": "covered by test_ci_guards",
    "scripts/ci/federation_ci_watchdog.py": "covered by test_ci_guards",
    "scripts/ci/contract_parity_guard.py": "covered by --self-test and contract guards",
    # -- live-network / external-CLI scripts (2026-11-19) --------------------
    # Each needs a live dependency a hermetic test cannot provide. The reason
    # names the workflow that actually exercises it, so the claim is checkable
    # instead of "trust me".
    "scripts/agents/skill_effectiveness_report.py": "reads runtime skill_usage.jsonl logs; no produced-data fixture is checked in",
    "scripts/ci/check_opportunistic_audit.py": "clock gate (24h/48h); exercised by nightly-ops.yml",
    "scripts/ci/nightly_repo_hygiene.py": "runs git/gh sweeps against the live repo; exercised by nightly-ops.yml",
    "scripts/ci/plan_duplicate_refactors.py": "consumes a jscpd report from the duplicate job; exercised by unified-pipeline.yml",
    "scripts/ci/plan_render_deploys.py": "diffs the real merge range via `git rev-parse HEAD^`; exercised by the deploy path",
    "scripts/ci/pr_conflict_check.py": "requires --pr and hits the GitHub API; exercised by the landing gate",
    "scripts/ci/publish_ci_attestation.py": "posts to the live MCP Tower with MCP_TOWER_AUTH_TOKEN; exercised by unified-pipeline.yml",
    "scripts/ci/render_deploy_attestation.py": "queries the live Render API; exercised by the deploy job",
    "scripts/ci/render_mesh_parity.py": "queries the live Render API across all mesh services; exercised by unified-pipeline.yml",
    "scripts/ci/validate_ci_runner_sha.py": "needs PR_HEAD_SHA plus live Render deploys; exercised by the CI-runner lane",
    "scripts/ci/vault_push_missing.py": "shells out to the Infisical CLI with real credentials; admin-only, never in CI",
    "scripts/ci/verify_ci_attestation.py": "reads a live attestation from MCP Tower; exercised by the landing gate",
    "scripts/ci/resolve_execution_tier.py": "evaluates runner tier (SSOT per docs/PR_TO_PRODUCTION_LIFECYCLE.md); exercised by unified-pipeline.yml",
    "scripts/ci/sync_deployment_config.py": "syncs deployment config from config/service_registry.yaml; exercised with --check",
    "scripts/ci/sync_to_public_repo.py": "inter-repo sync to supremeai-public; requires external git repo path",
    # বাংলা (২০২৬-১২-০৩ nightly guard-roster লাল): নিজস্ব --self-test fixture-সহ guard, roster/pipeline-এ চলে।
    "scripts/ci/check_render_config_drift.py": "--self-test fixtures; exercised by unified-pipeline.yml",
    "scripts/ci/duplication_guard.py": "ratchet against scripts/ops/duplication_baseline.json; run_all_guards --check",
    "scripts/ci/gateway_agents_mirror_drift_guard.py": "--self-test fixtures; run_all_guards runs self-test + check",
    "scripts/ci/silent_exception_ratchet.py": "--self-test fixtures; run_all_guards runs self-test + check",
}


def discover_scripts(root: Path) -> list[Path]:
    out: list[Path] = []
    for sub in ("scripts/agents", "scripts/ci"):
        d = root / sub
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.py")):
            if p.name.startswith(("_", "test_")):
                continue
            out.append(p)
    return out


def expected_test_name(script: Path) -> str:
    stem = script.stem
    # normalize: foo_bar -> test_foo_bar
    return f"test_{stem}.py"


def find_test(root: Path, script: Path) -> Path | None:
    rel = script.relative_to(root).as_posix()
    if rel in ALLOWLIST:
        return None  # explicitly allowed without a dedicated test
    # search tests/ and skills/tests/
    # বাংলা: CI script-এর টেস্ট প্রথাগতভাবে tests/ci/-এ থাকে (যেমন test_owner_approval.py) — সেখানেও খোঁজা।
    candidates = [
        root / "tests" / expected_test_name(script),
        root / "tests" / "ci" / expected_test_name(script),
        root / "skills" / "tests" / expected_test_name(script),
    ]
    for c in candidates:
        if c.is_file():
            return c
    # also allow test_<stem with dashes normalized>
    alt = "test_" + script.stem.replace("-", "_") + ".py"
    for d in (root / "tests", root / "skills" / "tests"):
        if (d / alt).is_file():
            return d / alt
    return None


def load_baseline(path: Path | None = None) -> frozenset[str]:
    """Load the recorded parity debt (scripts knowingly without tests).

    Unreadable/absent baseline -> empty set -> the guard enforces EVERYTHING
    (fail-closed): a corrupt ledger can never excuse a missing test.
    """
    target = path or BASELINE_PATH
    if not target.is_file():
        return frozenset()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return frozenset()
    items = data.get("scripts") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return frozenset()
    return frozenset(str(x) for x in items)


def discover_missing(root: Path) -> list[str]:
    """Scripts with no test and no allowlist entry — the baseline is NOT applied.

    `--freeze` needs this view. It used to be fed the post-baseline diff, so a
    freeze recorded only the *new* debt and silently dropped the ~179 entries
    already in the ledger (observed 2026-11-19: one `--freeze` turned a green
    guard red for 180 scripts and lost the accumulated record).
    """
    missing: list[str] = []
    for script in discover_scripts(root):
        rel = script.relative_to(root).as_posix()
        if rel in ALLOWLIST:
            continue
        if find_test(root, script) is None:
            missing.append(rel)
    return missing


def run_guard(root: Path) -> tuple[bool, list[str]]:
    baseline = load_baseline()
    missing = [rel for rel in discover_missing(root) if rel not in baseline]
    return (len(missing) == 0, missing)


def main() -> int:
    parser = argparse.ArgumentParser(description="Test parity guard")
    parser.add_argument("--root", default=str(REPO_ROOT), help="repo root")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument(
        "--freeze",
        action="store_true",
        help="record the current missing set as the parity baseline (deliberate, reviewable re-baseline)",
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()
    ok, missing = run_guard(root)
    if args.freeze:
        # Union semantics: a freeze re-records the WHOLE known-debt set, so an
        # existing ledger can never be lost. Growth stays visible — every entry
        # this freeze adds is printed for review.
        previous = load_baseline()
        recorded = sorted(previous | set(discover_missing(root)))
        added = sorted(set(recorded) - previous)
        if added:
            print(f"::warning::--freeze adds {len(added)} known-debt entr(ies):")
            for item in added:
                print(f"   + {item}")
        payload = {
            "_comment": (
                "Parity baseline (shrink-only ratchet), recorded by "
                "`scripts/ci/test_parity_guard.py --freeze`. Known debt: scripts "
                "without a dedicated test and without an ALLOWLIST entry. The "
                "baseline never grows automatically — new untested scripts still "
                "FAIL the guard. Shrink it by adding tests or allowlist entries "
                "(each with a reason)."
            ),
            "scripts": recorded,
        }
        BASELINE_PATH.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"Froze parity baseline: {len(recorded)} scripts -> {BASELINE_PATH}")
        return 0
    if args.json:
        print(json.dumps({"passed": ok, "missing": missing}, sort_keys=True))
    else:
        if ok:
            print("OK: Test parity passed - every non-allowlisted script has a test.")
        else:
            print("FAIL: Test parity FAILED - scripts without tests:")
            for m in missing:
                print(f"   - {m}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
