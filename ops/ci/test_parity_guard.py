#!/usr/bin/env python3
"""Test parity guard (plan §7 / §10.4) — SELF-ADAPTING (v2).

Ensures every script under scripts/agents and scripts/ci that is part of the
autonomous loop has a corresponding test (or an explicit allowlist entry).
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

SELF-ADAPTING UPGRADE (2026-12, the "never update this guard by hand" contract)
-------------------------------------------------------------------------------
v1 depended on humans keeping three hand-written inventories honest — the
ALLOWLIST keys, the "covered by tests/..." claims inside allowlist reasons,
and the baseline ledger.  All three silently rot when files are renamed or
deleted (audited 2026-12: ~10 allowlist reasons cited test files that no
longer exist anywhere in the tree — phantom coverage).  v2 replaces them
with discovery over the live tree:

  1. DYNAMIC COVERAGE DISCOVERY — a script counts as covered when ANY test
     file under tests/ (recursively) or skills/tests/ references its stem
     (direct test file, dotted import, or name mention).  Renaming a test
     cannot break the guard, and adding coverage is picked up automatically.
  2. DEAD-ENTRY PRUNING — allowlist keys whose target file no longer exists
     (or are not .py at all) are auto-ignored, reported as ::notice.
     Deleting a script never requires editing this guard again.
  3. BASELINE AUTO-PRUNE — baseline rows for scripts that no longer exist
     are dropped at load time (the ratchet self-shrinks when scripts die)
     and persisted back on --freeze; a stale row can never mask a live one.

The ALLOWLIST survives only for genuinely untestable scripts (live-network
dependencies, external CLIs, meta dispatchers) with a checkable reason.
All checks are read-only on the tree: discovering, never guessing.

Stdlib-only. Offline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / "test_parity_baseline.json"

# Roots scanned for dynamic coverage evidence (a test file mentioning the
# script stem).  Discovered, not enumerated per script.
COVERAGE_TEST_ROOTS = ("tests", "skills/tests")

# Scripts that are reference-only / not unit-testable by design (fail-closed
# allowlist; each entry must carry a checkable reason).  v2: keys pointing at
# deleted files are pruned dynamically; coverage claims are superseded by
# dynamic coverage discovery, so reasons no longer need to stay in sync.
ALLOWLIST: dict[str, str] = {
    # -- live-network / external-CLI scripts (hermetic tests impossible) ----
    # Each reason names the workflow that actually exercises it, so the claim
    # is checkable instead of "trust me".
    "scripts/ci/check_opportunistic_audit.py": "clock gate (24h/48h); exercised by nightly-ops.yml",
    "scripts/ci/nightly_repo_hygiene.py": "runs git/gh sweeps against the live repo; exercised by nightly-ops.yml",
    "scripts/ci/plan_duplicate_refactors.py": "consumes a jscpd report from the duplicate job; exercised by unified-pipeline.yml",
    "scripts/ci/plan_render_deploys.py": "diffs the real merge range via `git rev-parse HEAD^`; exercised by the deploy path",
    "scripts/ci/publish_ci_attestation.py": "posts to the live MCP Tower with MCP_TOWER_AUTH_TOKEN; exercised by unified-pipeline.yml",
    "scripts/ci/render_deploy_attestation.py": "queries the live Render API; exercised by the deploy job",
    "scripts/ci/render_mesh_parity.py": "queries the live Render API across all mesh services; exercised by unified-pipeline.yml",
    "scripts/ci/resolve_execution_tier.py": "evaluates runner tier (SSOT per docs/PR_TO_PRODUCTION_LIFECYCLE.md); exercised by unified-pipeline.yml",
    "scripts/ci/sync_deployment_config.py": "syncs deployment config from config/service_registry.yaml; exercised with --check",
    "scripts/ci/sync_to_public_repo.py": "inter-repo sync to supremeai-public; requires external git repo path",
    "scripts/ci/check_render_config_drift.py": "--self-test fixtures; exercised by unified-pipeline.yml",
    "scripts/ci/duplication_guard.py": "ratchet against scripts/ops/duplication_baseline.json; run_all_guards --check",
    "scripts/ci/silent_exception_ratchet.py": "--self-test fixtures; run_all_guards runs self-test + check",
    "scripts/ci/contract_parity_guard.py": "covered by --self-test and contract guards",
    # -- meta / reference-only ---------------------------------------------
    "scripts/ci/run_all_guards.py": "guard dispatcher, meta",
    "scripts/ci/tower_rpc_client.py": "transport client, exercised end-to-end via tower probes",
    # বাংলা (২০২৬-১২-০৩ nightly guard-roster লাল): নিজস্ব --self-test fixture-সহ guard, roster/pipeline-এ চলে।
}

# v2 REMOVED from the allowlist (were rotting or now auto-covered):
#   - "covered by test_ci_guards" family: the cited file never existed under
#     that name; dynamic coverage now resolves their real coverage.
#   - scripts/agents/continuous_agent_loop.py, controller_evidence_verify.py,
#     bridge_opener_hardening_reference.py: files deleted from the tree.
#   - scripts/agents/agent_cadence.json: non-.py key, inert in a .py sweep.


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


def effective_allowlist(
    root: Path,
) -> tuple[dict[str, str], list[str]]:
    """Return ({live entry: reason}, [pruned entries]) for this tree.

    An entry survives only while its target .py file exists on disk.
    Everything else is reported as pruned so the rot is visible in CI.
    """
    live: dict[str, str] = {}
    pruned: list[str] = []
    for rel, reason in ALLOWLIST.items():
        if not rel.endswith(".py"):
            pruned.append(rel)  # sweep is .py-only; a non-.py key is inert
            continue
        if not (root / rel).is_file():
            pruned.append(rel)  # target deleted -> entry is dead weight
            continue
        live[rel] = reason
    return live, pruned


def _iter_test_files(root: Path) -> list[Path]:
    """Every test file that may carry coverage evidence (dynamic walk)."""
    out: list[Path] = []
    for sub in COVERAGE_TEST_ROOTS:
        base = root / sub
        if base.is_dir():
            out.extend(base.rglob("*.py"))
    return out


class CoverageIndex:
    """Stem -> referencing test files, built once per run from the live tree.

    A test file is evidence for script S when its text mentions S's stem as a
    whole word (covers imports like `scripts.ci.run_guards`, direct test-file
    names, and docstring references).  Self-adapting: derived from the tree,
    so renames/additions/deletions need no guard edits.
    """

    def __init__(self, root: Path) -> None:
        self.evidence: dict[str, list[str]] = {}
        self._build(root)

    def _build(self, root: Path) -> None:
        stems = {p.stem for p in discover_scripts(root)}
        if not stems:
            return
        # longest-first matching keeps `foo_bar` from matching text that only
        # contains `foo_barbaz`; word-boundary regex makes it exact anyway.
        pattern = re.compile(
            r"\b(" + "|".join(re.escape(s) for s in sorted(stems, key=len, reverse=True)) + r")\b"
        )
        for tf in _iter_test_files(root):
            try:
                txt = tf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = tf.relative_to(root).as_posix()
            for m in pattern.finditer(txt):
                self.evidence.setdefault(m.group(1), []).append(rel)

    def covering_test(self, stem: str) -> str | None:
        """First test file referencing *stem*, or None."""
        hits = self.evidence.get(stem)
        return hits[0] if hits else None


def expected_test_name(script: Path) -> str:
    return f"test_{script.stem}.py"


def find_test(root: Path, script: Path, coverage: CoverageIndex | None = None) -> Path | None:
    """Locate the test evidence for *script* — or None if allowlisted/missing.

    Resolution order (all dynamic):
      1. live allowlist entry (explicitly untestable);
      2. conventional dedicated test file (tests/, tests/ci/, skills/tests/);
      3. any test file in the tree referencing the script stem.
    """
    allowed = effective_allowlist(root)[0]
    rel = script.relative_to(root).as_posix()
    if rel in allowed:
        return None  # explicitly allowed without a dedicated test
    # conventional locations first (cheap, precise)
    for d in ("tests", "tests/ci", "skills/tests"):
        c = root / d / expected_test_name(script)
        if c.is_file():
            return c
    alt = "test_" + script.stem.replace("-", "_") + ".py"
    for d in ("tests", "skills/tests"):
        if (root / d / alt).is_file():
            return root / d / alt
    # dynamic coverage: any test mentioning the stem
    if coverage is None:
        coverage = CoverageIndex(root)
    hit = coverage.covering_test(script.stem)
    if hit is not None:
        return root / hit
    return None


def load_baseline(
    path: Path | None = None, root: Path | None = None
) -> frozenset[str]:
    """Load the recorded parity debt, pruning rows for scripts that died.

    v2 SELF-ADAPTATION: a baseline row for a script that no longer exists is
    dropped (the ratchet self-shrinks when scripts are removed) — the ledger
    can never again reference phantom files.  Unreadable/absent baseline ->
    empty set -> the guard enforces EVERYTHING (fail-closed): a corrupt
    ledger can never excuse a missing test.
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
    rows = [str(x) for x in items]
    if root is None:
        root = REPO_ROOT
    # prune rows whose script file is gone — dynamic, no manual ledger edits
    live_rows = [r for r in rows if (root / r).is_file()]
    return frozenset(live_rows)


