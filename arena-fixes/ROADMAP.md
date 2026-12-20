# Full Fix Roadmap — post-#2567 (updated 2026-12-20)

## A. যা ইতিমধ্যে শেষ (done)

| Item | Status |
|------|--------|
| #2567 restructure chain | **MERGED**: #2569 → #2573 → #2570 → #2571 → #2575 (today, 19:32–21:18 UTC) |
| known-red 14 entries | **ROOT-CAUSE FIXED, `known_red=[]`** (#2375 slice, today) — policy: debt only shrinks |
| #2576 (port of workspace commit `4407fd00` onto main paths, 20 files) | **GREEN — ready to merge** |
| Verified fix patches for the 3 wave PRs | `arena-fixes/pr2569|pr2570|pr2571-*.patch` (PRs merged without them → see gap C) |

## B. main-এ এখন যা ভাঙা (verified locally on a fresh `origin/main` extract)

| # | Red | Evidence | Impact |
|---|-----|----------|--------|
| 1 | `config/ci/pr-battery.args` still lists `core/…`, `gateway/…` (0 `apps/` paths) | `pytest @config/ci/pr-battery.args` → exit 4, `file or directory not found: core/tests/test_audit_regressions.py` | **Tier-2 battery dead on main** (or false-green if wrapper tolerates) |
| 2 | `tests/test_render_trigger_deploy_contract.py:34` → `REPO_ROOT / "scripts" / "lib"` (moved to `ops/lib`) | `ModuleNotFoundError: render_client` during guards collection | **Tier-1 guards step RED** (collection interrupted, 0 tests ran) |
| 3 | `apps/gateway/tests/conftest.py:46` — `_FIXTURES = parents[2] / "tests" / "fixtures"` (needs `parents[3]`) | `ImportError while loading conftest … _load_fixture_module("no_live_github")` | **every `apps/gateway` test errors** |
| 4 | Public Mirror Sync job failing | run `50681658532` → job failure; all downstream jobs skipped | workflow RED; Tier-1 **skipped** on latest main runs → merges happening unverified |
| 5 | Stale `scripts.*` imports left in `tests/` (not covered by #2577's ops/-only scope) | collection errors: `tests/test_maintainability_guards.py` (`scripts.ci.architecture_gap_guardian`), `tests/test_workflow_annotation_summary_parity.py` (`scripts/ci/workflow_annotation_summary.py`), `tests/test_jscpd_baseline_cache.py` (`detect_new_duplicates` via old sys.path) | guards/fast-suite RED whenever those run |

## C. Gap: verified fixes that never landed

The wave PRs merged from **unpatched** branches. Diff of the verified batch-3 tree
(`/tmp/pr2571`, battery+guards green) vs current main: **933 files differ**, by area:

```
ops/ 318 · tests/ 368 (tests/ci 135) · apps/core 89 · docs 63 · .github 24
config 18 · apps/gateway 13 · infra 12 · skills 10 · apps/browser 5 · root/misc ~9
```

Partial ports already exist as open PRs: **#2574** (100 files, relocation mapping +
baselines), **#2577** (36 ops files, `scripts.*`→`ops.*`), **#2576** (20 files, green).
Everything else = still to port (source of truth: the three patches in `arena-fixes/`).

## D. Phases (in order)

### Phase 1 — main CI পুনরুদ্ধার (P0, unblocks everything)
1. Rewrite `config/ci/pr-battery.args` to `apps/…` paths (fixed copy exists in
   `arena-fixes/pr2570-batch2-fixes.patch` / `pr2571-…`).
2. `tests/test_render_trigger_deploy_contract.py`: `"scripts" / "lib"` → `"ops" / "lib"`.
3. `apps/gateway/tests/conftest.py`: `parents[2]` → `parents[3]`.
4. Merge **#2576** (already green; carries the16 workspace fixes + `context_compiler`).
5. Diagnose Public Mirror Sync failure (secrets/env vs code — #2576 touches
   `ops/ops/public_mirror_sync.py`; re-check after merge).
6. Gate: a push to main with **Tier-1 + Tier-2 both green** (not skipped).

### Phase 2 — open PRs (P1)
| PR | Scope | Failing checks now | Action |
|----|-------|--------------------|--------|
| #2576 | 20 files (workspace-fix port) | none | **merge immediately** |
| #2577 | 36 ops files (`scripts.*`→`ops.*`) | Tier-1, battery | fix its failures after Phase 1 (battery args on its branch + any test impact); re-run |
| #2574 | 100 files (relocation-aware mapping, baselines: `import_time_ratchet`, `service_registry`, `openapi_parity_baseline`, …) | Tier-1, battery, **Edge-Gateway TS gate** | biggest port — fix TS gate separately, then re-run; fill its missing files from `arena-fixes` (it does **not** cover battery-args / render_trigger / conftest) |
| #2568 | mirror sync (74 files) | Tier-1, battery | after Phase 1 + mirror-sync diagnosis (its Tier failures likely inherit main's reds) |

### Phase 3 — remaining patch port (P2)
- Port the rest of `arena-fixes/pr2571-batch3-fixes.patch` (+ pr2570 leftovers) onto
  main, priority order:
  1. files that **error at collection** (tests/ stale paths — sample in B5),
  2. files the **battery** lane runs (`config/ci/pr-battery.args` members),
  3. guards/roster/`ops/` self-tests,
  4. docs/config cosmetics.
- Alternatively fold into #2574/#2577 if those PRs expand scope — but every batch must
  re-verify: guards (from main's own `ci-pr.yml`) + battery + `pytest --collect-only`
  = 0 new errors.

### Phase 4 — full-suite re-baseline (P3, was deferred — now unblocks)
1. Fresh full serial suite on green main → new failed-files list (the old 46-file /
   17-cause list is **pre-restructure**; #2375 already emptied known-red).
2. Fix remaining failures **by root cause** — never by weakening tests
   (production/CI config is the regression when they disagree).
3. Refresh `config/ci/full-suite-baseline.json` via ratchet `--write-current`
   **only when green**; `known_red` stays `[]` (only-shrink).

### Phase 5 — leave-alone (documented, do not chase)
- `if: false` sites in `_nightly-db-security.yml` / `_nightly-tests.yml` (#2372).
- `core/mcp_policy*` watch-filter entries (absent on main too).
- heal / `execution_adapters` orphans (c0154459), `label_usage` `.git-less` artifact,
  `RUNNER_TEMP/…`, `google/osv-scanner-action/…` (env artifacts, pass in CI).
- old-workspace red list (13 files) — superseded by Phase 4's fresh baseline.

## E. Definition of done
- main: Tier-1 + Tier-2 green on a real push (not skipped), Public Mirror Sync green
  or explicitly documented as env-blocked.
- All 4 open PRs merged or green with their own checks.
- Full suite green on post-#2567 main; `known_red=[]` preserved; baseline refreshed.
