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

console.log(`\nSimple name auth suite: ${passed} checks passed${process.exitCode ? " (FAILURES present)" : ""}`);
