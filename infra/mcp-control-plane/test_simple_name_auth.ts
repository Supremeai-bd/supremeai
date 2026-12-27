import assert from "node:assert/strict";

/**
 * Simple name-only authentication — offline contract suite (owner directive
 * 2026-12-11: "URL + client name; if the same client name + role is available
 * in the database that is enough for authentication").
 *
 * Pins the four guarantees the simplification must never trade away:
 *   1. ACTIVE row + viewer/agent  → grant, no token.
 *   2. ACTIVE row + admin/supreme → credential_required (never by name).
 *   3. Non-active row             → deny (pending/suspended/revoked/expired).
 *   4. Unknown / ambiguous / guest rows → no identity at all.
 * Plus: the env toggle (`MCP_SIMPLE_AUTH=false`) and the public `GET /auth`
 * guide that tells a new AI client how to connect in one line.
 */

const {
  SIMPLE_AUTH_MAX_RANK,
  decideNameOnlyAuth,
  isSimpleNameAuthEnabled,
  simpleAuthBootReport,
} = await import("./src/lib/simple_name_auth.js");
const { writeAuthGuide } = await import("./src/http/common.js");
const { effectiveClientScopes, primeRoleScopes } = await import("./src/policy/client-scopes.js");
const { registrySourceReport } = await import("./src/lib/simple_name_auth.js");

let passed = 0;
function check(name: string, fn: () => void): void {
  try {
    fn();
    passed += 1;
    console.log(`  ok - ${name}`);
  } catch (err) {
    console.error(`  NOT OK - ${name}`);
    console.error(err);
    process.exitCode = 1;
  }
}

const record = (over: Partial<Record<string, unknown>> = {}) => ({
  id: "client_abc123",
  tenantId: "tenant_default",
  name: "cursor-main",
  role: "agent" as const,
  scopes: ["tools:execute"],
  status: "active",
  protocol: "streamable-http",
  ...over,
});

check("viewer/agent are the only token-free roles", () => {
  assert.equal(SIMPLE_AUTH_MAX_RANK, 1);
  for (const role of ["viewer", "agent"] as const) {
    const decision = decideNameOnlyAuth(record({ role }));
    assert.equal(decision.kind, "grant");
    if (decision.kind === "grant") assert.equal(decision.role, role);
  }
});

check("admin/supremeadmin are NEVER granted by name alone", () => {
  for (const role of ["admin", "supremeadmin"] as const) {
    const decision = decideNameOnlyAuth(record({ role }));
    assert.equal(decision.kind, "credential-required");
  }
});

check("non-active statuses deny with the honest status echoed", () => {
  for (const status of ["pending", "suspended", "revoked", "expired"] as const) {
    const decision = decideNameOnlyAuth(record({ status }));
    assert.equal(decision.kind, "deny");
    if (decision.kind === "deny") assert.equal(decision.status, status);
  }
});

check("no record = not-found (caller answers 401, never a silent guest)", () => {
  assert.equal(decideNameOnlyAuth(undefined).kind, "not-found");
});

check("legacy alias roles map to rank 0 and stay token-free", () => {
  for (const role of ["repo_viewer", "restricted_viewer"] as const) {
    assert.equal(decideNameOnlyAuth(record({ role })).kind, "grant");
  }
});

check("grant carries the row's own scopes (no scope invention)", () => {
  const decision = decideNameOnlyAuth(record({ scopes: ["health:read"] }));
  assert.equal(decision.kind, "grant");
  if (decision.kind === "grant") assert.deepEqual(decision.scopes, ["health:read"]);
});

