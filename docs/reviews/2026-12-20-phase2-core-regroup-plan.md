# Phase 2.1 Plan — `core/` flat sprawl → domain packages

**Status:** PLAN (not yet executed). Validated 2026-12-20 against the live tree.
**Roadmap:** #2538 Phase 2.1 · **Branch:** `arena/de3954d4-supremeai` (PR #2531) — branch-locked, so batches land here.

---

## 1. Why this is safe (verified mechanism)

`scripts/ci/module_layout_guard.py` ratchets `flat_core_modules` against
`config/ci/module_layout_baseline.json`. The rule is **"বাড়লে লাল" (red if it grows)**:

- Moving a flat module **into** a package shrinks `flat_core_modules` → green (only a `note`).
- Creating a **new** flat module → red. Growing an existing module's importer count → red.
- Each baseline entry already carries the auto-generated why: *"প্যাকেজে সরানোর প্রার্থী"* (move-to-package candidate).

So the existing tooling was **built for exactly this refactor**. The guard fails closed on *growth*, not on *shrink* — Phase 2.1 moves files out, which the ratchet permits.

**Current state:** baseline records **138** flat `core/*.py` modules (actual tree: 140 top-level `.py`). Roadmap target: top-level `core/` entries **<40**.

## 2. Per-batch procedure (repeat for each domain)

Each batch = ONE domain (~5–12 files), ONE commit, guardian-gated.

1. **Collision check** — confirm the target package dir does not already exist/collide
   (e.g. `browser_*` vs existing `core/browser`, `config_*` vs `core/config.py`/`configuration/`).
   Create `core/<domain>/__init__.py` only if truly new.
2. **Move** — `git mv core/X.py core/<domain>/X.py` (preserves history).
3. **Rewrite importers** — across the whole repo (not just `core/`) rewrite:
   `core.X` → `core.<domain>.X`, `from core import X` → `from core.<domain> import X`.
   Also catch **script-mode `sys.path` inserts** (the guard tracks `sys_path_mutations`)
   and bare-name imports inside `tests/` (`sys.path.insert(0, …)` then `import X`).
4. **Regenerate baseline** — `python scripts/ci/module_layout_guard.py --update`.
5. **Verify (all must pass):**
   - `python scripts/ci/module_layout_guard.py --check` → exit 0
   - `python scripts/ci/architecture_gap_guardian.py --check` → exit 0 (no new unreachable)
   - `pytest` on the moved modules' tests + a `tests/ci` smoke
6. **Commit + push** (`arena/de3954d4-supremeai`); note in PR #2531.

## 3. Proposed domain packages (from the 138 flat files, grouped by prefix)

| Package | Source files (prefix) | ~count |
|---|---|---|
| `core/agents/` | `agent_*` | 9 |
| `core/mcp/` | `mcp_*` | 5 |
| `core/browser/` | `browser_*` ⚠ collision-check vs existing `core/browser` | 4 |
| `core/knowledge/` | `knowledge_*` | 3 |
| `core/capability/` | `capability_*` | 3 |
| `core/db/` | `db_*` | 3 |
| `core/routing/` | `task_router`, `ai_routing` (+ `intent_*` handled specially, see §4) | 2–5 |
| `core/execution/` | `execution_*`, `worker_*` | 4 |
| `core/web/` | `web_*` | 2 |
| `core/services/` | `service_*` | 2 |
| `core/secrets/` | `secret_*` | 2 |
| `core/schemas/` | `schema_*` | 2 |
| `core/prompts/` | `prompt_*` | 2 |
| `core/features/` | `feature_*` | 2 |
| `core/code/` | `code_*` | 2 |
| `core/infra/` (or keep flat) | singletons: `version`, `url`, `upload`, `tower`, `tool`, `target`, `swarm`, `state`, `startup`, `social`, `skill`, `sentinel`, `selfcheck`, `search`, `scheduled`, `shutdown`, `user`, `universal`, `unified`, `app_*` | ~25 |

Moving the coherent groups above removes ~75 of the 138 flat modules. The remaining
singletons either form small packages (`core/infra/`) or stay flat intentionally — both
keep the top-level entry count under 40.

## 4. Explicit exclusions / cautions

- **`intent_router.py` / `intent_router_v2.py` (top-level, 6-line BC aliases)** — DO NOT move.
  They are `sys.modules` aliases pointing at `core.routing.intent_router(_v2)` (verified).
  Moving breaks the alias chain. Leave them; they are already minimal.
- **`config_*` flat files** — verify against `core/config.py` (Settings) and `core/configuration/`
  (helpers) before grouping; risk of name collision with the intentional code/data split.
- **`browser_*` vs `core/browser`** — confirm the existing package structure before creating `core/browser/`.
- **Dynamic importers** — `sys_path_mutations` (script-mode `sys.path.insert`) won't auto-rewrite;
  grep those explicitly per batch.
- **Tests** — many `tests/**` files do `sys.path.insert(0, …)` then `import X` by bare name;
  must be updated or they break at import time.

## 5. Suggested execution order (lowest risk first)

1. **Batch 1 — `core/agents/`** (`agent_*`, 9 files): largest coherent group, all are
   `agent_*`-prefixed so collision risk is low (verify `core/agents` doesn't already own these names).
2. Batch 2 — `core/mcp/` (`mcp_*`, 5).
3. Batch 3 — `core/knowledge/` + `core/capability/` (6).
4. Batch 4 — `core/execution/` + `core/workers/` (4).
5. … continue domain-by-domain … 
6. Final — `core/infra/` for singletons; leave intentional flats.

## 6. Done criteria

- `flat_core_modules` in `config/ci/module_layout_baseline.json`: **138 → <40**.
- Top-level `core/` entries: **<40** (roadmap target).
- Both `module_layout_guard.py --check` and `architecture_gap_guardian.py --check` stay green
  after every batch.

## 7. Scope note (branch lock)

This branch is the head of PR #2531. Phase 2.1 batches will be committed here, expanding
PR #2531's scope. Each batch is a separate, guardian-verified commit so review stays incremental.
If a separate PR is preferred, that requires a new branch — currently not permitted by the
session's branch lock, so batches fold into #2531 with a dedicated "Phase 2.1" section.
