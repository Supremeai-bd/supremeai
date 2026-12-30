/**
 * P1 (2026-12-27): limited read-only diagnostic permission for auditor
 * clients (Code Smell / Coverage auditors connecting as viewer-tier roles).
 *
 * Contract under test:
 *  - repo_viewer scopes include audit:read but NOT tools:execute / "*".
 *  - Read-only diagnostic tools (codebase graph query, devtools audits,
 *    parity audit) classify "safe" so a viewer-tier auditor can CALL them.
 *  - system_parity_audit is internal + audit:read-scoped: auditors in, the
 *    anonymous public_viewer out.
 *  - Mutating/heavy tools (github_push_file, tower_invoke, deep diagnose)
 *    stay denied to viewer-tier callers.
 *  - The readonly tool profile contains the diagnostic set and never the
 *    mutating surface.
 *  - The remediation capability policy keeps `diagnostician` read-only.
 */
import assert from "node:assert/strict";
import {
  getToolCapabilitySync,
  loadCapabilityRules,
  primeCapabilityCache,
} from "./src/dynamic/tool-capabilities.js";
import { toolAccessError } from "./src/policy/mcp-access.js";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { invalidateToolAccessCache } from "./src/dynamic/tool-access-policy.js";
import { defaultClientScopes } from "./src/policy/client-registry.js";
import { TOOL_PROFILES } from "./src/policy/tool-visibility.js";
import { evaluateActionPolicy } from "./src/policy/permission_policy.js";

await loadCapabilityRules();
primeCapabilityCache();

// --- scope matrix for the auditor tier ---
const auditorScopes = defaultClientScopes("repo_viewer");
assert.ok(auditorScopes.includes("audit:read"), "auditor needs audit:read");
assert.ok(auditorScopes.includes("system:read"), "auditor needs system:read");
assert.ok(!auditorScopes.includes("tools:execute"), "auditor must not execute tools");
assert.ok(!auditorScopes.includes("*"), "auditor must not be omni-scoped");

// --- diagnostic reads: callable by auditors ---
const DIAGNOSTIC_READS = [
  "codebase_graph_query",
  "devtools_audit",
  "devtools_console_errors",
  "devtools_network_failures",
  "devtools_performance_trace",
  "system_parity_audit",
] as const;

for (const tool of DIAGNOSTIC_READS) {
  const meta = getToolCapabilitySync(tool);
  assert.equal(meta.access, "safe", `${tool} must classify safe for auditors`);
}

// --- parity audit specifically: internal data, audit:read required ---
const parity = getToolCapabilitySync("system_parity_audit");
assert.equal(parity.dataClassification, "internal");
assert.equal(parity.riskLevel, "R0");

// DB-registered read-only auditors (wire names carry spaces): capability
// seed now classifies them safe/internal/audit:read — the static layer of
// decideToolAccess. (DB grants may still narrow per-client; that is the
// admin layer's deliberate override, not tested here.)
const DB_AUDITOR_READS = ["Code Smell Detector", "Coverage Auditor", "Cost Auditor"] as const;
for (const tool of DB_AUDITOR_READS) {
  const meta = getToolCapabilitySync(tool);
  assert.equal(meta.access, "safe", `${tool} must classify safe for auditors`);
  assert.equal(meta.dataClassification, "internal", `${tool} must be internal-class`);
  assert.equal(meta.riskLevel, "R0", `${tool} must stay R0 read-only`);
}

// --- mutating / heavy tools stay denied to viewer-tier auditors ---
// বাংলা (single-rule 2026-12-30): execution gate = DB role tool set; with no
// grants loaded (test env), a repo_viewer caller is denied everything.
invalidateToolAccessCache();
for (const tool of ["github_push_file", "github_create_pr", "tower_invoke", "system_deep_diagnose", "system_diagnose", "system_execute"]) {
  const denial = RequestContextStore.run(
    { role: "repo_viewer", accessMode: "repo_viewer", authenticated: true, tenantBound: false, scopes: auditorScopes },
    () => toolAccessError(tool),
  );
  assert.ok(denial !== null, `${tool} must deny auditors without a DB grant`);
}

// --- readonly profile: diagnostics in, mutating surface out ---
for (const tool of DIAGNOSTIC_READS) {
  assert.ok(TOOL_PROFILES.readonly.includes(tool), `readonly profile must expose ${tool}`);
}
for (const tool of ["tower_invoke", "github_push_file", "bridge_submit_patch", "notify_telegram"]) {
  assert.ok(!TOOL_PROFILES.readonly.includes(tool), `readonly profile must hide ${tool}`);
}

// --- capability policy: diagnostician stays read-only ---
const serviceRef = {
  canonicalServiceId: "brain",
  providerId: "render",
  providerNativeId: "srv-auditor-test",
  environment: "production" as const,
  capabilityVersion: "1",
};
const read = evaluateActionPolicy({ agentRole: "diagnostician", action: "read_evidence", serviceRef });
assert.equal(read.effect, "allow");
const mutate = evaluateActionPolicy({ agentRole: "diagnostician", action: "redeploy", serviceRef });
assert.equal(mutate.effect, "deny");

console.log("auditor read-only diagnostics contract tests passed");