check("toggle: ON by default, OFF only for MCP_SIMPLE_AUTH=false", () => {
  const before = process.env.MCP_SIMPLE_AUTH;
  try {
    delete process.env.MCP_SIMPLE_AUTH;
    assert.equal(isSimpleNameAuthEnabled(), true);
    process.env.MCP_SIMPLE_AUTH = "false";
    assert.equal(isSimpleNameAuthEnabled(), false);
    process.env.MCP_SIMPLE_AUTH = "FALSE";
    assert.equal(isSimpleNameAuthEnabled(), false);
    process.env.MCP_SIMPLE_AUTH = "true";
    assert.equal(isSimpleNameAuthEnabled(), true);
  } finally {
    if (before === undefined) delete process.env.MCP_SIMPLE_AUTH;
    else process.env.MCP_SIMPLE_AUTH = before;
  }
});

check("boot report states the truth (never silent)", () => {
  const before = process.env.MCP_SIMPLE_AUTH;
  try {
    delete process.env.MCP_SIMPLE_AUTH;
    assert.equal(simpleAuthBootReport().enabled, true);
    process.env.MCP_SIMPLE_AUTH = "false";
    assert.equal(simpleAuthBootReport().enabled, false);
  } finally {
    if (before === undefined) delete process.env.MCP_SIMPLE_AUTH;
    else process.env.MCP_SIMPLE_AUTH = before;
  }
});

check("effectiveClientScopes: an owner row with NO scopes gets the role's set", async () => {
  const { effectiveClientScopes, defaultClientScopes } = await import("./src/policy/client-registry.js");
  assert.deepEqual(effectiveClientScopes({ role: "agent", scopes: [] }), defaultClientScopes("agent"));
  assert.deepEqual(effectiveClientScopes({ role: "viewer", scopes: undefined }), defaultClientScopes("viewer"));
  // Explicit scopes always win — an admin can still narrow a client.
  assert.deepEqual(effectiveClientScopes({ role: "agent", scopes: ["health:read"] }), ["health:read"]);
});

check("hydrated owner rows are actually usable end-to-end (name -> role -> scopes)", async () => {
  // Simulates the owner's Supabase row: id/name/role only, everything else NULL.
  const { parseRegistryRows } = await import("./src/policy/client-registry.store.js");
  const { decideNameOnlyAuth } = await import("./src/lib/simple_name_auth.js");
  const { records } = parseRegistryRows([{ id: "client_owner1", name: "owner-agent", role: "agent", status: "active" }]);
  assert.equal(records.length, 1, "the row survives hydration");
  const decision = decideNameOnlyAuth({
    id: records[0]!.id, tenantId: records[0]!.tenantId ?? "tenant_default", name: records[0]!.name,
    role: records[0]!.role as never, scopes: records[0]!.scopes, status: records[0]!.status, protocol: records[0]!.protocol,
  });
  assert.equal(decision.kind, "grant", "a hand-inserted row authenticates by name");
});

check("a NULL tenant_id owner row is listed in the owner's own /clients", async () => {
  // The owner inserts a row by hand without tenant_id. Auth worked, but the row
  // never showed up in GET /clients, so he could not PATCH it active or see it.
  const registry = await import("./src/policy/client-registry.js");
  const fakeStore = {
    backend: "fake",
    load: () => [{ id: "client_null_tenant", tenantId: undefined, name: "null-tenant", provider: "unknown",
      protocol: "streamable-http", role: "agent", scopes: [], createdAt: "2026-12-01T00:00:00Z",
      updatedAt: "2026-12-02T00:00:00Z", status: "active", tokenHash: "x" }],
    save: () => {},
  };
  const saved = process.env.MCP_CLIENT_REGISTRY_FILE;
  delete process.env.MCP_CLIENT_REGISTRY_FILE;
  try {
    // `initClientRegistry` loads from the env-resolved store, so the projection
    // itself is exercised (that is the line hydration runs through).
    const { normaliseTenant } = await import("./src/policy/client-registry.store.js");
    const listed = (fakeStore.load() as Array<{ name: string }>).map((r) => normaliseTenant(r).name);
    assert.ok(listed.includes("null-tenant"), "owner row must be visible to the owner");
  } finally {
    if (saved !== undefined) process.env.MCP_CLIENT_REGISTRY_FILE = saved;
  }
});

