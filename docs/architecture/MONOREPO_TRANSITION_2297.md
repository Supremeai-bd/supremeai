# Monorepo transition inventory — issue #2297, phase 1

Status: **proposed, not an approved folder move**. Snapshot inspected on 2026-12-14:
`supremeai` main `3925651db4e7609abd8283468ad5b0ed83ca14f7`;
`supremeai-public` main `adc023083eef9995ef53f21179fac28e4bee5bb7`.
Both repositories were publicly cloneable at inspection. Re-check visibility, revisions,
open PRs and ownership before each phase. The owner column names responsibility areas,
not assigned people; repository CODEOWNERS remains the review authority.

## Existing runtime and trust boundaries

| Responsibility area | Current home | Entrypoint / deployment evidence | Owner assignment | Trust / sync disposition |
|---|---|---|---|---|
| Core | `core/`, `core/api/` | `core/main.py`; inspect service configuration before moves | Core owner **TBD** | Core authority; no wholesale public export |
| Gateway | `gateway/` | `gateway/service/app.py`, `gateway/Dockerfile`, `render.yaml` | Gateway owner **TBD** | Authentication and gateway boundary; not client source |
| Browser / scraper | `browser/`, `core/services/scraper/` | `browser/main.py`, `browser/Dockerfile`; scraper compatibility exports | Browser owner **TBD** | Browser runtime and compatibility imports require independent validation |
| MCP Tower | `infrastructure/mcp-control-plane/` | `src/http_server.ts`; `render.yaml` rootDir | Tower owner **TBD** | Control-plane permissions and secrets remain privileged |
| Public client snapshot | `public-mirror/` | `scripts/ops/public_mirror_sync.py` | Client/sync owner **TBD** | Transitional partial mirror; approved Studio paths only, via protected PRs |
| Knowledge intake | `scripts/ci/collect_public_knowledge.py` | GitHub / local collector; future `knowledge-inbox/public/` is not yet on this snapshot | Knowledge owner **TBD** | Public packets are untrusted; quarantine is not promotion |
| Wire contracts | `api-schemas/`, `public-mirror/packages/contracts/` | `api-schemas/gateway.openapi.yaml` | Contract owner **TBD** | Source/generator ownership unresolved; no assumed blanket two-way sync |
| CI / deployment | `.github/`, `scripts/ci/`, `render.yaml`, `infrastructure/` | `.github/workflows/unified-pipeline.yml` | CI/deploy owner **TBD** | Repo-specific credentials and trust lanes; preserve required checks |

Feature paths and review entrypoints: [feature catalog](../features/README.md).
This is a navigation inventory, not proof that every route is deployed or every file
is an authoritative implementation.

## Proposed target — decision pending

A possible long-term layout groups client apps under `apps/`, independently deployed
runtimes under `services/`, reviewed reusable contracts/packages under `packages/`,
and operations under `infrastructure/`, `tooling/`, `config/`, `docs/` and `tests/`.
Keep `.github/` and platform-required configuration at their required locations.
Do not rename `public-mirror/` or move production packages in phase 1. The target is
not a migration authorization; owner review must settle service boundaries, target
paths and delivery for Python, Node, containers and the second Git repository first.

## Dependency and compatibility assessment required before moves

1. Record current Python package imports, dynamic imports, CLI entrypoints, container
   working directories, dependency installation, Render paths and workflow references.
2. Inventory Public consumers and contract generators; agree source, generated output
   and the pinned projection before choosing a direction. Similar names do not prove
   semantic duplication or common ownership.
3. A domain owner must identify the canonical implementation and any temporary
   compatibility shim. Test old and new imports and explicitly date shim retirement.
4. For each move, preserve security gates, secret boundaries and repo-specific CI;
   validate builds/boot, affected tests and deployment configuration. Do not modify
   generated module-map baselines simply to make a move pass.
5. Stop on unresolved collisions, missing test/platform evidence or concurrent
   sync writers. Do not overwrite Core-only paths or copy untrusted code to production.

## Cross-repository lanes and open decisions

- Studio candidate: Public client tree and Core `public-mirror/`; proposed future
  two-way *protected PR* sync applies only to explicitly reviewed paths.
- Knowledge: Public `knowledge-share/` to Core `knowledge-inbox/public/` only;
  validation, staging and authorized promotion are separate.
