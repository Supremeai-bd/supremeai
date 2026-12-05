/**
 * Test — Config Registry (Phase 3, Dynamic Config Registry)
 *
 * Tier-3 verification. পরীক্ষা: layered override merge, fail-closed,
 * guards (C1, C11, C13), resolvers (B14–B22), label policy wiring.
 *
 * Run: tsx test_config_registry.ts
 */
import assert from "node:assert/strict";

async function main() {
  process.env.MCP_TOOL_POLICY_ENABLED = "on";
  delete process.env.CONTROL_PLANE_SUPABASE_URL;
  delete process.env.SUPABASE_URL;
  delete process.env.UPSTASH_REDIS_REST_URL;

  const cr = await import("./src/dynamic/config-registry.js");

  // ── Test 1: kill-switch off → disabled ───────────────────────────────────
  process.env.MCP_TOOL_POLICY_ENABLED = "off";
  assert.equal((await cr.listConfigEntries("label_policy")).length, 0, "kill-switch off → no entries");
  process.env.MCP_TOOL_POLICY_ENABLED = "on";

  // ── Test 2: fail-closed — DB unavailable → empty overrides ──────────────
  assert.deepEqual(await cr.listConfigEntries("notify_channel"), [], "DB down → empty (fail-closed)");

  // ── Test 3: resolvers return static defaults (fail-closed) ───────────────
  const staticPolicy = {
    version: 1, human: { type: ["type:bug"] }, aliases: { bug: "type:bug" },
    system_exact: [], system_patterns: [], canonical_color: "#123456", protected_labels: [],
  };
  assert.deepEqual(await cr.resolveLabelPolicy(staticPolicy), staticPolicy, "no override → static label policy");

  const staticDocs = [{ name: "core", baseUrl: "https://example.com" }];
  assert.deepEqual(await cr.resolveDocsSources(staticDocs), staticDocs, "no override → static docs");

  const staticChannels = [{ provider: "telegram" as const, target: "t", enabled: true }];
  assert.deepEqual(await cr.resolveNotifyChannels(staticChannels), staticChannels, "no override → static channels");

  const staticDispatch = [{ role: "agent", slot: "s1", priority: 1 }];
  assert.deepEqual(await cr.resolveDispatchRules(staticDispatch), staticDispatch, "no override → static dispatch");

  const staticRoutes = [{ event: "pr-merge", handler: "h", enabled: true }];
  assert.deepEqual(await cr.resolveEventRoutes(staticRoutes), staticRoutes, "no override → static routes");

  const staticAnno = { readOnlyHint: true, idempotentHint: true, destructiveHint: false, openWorldHint: false };
  assert.deepEqual(await cr.resolveToolAnnotations("x", staticAnno), staticAnno, "no override → static annotation");

  // ── Test 4: guard C1 — invalid config_key rejected ──────────────────────
  const badSet = await cr.setConfigEntry(
    { configType: "docs_source", configKey: "bad key!!", configValue: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(badSet.ok, false, "invalid config_key blocked (C1)");

  // ── Test 5: guard C11 — kill-switch blocks writes ───────────────────────
  process.env.MCP_TOOL_POLICY_ENABLED = "off";
  const offSet = await cr.setConfigEntry(
    { configType: "docs_source", configKey: "x", configValue: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(offSet.ok, false, "kill-switch off blocks writes (C11)");
  process.env.MCP_TOOL_POLICY_ENABLED = "on";

  // ── Test 6: fail-closed write — SSOT unavailable ─────────────────────────
  const dbSet = await cr.setConfigEntry(
    { configType: "docs_source", configKey: "x", configValue: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(dbSet.ok, false, "SSOT unavailable → write rejected (fail-closed)");

  // ── Test 7: health ───────────────────────────────────────────────────────
  const health = await cr.getConfigRegistryHealth();
  assert.equal(health.ssotAvailable, false, "health: SSOT unavailable");
  assert.equal(health.enabled, true, "health: policy enabled");

  // ── Test 8: label policy wiring (B14) — sync normalize unaffected ────────
  const { normalizeIssueLabels, resolveEffectiveLabelPolicy } = await import("./src/lib/issue_label_policy.js");
  assert.deepEqual(normalizeIssueLabels(["bug", "Bug"]), ["type:bug"], "sync normalize still works (static SSOT)");
  const { labelPolicy } = await import("./src/lib/issue_label_policy.js");
  const effective = await resolveEffectiveLabelPolicy();
  assert.equal(effective.version, labelPolicy.version, "DB down → effective = static label policy (fail-closed)");
  assert.equal(effective.canonical_color, labelPolicy.canonical_color, "effective canonical_color matches static");

  // ── Test 9: label policy validation with effective policy ─────────────────
  const { validateNewIssueLabels } = await import("./src/lib/issue_label_policy.js");
  const known = new Set(["type:bug"]);
  const result = validateNewIssueLabels(["bug"], known, effective);
  assert.deepEqual(result, ["type:bug"], "validate with effective policy works");

  console.log("✅ ALL 9 TESTS PASSED — config_registry Phase 3");
}

main().catch((err) => {
  console.error("❌ TEST FAILED:", err);
  process.exit(1);
});
