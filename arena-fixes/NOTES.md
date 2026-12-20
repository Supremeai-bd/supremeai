# Open-PR fix delivery — #2569 / #2570 / #2571 (chain #2567)

All three PRs were analyzed and fixed against their own branches. Each patch applies
cleanly on the pristine branch head (`git apply --check` verified for all three).

## Verification status (all green)

| PR | Tree | Guards (from PR's own ci-pr.yml) | Battery (`@config/ci/pr-battery.args`) | Collect |
|----|------|----------------------------------|----------------------------------------|---------|
| #2569 batch1 | /tmp/pr2569f | **999 + 62 passed, 0 failed** | **green** (1 known env artifact: `test_edge_gateway_build_uses_a_complete_locked_install`, passes in CI — `git check-ignore` needs `.git`) | 18437 / 3 errors |
| #2570 batch2 | /tmp/pr2570 | **999 + 62 passed, 0 failed** | **green** (same 1 artifact) | 18397 / 3 errors |
| #2571 batch3 | /tmp/pr2571 | **996 + 62 passed, 0 failed** | **green** (same 1 artifact) | 18394 / 3 errors |

The 3 collect errors are pre-existing on `origin/main` (verified against a pristine
main archive): `tests/ci/test_heal_generated_conflicts.py` (script deleted in
c0154459), `tests/ci/test_label_usage_audit.py` (`git ls-files` rc128 — no `.git`
in extracted trees, passes in CI), `…/test_execution_adapters.py` (orphaned by the
same c0154459 change).

## Patch contents

- `pr2569-batch1-fixes.patch` — 13 files, ~18 KB.
  Workflow hygiene (`_nightly-registries`), golden-eval provider test, bandit
  baseline+guard, federation/nightly-hygiene guards, architecture-gap baseline
  (`unreachable_modules += ops.ci.root_layout_guard`), guard-roster literal
  (`ci-pr.yml:`), satellite/evaluation-tooling/supply-chain/tiny-brain/remediation
  tests. Roster test fix (`test_guard_roster_deps`) is the same one-liner applied
  to all three trees (it fails on main too).
- `pr2570-batch2-fixes.patch` — 61 files, ~141 KB.
  `apps/`-move fallout: conftest/locator/skills parents depths, capability-receipts
  import chain, web-grounding/phase0 string paths, deploy-chain contract in
  lockstep (registry contexts, watch/excludes, gateway Dockerfile COPY
  destinations, render.yaml, planner TOPOLOGY_FILES), `.gitignore` lock
  negations, coveragerc repoints, `config/ci/pr-battery.args` (36 → apps/ paths),
  `.github` workflow path rewrites, lifecycle/voice/audit/gap/registry test fixes.
- `pr2571-batch3-fixes.patch` — 1320 files, ~6.5 MB.
  Everything batch2 needed plus the `scripts→ops`, `infrastructure→infra` layer:
  877-file global path rewrite + 212-file context-guarded first-segment rewrite,
  capability-receipts/golden-eval/5 apps test files depth fixes, 10 per-construction
  parents fixes (curriculum etc. — blanket rewrite was reverted for these),
  bare-token `.github` rewrite (45 replacements incl. ci-pr guards step + path
  filters), `config/ci/pr-battery.args` completion, `guard_inventory.py` component
  paths + register update (dropped now-wired `priority_retry_map`, wired
  `root_layout_guard` into `run_all_guards`), boundary-sanitization registry
  (`ops`/`apps`/`public-mirror` tops + `ops`/`apps` subtrees), tiny-brain
  `_HOOK_SCRIPT` regex (+ops|apps), gap-guardian token regex + `run_*.py` globs,
  ai-memory guard SCAN_ROOTS/fixture, batch2 deploy-chain contract, infra/
  mcp-control-plane restore (367 files deleted on the branch were re-added).

Runtime junk (`.db` files, `data/…`, `memory_vault.json`, `incident_registry_state.json`)
was filtered out of every patch — those changed only because the test suite runs
against the extracted trees.

## How to apply

```sh
git checkout <pr-branch>
git apply pr25XX-…-fixes.patch
```

## Known-red / deferred (NOT fixed here, per plan)

- 14-entry known-red ratchet list (unchanged; only-shrink policy).
- Full-suite root causes (46 files / 17 causes) — deferred by the user until
  after the #2567 restructure lands.
- `core/mcp_policy*` watch-filter entries, `if: false` nightly sites (#2372) —
  documented decisions, left alone.