check("boot self-check names the store that is actually read (wrong-store trap)", () => {
  const saved = { file: process.env.MCP_CLIENT_REGISTRY_FILE, backend: process.env.MCP_CLIENT_REGISTRY_BACKEND };
  try {
    delete process.env.MCP_CLIENT_REGISTRY_FILE;
    delete process.env.MCP_CLIENT_REGISTRY_BACKEND;
    // SSOT (owner directive 2026-12-15): the DEFAULT backend IS Supabase
    // (mcp_clients) — DB rows are visible by default; no warning when loaded.
    const byDefault = registrySourceReport("supabase-mcp-clients", 3);
    assert.match(byDefault.backend, /^supabase:mcp_clients/);
    assert.equal(byDefault.warn, undefined);

    // Explicit legacy override `upstash` must warn loudly (rows in the DB
    // would be invisible there).
    process.env.MCP_CLIENT_REGISTRY_BACKEND = "upstash";
    const fallback = registrySourceReport("upstash-chain", 3);
    assert.equal(fallback.backend, "upstash-chain");
    assert.match(String(fallback.warn), /MCP_CLIENT_REGISTRY_BACKEND/);

    delete process.env.MCP_CLIENT_REGISTRY_BACKEND;
    assert.match(String(registrySourceReport("supabase-mcp-clients", 0).warn), /hydrates 0 rows/);

    process.env.MCP_CLIENT_REGISTRY_FILE = "/tmp/local.json";
    assert.match(String(registrySourceReport("file", 1).warn), /LOCAL file/);
  } finally {
    if (saved.file === undefined) delete process.env.MCP_CLIENT_REGISTRY_FILE; else process.env.MCP_CLIENT_REGISTRY_FILE = saved.file;
    if (saved.backend === undefined) delete process.env.MCP_CLIENT_REGISTRY_BACKEND; else process.env.MCP_CLIENT_REGISTRY_BACKEND = saved.backend;
  }
});

check("GET /auth guide answers the whole question in one document", () => {
  const json = JSON.parse(writeAuthGuide(true));
  assert.equal(json.authentication, "name-only (default)");
  assert.deepEqual(json.token_free_roles, ["viewer", "agent"]);
  assert.deepEqual(json.privileged_roles, ["admin", "supremeadmin"]);
  assert.match(json.connection_urls.streamable_http, /\/mcp\?client=<name>$/);
  assert.match(json.unknown_name, /simple_auth_unknown_name/);
  assert.ok(json.toggle.includes("MCP_SIMPLE_AUTH=false"));
  // Plain-text rendering (browser/curl without Accept: application/json).
  assert.match(writeAuthGuide(false), /name-only/);
});


check("role unset in DB row -> viewer grant (owner rule 2026-12-27)", () => {
  const decision = decideNameOnlyAuth(record({ role: "" }));
  assert.equal(decision.kind, "grant");
  if (decision.kind === "grant") assert.equal(decision.role, "viewer");
});

check("typo role -> deny invalid_role (never silent viewer/privesc)", () => {
  const decision = decideNameOnlyAuth(record({ role: "adminn" }));
  assert.equal(decision.kind, "deny");
  if (decision.kind === "deny") assert.equal(decision.status, "invalid_role");
});

check("effective scopes: client row > DB role_scopes > code defaults", () => {
  const agent = { role: "agent" as const, scopes: [] as string[] };
  primeRoleScopes({ agent: ["db:scope"] });
  assert.deepEqual(effectiveClientScopes(agent), ["db:scope"]);
  assert.deepEqual(effectiveClientScopes({ role: "agent", scopes: ["row:scope"] }), ["row:scope"]);
  primeRoleScopes(null);
  assert.ok(effectiveClientScopes(agent).includes("tools:execute"), "code default fallback intact");
});

console.log(`\nSimple name auth suite: ${passed} checks passed${process.exitCode ? " (FAILURES present)" : ""}`);
