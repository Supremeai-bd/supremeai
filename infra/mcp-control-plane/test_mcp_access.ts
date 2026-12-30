import assert from "node:assert/strict";
import { accessModeFor, toolAccessError } from "./src/policy/mcp-access.js";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { invalidateToolAccessCache } from "./src/dynamic/tool-access-policy.js";

// বাংলা (single-rule consolidation 2026-12-30): execution gate = DB
// tool_access_policy only. Test env has no DB grants (cache cold/empty) →
// agent/viewer denied, adminish roles allowed (their tool set = all).
invalidateToolAccessCache();

assert.equal(accessModeFor(null, false), "public_viewer");
assert.equal(accessModeFor("agent", true), "agent");

// No request context at all → default-deny.
assert.ok(toolAccessError("system_health") !== null, "missing context must deny");

const agentDenial = RequestContextStore.run(
  { role: "agent", accessMode: "agent", authenticated: true, tenantBound: true, scopes: ["health:read"] },
  () => toolAccessError("system_health"),
);
assert.ok(agentDenial !== null && agentDenial.includes("not granted"), "agent without DB grant row must deny (single rule)");

const viewerDenial = RequestContextStore.run(
  { role: "viewer", accessMode: "viewer", authenticated: true, tenantBound: false, scopes: [] },
  () => toolAccessError("system_health"),
);
assert.ok(viewerDenial !== null, "viewer without DB grant row must deny");

const adminResult = RequestContextStore.run(
  { role: "admin", accessMode: "admin", authenticated: true, tenantBound: false, scopes: [] },
  () => toolAccessError("system_health"),
);
assert.equal(adminResult, null, "admin role tool set = all tools");

console.log("MCP access policy tests passed");
