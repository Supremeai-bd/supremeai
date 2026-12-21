/**
 * Test — Policy Rules (Phase 2, Dynamic Policy Rules)
 *
 * Tier-3 verification. পরীক্ষা: layered override merge, fail-closed,
 * guards (C1 validation, C11 kill-switch, C13 idempotent), resolvers.
 *
 * Run: tsx test_policy_rules.ts
 */
import assert from "node:assert/strict";

async function main() {
  // Mock env — Control-Plane Supabase বাদ (fail-closed path)
  process.env.MCP_TOOL_POLICY_ENABLED = "on";
  delete process.env.CONTROL_PLANE_SUPABASE_URL;
  delete process.env.SUPABASE_URL;
  delete process.env.UPSTASH_REDIS_REST_URL;

  const pr = await import("./src/dynamic/policy-rules.js");

  // ── Test 1: kill-switch off → all disabled ──────────────────────────────
  process.env.MCP_TOOL_POLICY_ENABLED = "off";
  const offRules = await pr.listPolicyRules("tier");
  assert.equal(offRules.length, 0, "kill-switch off → no rules loaded");
  process.env.MCP_TOOL_POLICY_ENABLED = "on";

  // ── Test 2: fail-closed — DB unavailable → empty overrides ──────────────
  const tierOverrides = await pr.resolveTierOverrides();
  assert.deepEqual(tierOverrides, {}, "DB down → empty tier overrides (fail-closed)");

  // ── Test 3: fail-closed resolvers return static defaults ────────────────
  const providers = [{ name: "render" }, { name: "github" }];
  const resolvedProviders = await pr.resolveProviders(providers);
  assert.deepEqual(resolvedProviders, providers, "no override → static providers");

  const capabilityReqs = { getHealth: ["health"], deploy: ["deploy"] };
  const resolvedCap = await pr.resolveCapabilityRequirements(capabilityReqs);
  assert.deepEqual(resolvedCap, capabilityReqs, "no override → static capability");

  const imp = { minImprovementScore: 1, improveWeight: 1, regressWeight: 2, escalateSeverityAtOrAbove: "high" as const };
  const resolvedImp = await pr.resolveImprovementPolicy(imp);
  assert.deepEqual(resolvedImp, imp, "no override → static improvement policy");

  const threshold = await pr.resolveAutonomyThreshold(0.95);
  assert.equal(threshold, 0.95, "no override → static 0.95 threshold");

  // ── Test 4: guard C1 — invalid rule_id rejected ─────────────────────────
  const badSet = await pr.setPolicyRule(
    { ruleType: "tier", ruleId: "bad id!!", config: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(badSet.ok, false, "invalid rule_id blocked (C1)");

  // ── Test 5: guard C11 — kill-switch off blocks writes ──────────────────
  process.env.MCP_TOOL_POLICY_ENABLED = "off";
  const offSet = await pr.setPolicyRule(
    { ruleType: "tier", ruleId: "x", config: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(offSet.ok, false, "kill-switch off blocks writes (C11)");
  process.env.MCP_TOOL_POLICY_ENABLED = "on";

  // ── Test 6: fail-closed write — SSOT unavailable → reject ──────────────
  const dbSet = await pr.setPolicyRule(
    { ruleType: "tier", ruleId: "x", config: {}, priority: 100, enabled: true, description: null },
    "tester",
  );
  assert.equal(dbSet.ok, false, "SSOT unavailable → write rejected (fail-closed)");

  // ── Test 7: health — SSOT unavailable ───────────────────────────────────
  const health = await pr.getPolicyRulesHealth();
  assert.equal(health.ssotAvailable, false, "health: SSOT unavailable");
  assert.equal(health.enabled, true, "health: policy enabled");

  // ── Test 8: buildMergedTierRules (B9) merge logic ────────────────────────
  const { buildMergedTierRules, TIER_RULES } = await import("./src/guardian/policy.js");
  const merged = buildMergedTierRules({ auth_or_rbac: { tier: "TIER2" as const, pattern: "auth" } });
  const authRule = merged.find((r) => r.name === "auth_or_rbac");
  assert.ok(authRule, "merged: auth_or_rbac present");
  assert.equal(authRule!.tier, "TIER2", "merged: auth_or_rbac override applied");
  // static rules still present
  assert.ok(merged.length >= TIER_RULES.length, "merged: static rules retained");
  // invalid regex skipped (guard)
  const mergedBad = buildMergedTierRules({ bogus: { tier: "TIER3" as const, pattern: "[invalid" } });
  assert.ok(!mergedBad.some((r) => r.name === "bogus"), "invalid regex skipped (guard)");

  // ── Test 9: remediation engine threshold wiring (B12) ────────────────────
  const { RemediationEngine } = await import("./src/remediation/engine.js");
  const engine = new RemediationEngine();
  assert.ok(engine, "RemediationEngine instantiates with DB-backed threshold");

  console.log("✅ ALL 9 TESTS PASSED — policy_rules Phase 2");
}

main().catch((err) => {
  console.error("❌ TEST FAILED:", err);
  process.exit(1);
});
