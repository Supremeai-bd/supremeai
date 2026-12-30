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

  // ── Test 3b: catalog fail-mode unification (2026-12-27) ───────────────────
  // SSOT unavailable (env mocks above) -> resolveDynamicDeniedTools must fall
  // back to the SAME static classification as the execution path, not fail-open.
  const tap = await import("./src/dynamic/tool-access-policy.js");
  const deniedTools = await tap.resolveDynamicDeniedTools(
    "agent", "client-1", undefined,
    ["system_health", "action_render_deploy"],
  );
  assert.deepEqual([...deniedTools], ["system_health", "action_render_deploy"], "DB unavailable -> single rule denies all (fail-closed catalog)");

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
  policy.invalidateToolAccessCache();
  const d1 = await policy.decideToolAccess({ role: "agent", clientId: "c1", toolName: "system_health" });
  assert.equal(d1, "deny", "DB unavailable + no grant row → deny (single rule, fail-closed)");
  const dAdmin = await policy.decideToolAccess({ role: "admin", clientId: "c1", toolName: "system_health" });
  assert.equal(dAdmin, "allow", "admin role tool set = all tools");
  const d2 = await policy.decideToolAccess({ role: "viewer", clientId: "c1", toolName: "action_deploy" });
  assert.equal(d2, "deny", "viewer without grant row → deny");

  // বাংলা মন্তব্য: dashboard-এর out-of-process write TTL পেরোলে restart ছাড়াই কার্যকর।
  const caps = await import("./src/dynamic/tool-capabilities.js");
  process.env.CONTROL_PLANE_SUPABASE_URL = "https://control.example.test";
  process.env.CONTROL_PLANE_SUPABASE_KEY = "test-key";
  db.invalidateControlPlaneHealth();
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let now = originalNow();
  let reads = 0;
  let access = "restricted";
  let grants: import("./src/dynamic/control-plane-db.js").ToolAccessGrant[] = [];
  Date.now = () => now;
  globalThis.fetch = async (input) => {
    if (String(input).includes("tool_access_policy")) return Response.json(grants);
    if (String(input).includes("tool_capabilities")) {
      reads += 1;
      return Response.json([{ pattern_type: "exact", pattern: "dashboard_probe", access,
        risk_level: "R2", data_class: "internal", priority: 100 }]);
    }
    return Response.json([{ count: 1 }]);
  };
  try {
    grants = [
      { scope_type: "role", scope_value: "agent", tool_name: "probe", effect: "allow", priority: 999 },
      { scope_type: "client", scope_value: "client-1", tool_name: "probe", effect: "deny", priority: 0 },
    ];
    assert.equal(await db.resolveToolAccess("agent", "client-1", "probe", "allow"), "deny", "client deny beats higher-priority role allow");
    grants = [{ scope_type: "profile", scope_value: "other-profile", tool_name: "probe", effect: "allow", priority: 100 }];
    assert.equal(await db.resolveToolAccess("agent", "client-1", "probe", "allow", "own-profile"), "deny", "another profile never grants access");
    assert.equal(await db.resolveToolAccess("agent", "client-1", "probe", "allow", "other-profile"), "allow", "explicit matching profile works");
    // বাংলা (allow-override ২০২৬-১২-৩০): স্পষ্ট DB allow (এখানে profile grant) এখন
    // static deny override করে — তবে শুধু rank>=1 (agent+) হলে। আগের
    // "hard denial cannot be bypassed" চুক্তি owner-নির্দেশে বদলানো হয়েছে:
    // admin DB grant-ই এখন role-wise access-এর চূড়ান্ত নিয়ন্ত্রণ (viewer ছাড়া)।
    policy.invalidateToolAccessCache();
    assert.equal(await policy.decideToolAccess({ role: "agent", clientId: "client-1", toolName: "probe", profile: "other-profile" }), "allow", "explicit DB grant is the single rule (agent)");
    assert.equal(await policy.decideToolAccess({ role: "viewer", clientId: "client-1", toolName: "probe", profile: "other-profile" }), "allow", "explicit DB grant is the single rule (any role the admin granted)");
    caps.primeCapabilityCache();
    assert.equal((await caps.getToolCapability("dashboard_probe")).access, "restricted");
    assert.equal(reads, 1, "startup seed must not suppress DB read");
    assert.equal(caps.getToolCapabilitySync("unlisted_tool").access, "restricted", "missing default never inherits a DB row");
    access = "safe";
    await Promise.all([caps.loadCapabilityRules(), caps.loadCapabilityRules()]);
    assert.equal(reads, 1, "within TTL uses cache");
    now += 30_001;
    await Promise.all([caps.loadCapabilityRules(), caps.loadCapabilityRules()]);
    assert.equal(reads, 2, "concurrent refresh coalesces into one DB read");
    assert.equal(caps.getToolCapabilitySync("dashboard_probe").access, "safe", "external edit appears without restart");
    assert.equal(caps.getToolCapabilitySync("unlisted_tool").access, "restricted", "unknown tool stays default-deny");
    assert.equal((await caps.getCapabilityRegistryHealth()).source, "db");
    caps.invalidateCapabilityCache();
    await caps.loadCapabilityRules();
    assert.equal(reads, 3, "explicit admin invalidation refreshes immediately");
    globalThis.fetch = async () => new Response(null, { status: 503 });
    now += 30_001;
    caps.invalidateCapabilityCache();
    db.invalidateControlPlaneHealth();
    await caps.loadCapabilityRules();
    assert.equal((await caps.getCapabilityRegistryHealth()).source, "seed", "outage reports actual seed source");
    assert.equal(caps.getToolCapabilitySync("unlisted_tool").access, "restricted");
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
    delete process.env.CONTROL_PLANE_SUPABASE_URL;
    delete process.env.CONTROL_PLANE_SUPABASE_KEY;
    caps.invalidateCapabilityCache();
    db.invalidateControlPlaneHealth();
  }
  // ── Test 9 (allow-override ২০২৬-১২-৩০): pure grant resolution, hermetic ─────
  {
    const G = (scope_type: string, scope_value: string, tool_name: string, effect: string, priority = 100) =>
      ({ scope_type, scope_value, tool_name, effect, priority }) as unknown as Parameters<
        typeof tap.explicitGrantEffect
      >[0][number];
    const grants = [
      G("role", "agent", "github_merge_pr", "deny", 999),
      G("client", "client-a", "github_merge_pr", "allow", 1),
      G("role", "agent", "render_rollback", "deny", 200),
      G("role", "agent", "render_rollback", "allow", 100),
    ];
    // client scope beats role scope regardless of priority
    assert.equal(
      tap.explicitGrantEffect(grants, { role: "agent", clientId: "client-a", toolName: "github_merge_pr" }),
      "allow",
    );
    assert.equal(
      tap.explicitGrantEffect(grants, { role: "agent", clientId: "other", toolName: "github_merge_pr" }),
      "deny",
    );
    // same scope: highest priority wins
    assert.equal(
      tap.explicitGrantEffect(grants, { role: "agent", toolName: "render_rollback" }),
      "deny",
    );
    // no matching grant → null (static decision stands)
    assert.equal(tap.explicitGrantEffect(grants, { role: "agent", toolName: "unlisted_tool" }), null);
    assert.equal(tap.explicitGrantEffect([], { role: "agent", toolName: "github_merge_pr" }), null);

    // single rule (2026-12-30): adminish roles allow-all; name normalization canonical
    assert.equal(tap.isAdminishRole("admin"), true);
    assert.equal(tap.isAdminishRole("supremeadmin"), true);
    assert.equal(tap.isAdminishRole("agent"), false);
    assert.equal(tap.isAdminishRole("viewer"), false);
    assert.equal(tap.isAdminishRole(undefined), false);
    assert.equal(tap.normalizeToolName("github.create_pr"), "github_create_pr");

    // no grant row for this tool → deny under the single rule (fail-closed)
    const noDbStaticDeny = await tap.decideToolAccess({
      role: "agent", clientId: "client-a", toolName: "github_merge_pr",
    });
    assert.equal(noDbStaticDeny, "deny", "no grant row → deny (fail-closed)");
    console.log("✅ single-rule pure resolution passed");
  }

  console.log("✅ 8 existing policy checks + 15 dashboard permission/cache assertions passed");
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
