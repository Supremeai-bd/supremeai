import assert from "node:assert/strict";
import { accessModeFor, canAccessCapability, publicSafeCapabilities } from "./src/policy/mcp-access.js";

const publicContext = { mode: "public_viewer" as const, role: "viewer" as const, authenticated: false, tenantBound: false, scopes: [] };
const agentContext = { mode: "agent" as const, role: "agent" as const, authenticated: true, tenantBound: true, scopes: ["health:read"] };

assert.equal(accessModeFor(null, false), "public_viewer");
assert.equal(canAccessCapability(publicContext, publicSafeCapabilities[0]), true);
assert.equal(canAccessCapability(publicContext, { ...publicSafeCapabilities[0], dataClassification: "tenant_private" }), false);
assert.equal(canAccessCapability(publicContext, { ...publicSafeCapabilities[0], access: "restricted" }), false);
assert.equal(canAccessCapability(agentContext, publicSafeCapabilities[1]), true);
assert.equal(canAccessCapability(agentContext, { ...publicSafeCapabilities[1], requiredScope: "system:read" }), false);
// #2295: restricted tools enforce requiredScope too (agent needs the scope).
const restrictedScoped = { name: "memory_recall", kind: "tool" as const, access: "restricted" as const, requiredScope: "memory:read", riskLevel: "R2" as const, dataClassification: "internal" as const, approvalRequired: false };
assert.equal(canAccessCapability(agentContext, restrictedScoped), false, "restricted + missing scope must deny (#2295)");
assert.equal(
  canAccessCapability({ ...agentContext, scopes: ["memory:read"] }, restrictedScoped),
  true,
  "restricted + matching scope must allow",
);
assert.equal(
  canAccessCapability({ ...agentContext, scopes: ["*"] }, { ...restrictedScoped, requiredScope: undefined }),
  true,
  "restricted without requiredScope keeps rank-only behaviour",
);
assert.equal(
  canAccessCapability({ mode: "admin" as const, role: "admin" as const, authenticated: true, tenantBound: true, scopes: ["memory:read"] }, restrictedScoped),
  true,
  "admin with the scope stays allowed",
);
assert.equal(
  canAccessCapability({ mode: "admin" as const, role: "admin" as const, authenticated: true, tenantBound: true, scopes: [] }, restrictedScoped),
  false,
  "scope check applies to every non-secret role (matches safe-path semantics)",
);
console.log("MCP access policy tests passed");
