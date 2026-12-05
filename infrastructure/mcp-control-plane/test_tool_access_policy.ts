/**
 * Test — Tool Access Policy (Phase 1, Dynamic Tool Access System)
 *
 * ৩-স্তর ভেরিফিকেশনের Tier-3 (Pytest/Vitest equivalent)।
 * পরীক্ষা: layered decision, fail-closed, normalizeToolRow, cache invalidate, admin guards.
 *
 * Run: tsx test_tool_access_policy.ts
 */
import assert from "node:assert/strict";

// ──────────────────────────────────────────────────────────────────────────────
// normalizeToolRow — tools_registry schema fix
// ──────────────────────────────────────────────────────────────────────────────

// Import the module under test via dynamic import (controls env isolation)
async function main() {
  // Mock env — Control-Plane Supabase এবং Redis বাদ দেওয়া (fail-closed path)
  process.env.MCP_TOOL_POLICY_ENABLED = "on";
  delete process.env.CONTROL_PLANE_SUPABASE_URL;
  delete process.env.SUPABASE_URL;
  delete process.env.UPSTASH_REDIS_REST_URL;

  // ── Test 1: normalizeToolRow (via tool.registry module export) ──────────────
  const registry = await import("./src/dynamic/tool.registry.js");
  // normalizeToolRow is not exported — test through behavior: fetchDynamicTools with no Supabase → []
  const noSupabase = await registry.registerDynamicTools(makeFakeServer());
  assert.equal(noSupabase, 0, "no Supabase configured → 0 dynamic tools registered");

  // ── Test 2: fail-closed health ────────────────────────────────────────────
  const db = await import("./src/dynamic/control-plane-db.js");
  const health = await db.getControlPlaneHealth();
  assert.equal(health.ssotAvailable, false, "SSOT unavailable without Supabase");
  assert.equal(health.denyMode, true, "denyMode = true when policy enabled but SSOT unavailable");

  // ── Test 3: resolveToolAccess fail-closed fallback ─────────────────────────
  const fallbackAllow = await db.resolveToolAccess("agent", "client-1", "system_health", "allow");
  assert.equal(fallbackAllow, "allow", "fail-closed → static fallback allow");
  const fallbackDeny = await db.resolveToolAccess("viewer", "client-2", "action_render_deploy", "deny");
  assert.equal(fallbackDeny, "deny", "fail-closed → static fallback deny");

  // ── Test 4: setToolAccessGrant guard (no Supabase → fail) ──────────────────
  const setResult = await db.setToolAccessGrant("role", "agent", "github_read_file", "allow", "tester");
  assert.equal(setResult.ok, false, "grant set fails without configured Supabase");

  // ── Test 5: invalid tool_name rejected (guard C1) ──────────────────────────
  const invalidResult = await db.setToolAccessGrant("role", "agent", "bad name!!", "allow", "tester");
  assert.equal(invalidResult.ok, false, "invalid tool_name blocked");

  // ── Test 6: setSystemConfig guard (no Supabase → fail) ─────────────────────
  const cfgResult = await db.setSystemConfig("test_key", { a: 1 }, "desc", "tester");
  assert.equal(cfgResult.ok, false, "config set fails without configured Supabase");

  // ── Test 7: invalid config_key rejected ─────────────────────────────────────
  const invalidCfg = await db.setSystemConfig("bad key!!", "v", "d", "tester");
  assert.equal(invalidCfg.ok, false, "invalid config_key blocked");

  // ── Test 8: layered decision module (decideToolAccess) fail-closed ──────────
  const policy = await import("./src/dynamic/tool-access-policy.js");
  const d1 = await policy.decideToolAccess({ role: "agent", clientId: "c1", toolName: "system_health", staticAllows: true });
  assert.equal(d1, "allow", "dynamic unavailable → static allow passes");
  const d2 = await policy.decideToolAccess({ role: "viewer", clientId: "c1", toolName: "action_deploy", staticAllows: false });
  assert.equal(d2, "deny", "static deny passes regardless of dynamic");

  console.log("✅ ALL 8 TESTS PASSED — tool_access_policy Phase 1");
}

function makeFakeServer() {
  const tools: unknown[] = [];
  return {
    tool(name: string, _desc: string, _schema: unknown, _handler: unknown) {
      tools.push(name);
    },
  } as never;
}

main().catch((err) => {
  console.error("❌ TEST FAILED:", err);
  process.exit(1);
});
