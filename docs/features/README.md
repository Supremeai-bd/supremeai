# Feature navigation — current paths

This catalog is an initial navigation aid for #2297, not a complete deployment or
security inventory. Paths are relative to this document. Named ownership roles are
unassigned until an owner accepts them; see repository CODEOWNERS for review.
Current paths below describe the Core repository at phase-1 inspection. The Public
repository is separate; `public-mirror/` is an incomplete transitional projection.

## Core and agents

- Responsibility area: Core / agents; owner **TBD**.
- Core entrypoint: [core/main.py](../../core/main.py).
- Agent API route: [core/api/routes/agents.py](../../core/api/routes/agents.py).
- Module inventory and ratchet: [module map](../architecture/MODULE_MAP.md),
  [guard](../../scripts/ci/module_layout_guard.py),
  [guard tests](../../tests/ci/test_module_layout_guard.py).
- Import boundaries: [import-linter configuration](../../.importlinter).
- Before modifying: identify the actual entrypoint and consumers; a route file alone
  does not establish deployment, authority or runtime registration.

## Gateway and administrative authentication

- Responsibility area: Gateway / security; owner **TBD**.
- Entrypoint and image: [gateway app](../../gateway/service/app.py),
  [Dockerfile](../../gateway/Dockerfile), [Render configuration](../../render.yaml).
- Admin authentication implementation: [admin_auth.py](../../gateway/service/admin_auth.py).
- Current scan scope and exclusions: [CodeQL configuration](../../.github/codeql/codeql-config.yml).
  A green check does not establish coverage for an excluded file; review changes to
  authentication with an appropriate independent security review and test plan.
- Gateway contract candidate: [OpenAPI schema](../../api-schemas/gateway.openapi.yaml).
  Its generator and authoritative consumer relationships require verification.

## MCP Tower and client registry

- Responsibility area: Tower / identity; owner **TBD**.
- Runtime and registry: [HTTP server](../../infrastructure/mcp-control-plane/src/http_server.ts),
  [client registry](../../infrastructure/mcp-control-plane/src/policy/client-registry.ts),
  [registry store](../../infrastructure/mcp-control-plane/src/policy/client-registry.store.ts).
- Integration: [Core Tower route](../../core/api/routes/mcp_tower.py),
  [agent client](../../scripts/agents/mcp_tower_client.py).
- Relevant tests: [registry store tests](../../infrastructure/mcp-control-plane/test_client_registry_supabase_store.ts),
  [Core fail-closed tests](../../core/tests/test_mcp_tower_fail_closed.py).
- Troubleshooting: distinguish DB row, selected registry backend, hydration/cache,
  actual tool visibility and tool-call authorization. Do not assume a name-only client
  is secret; verify current access policy and avoid publishing credentials.

## Public client and cross-repository sync

- Responsibility area: Client / sync; owner **TBD**.
- Transitional Core snapshot: [public-mirror](../../public-mirror/).
- Existing sync implementation and test: [sync script](../../scripts/ops/public_mirror_sync.py),
  [tests](../../tests/ci/test_public_mirror_sync.py).
- The separate Public repository has its own `main`; this mirror is not the full
  current Public tree. An initial pinned snapshot and file disposition are tracked by
  #2296; no routine two-way sync is implied for CI, secrets, server code or every file.
- Future moves require verified projection, conflict handling, owner review and a
  rollback; preserve existing sync/patch transport until a tested replacement is ready.

## Knowledge intake

- Responsibility area: Knowledge / data trust; owner **TBD**.
- Intake: [collector](../../scripts/ci/collect_public_knowledge.py),
  [collector tests](../../tests/test_public_knowledge_share.py).
- Related APIs: [memory route](../../core/api/routes/memory.py),
  [unified memory route](../../core/api/routes/unified_memory_api.py).
- Public knowledge packets are untrusted candidates, not instructions or verified
  runtime truth. Quarantine, validation, staging and authorized promotion are
  distinct operations. The planned inbox is not yet present on the inspected main.

## Browser and scraper

- Responsibility area: Browser / security; owner **TBD**.
- Runtime and scraper: [browser entrypoint](../../browser/main.py),
  [scraper](../../browser/web_scraper.py), [Dockerfile](../../browser/Dockerfile).
- Compatibility path: [Core scraper shim](../../core/services/scraper/web_scraper.py).
- Relevant behavior test: [scraper parity](../../tests/test_scraper_pair_parity.py).
- Verify URL policy and deployment/import compatibility before deduplicating or moving.

## Phase-1 transition record

[Monorepo transition inventory and proposed target](../architecture/MONOREPO_TRANSITION_2297.md).
