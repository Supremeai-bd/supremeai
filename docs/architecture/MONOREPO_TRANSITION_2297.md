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