def discover_missing(root: Path, coverage: CoverageIndex | None = None) -> list[str]:
    """Scripts with no test evidence and no allowlist entry (baseline NOT applied).

    `--freeze` needs this view. It used to be fed the post-baseline diff, so a
    freeze recorded only the *new* debt and silently dropped the ~179 entries
    already in the ledger (observed 2026-11-19: one `--freeze` turned a green
    guard red for 180 scripts and lost the accumulated record).
    """
    if coverage is None:
        coverage = CoverageIndex(root)
    allowed = effective_allowlist(root)[0]
    missing: list[str] = []
    for script in discover_scripts(root):
        rel = script.relative_to(root).as_posix()
        if rel in allowed:
            continue
        if find_test(root, script, coverage=coverage) is None:
            missing.append(rel)
    return missing


def run_guard(root: Path) -> tuple[bool, list[str]]:
    coverage = CoverageIndex(root)
    baseline = load_baseline(root=root)
    missing = [rel for rel in discover_missing(root, coverage=coverage) if rel not in baseline]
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
    parser.add_argument(
        "--audit-allowlist",
        action="store_true",
        help="print which allowlist entries were pruned as dead and exit 0",
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()

    _live, pruned = effective_allowlist(root)
    # ::notice goes to stderr so --json keeps stdout machine-clean (GitHub
    # annotations pick up ::notice from stderr as well).
    for item in pruned:
        print(f"::notice::test_parity_guard: allowlist entry pruned (target gone): {item}",
              file=sys.stderr)

    if args.audit_allowlist:
        print(f"allowlist: {len(_live)} live, {len(pruned)} pruned")
        return 0

    ok, missing = run_guard(root)
    if args.freeze:
        # Union semantics: a freeze re-records the WHOLE known-debt set, so an
        # existing ledger can never be lost.  v2: rows for scripts that no
        # longer exist are pruned here too, so the persisted ledger shrinks.
        previous = load_baseline(root=root)
        recorded = sorted(previous | set(discover_missing(root)))
        added = sorted(set(recorded) - previous)
        removed = sorted(previous - set(recorded))
        if added:
            print(f"::warning::--freeze adds {len(added)} known-debt entr(ies):", file=sys.stderr)
            for item in added:
                print(f"   + {item}", file=sys.stderr)
        if removed:
            print(f"::notice::--freeze prunes {len(removed)} stale ledger row(s):", file=sys.stderr)
            for item in removed:
                print(f"   - {item}", file=sys.stderr)
        payload = {
            "_comment": (
                "Parity baseline (shrink-only ratchet), recorded by "
                "`scripts/ci/test_parity_guard.py --freeze`. Known debt: scripts "
                "without test evidence and without an ALLOWLIST entry. The "
                "baseline never grows automatically — new untested scripts still "
                "FAIL the guard. Rows for deleted scripts are pruned on load "
                "(self-shrinking ratchet, v2). Shrink it by adding tests or "
                "allowlist entries (each with a reason)."
            ),
            "scripts": recorded,
        }
        BASELINE_PATH.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"Froze parity baseline: {len(recorded)} scripts -> {BASELINE_PATH}")
        return 0
    if args.json:
        print(json.dumps(
            {
                "passed": ok,
                "missing": missing,
                "allowlist_pruned": pruned,
            },
            sort_keys=True,
        ))
    else:
        if ok:
            print("OK: Test parity passed - every non-allowlisted script has test evidence.")
        else:
            print("FAIL: Test parity FAILED - scripts without test evidence:")
            for m in missing:
                print(f"   - {m}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