- Repo-specific workflow, deployment and secret configuration are not blanket-synced.
- Decide per-path owner, allowed direction and conflict/delete policy in the Phase 1
  candidate manifest (#2296). The two-way engine, full candidate snapshot, owner
  assignments, production promotion gate and target-folder rename remain unimplemented
  by this document. Reconcile #2293/#2294 and the `test`-target CI constraint before
  relying on those PRs.

## Phase handoff and rollback

For each implementation phase, pin source/base SHA, check for concurrent work, build
locally, run focused and relevant guard/boot checks, then push one reviewable branch
and publish commands/results, missing tests, compatibility and rollback in its PR.
A rollback must restore both code and runtime configuration; revert a coordinated PR
only after checking data migration and deployment effects. Phase 1 changes documentation
and its link validation only; it changes no runtime paths, permissions or sync policy.

## Folder-work assignment and path decision record (follow-up, 2026-12-14)

This follow-up concerns folder reorganization only. It is **not an ADR approval,
a public-surface expansion, or sync readiness**. The machine-readable path/role
proposal is [`config/ci/reorg_2297_ownership_manifest.json`](../../config/ci/reorg_2297_ownership_manifest.json).
It records responsibility areas, not assigned people. Owner acceptance and the
security/boundary review are pending. Values are proposals, not automatic moves.

### Independent workstreams and merge dependencies

| Agent | Workstream | Exclusive implementation focus | Handoff / gates |
|---|---|---|---|
| 1 | Architecture | This manifest, ownership, compatibility and boundary review | Map is a proposal; owner and security reviewers approve individual destinations. |
| 2 | Contracts | Schema source, generators, consumers and package layout | Keep existing contract URLs and consumer resolution until migration is proven; coordinate generated artifacts with 8. |
| 3 | Core domain | Domain-owned modules, existing candidate branches and compatibility shims | Coordinate edits to Core with 4; avoid treating duplicate basename or unused import as proof of equivalence. |
| 4 | Core runtime | Core launcher, image context and proposed service path | Complete import/build/boot audit in parallel; integrate 3's approved result before final move. |
| 5 | Gateway and browser | Each service's launcher, image, import and dependency boundaries | Each independently deployable; shared deployment changes must be coordinated with 6 and 8. |
| 6 | Tower and infrastructure | Tower runtime, infrastructure ownership and deployment wiring | Render uses a Node rootDir; Dockerfile exists but is not evidence Render uses it. Coordinate shared `render.yaml`. |
| 7 | Tooling and config | Safe CI/dev/ops organization and non-secret config | Keep `.github/` root; preserve trusted-base loading, authority lists and all security gates. |
| 8 | Integration | Combined imports, tests, CI, deployment review, docs and rollback | Prepare tests now; final integration depends on the other workstreams. |

Each branch must remain reviewable and preserve existing paths where needed.
Shared `render.yaml`, generated maps/baselines, trusted CI guard code and shared
consumers can be touched by more than one workstream only with coordination;
rebase and rerun the affected tests after each accepted change. No workstream may
assume its branch-only generated baseline represents the combined result.

### Verified deployment facts and open questions

- Gateway: `render.yaml` selects `gateway/Dockerfile` with repository-root context;
  that Dockerfile copies `gateway/`, `core/` and the Infisical bootstrap, and starts
  `gateway.service.app:app`. Preserve all three copy inputs and fail-closed startup.
- Browser: `render.yaml` uses `browser/Dockerfile`, context `browser/`; the image
  copies flat `*.py` and starts `main:app`. A shared Core import is not available
  merely because a checkout has one.
- Core: `core/Dockerfile` copies the Core build context to `/app` and `/opt/core`,
  starting `python main.py`. Its deployment configuration is not established by
  `render.yaml`; verify the actual dashboard/build context before changing it.
- Tower: `render.yaml` specifies `rootDir: infrastructure/mcp-control-plane` and
  a relative `../../scripts/runtime/infisical_bootstrap.py` start command. Preserve
  the relative resolution and actual package entrypoint; verify platform behavior.
- The stable Gateway external spec is `api-schemas/gateway.openapi.yaml`; the
  authoritative owner of every other contract and cross-language delivery are open.
  Existing API schemas have runtime, workflow, fixture and external consumers.

### Boundary review is a precondition, not a bypass

At the pinned base, `scripts/ci/boundary_sanitization_guard.py --files` reports
unapproved surfaces for some existing root modules as well as proposed destinations
such as `tooling/`, `core/errors/`, `core/deployment/` and `core/knowledge/`.
Tracked files alone do not authorize public exposure of a new path. Individual
workstreams must run the changed-file boundary scan and route findings for owner and
security review; do not expand a whole subtree, disable a check, or interpret a
reported finding as proof that content is secret. The fact that this scanner flags a
path is not by itself proof that a particular GitHub workflow enforces it.

### Required handoff per implementation PR

Record source/base SHA, proposed and legacy paths, imports and entrypoints, actual
service deployment context, owner/reviewer, security-boundary findings, tests and
unavailable checks. Provide a rollback restoring both code and configuration. Use
isolated tests as evidence only for what they exercise; full CI, Docker build and
live deployment require separate evidence. `public-mirror/` rename and all sync,
snapshot and quarantine automation remain out of scope under current direction.

## R1 current-truth reconciliation (2026-12-15)

Post-`#2334` reconciliation pinned at `main` `4e8e62d10078d6a331df044531f8f69fe3152fe5`
(18 surviving `agent/*2297*` branches, merged relocations, fan-in inventory, baseline
checks, owner decision gate and per-batch rollback) is recorded in:

- Machine-readable inventory: [`config/ci/reorg_2297_r1_reconciliation.json`](../../config/ci/reorg_2297_r1_reconciliation.json)
- Dated audit report: [`docs/audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md`](../audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md)

The earlier proposal manifest [`config/ci/reorg_2297_ownership_manifest.json`](../../config/ci/reorg_2297_ownership_manifest.json)
remains unmodified and stays `proposal_only_no_ownership_or_surface_approval`.

### URL policy mirror maintenance (`DEC-2` / `REM-2`)

`core/url_policy.py` is the canonical SSRF policy; `browser/url_policy.py` is its
byte-identical copy for `dockerContext: browser` (guarded by
[`tests/test_url_policy_single_source.py`](../../tests/test_url_policy_single_source.py)).
After a reviewed change to `core/url_policy.py`, run:

```sh
python scripts/ops/sync_url_policy_mirror.py          # read-only; exits 1 on drift
python scripts/ops/sync_url_policy_mirror.py --write  # atomic byte copy (refuses symlinks)
```

### R1–R8 closeout note (2026-12-15)

Scoped R1–R8 reconciliation, final `done / retained / deferred / hold` dispositions,
the `DEC-4` compatibility window (`2026-12-15` → `2027-01-14` or 2 release cycles),
the `DEC-5` `services/` HOLD, and per-batch rollback steps are recorded in
[`docs/audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md`](../audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md)
and [`config/ci/reorg_2297_r1_reconciliation.json`](../../config/ci/reorg_2297_r1_reconciliation.json).

