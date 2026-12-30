// বাংলা মন্তব্য (২০২৬-১২-৩০, plan P2-10): error-budget autonomy — per-action
// ব্যর্থতার হার budget cross করলে R1 auto-allow → REQUIRE_APPROVAL-এ নামে;
// সাফল্য জমলে ফিরে আসে; admin off-switch (ERROR_BUDGET_AUTONOMY_ENABLED=0)।
// প্রমাণ করে:
//   1. computeErrorBudget (pure): window/minSamples/minFailures/rate শর্ত;
//   2. PolicyEngine: breached action-এ REQUIRE_APPROVAL (কারণসহ), সুস্থ action-এ ALLOW;
//   3. executor integration: breached → PENDING_APPROVAL (executeFn চলে না),
//      approved override-এ execute হয়;
//   4. off-switch: enabled=false হলে breach-এও ALLOW।
import assert from "node:assert/strict";
import { computeErrorBudget, errorBudgetDenial } from "./src/policy/error-budget.js";
import { globalPolicyEngine } from "./src/policy/policy.engine.js";
import { ActionExecutor } from "./src/actions/executor.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { globalAuditLogger, type AuditLogEntry } from "./src/audit/audit.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

const entry = (provider: string, action: string, status: "SUCCESS" | "FAILURE"): AuditLogEntry => ({
  correlationId: `T-${Math.random().toString(36).slice(2, 8)}`,
  provider,
  action,
  status,
  timestamp: new Date().toISOString(),
  details: {},
});

const log = (provider: string, action: string, status: "SUCCESS" | "FAILURE", n: number) => {
  for (let i = 0; i < n; i += 1) globalAuditLogger.log(entry(provider, action, status));
};

async function main(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const cfg = { minSamples: 5, minFailures: 3, maxFailureRate: 0.34, window: 20 };

  // ── 1. pure computation ──────────────────────────────────────────────────
  const few = [entry("p", "a", "FAILURE"), entry("p", "a", "FAILURE")];
  assert.equal(computeErrorBudget(few, "p", "a", cfg).breached, false, "below minSamples → not breached");
  const flaky = [
    ...Array.from({ length: 4 }, () => entry("p", "a", "FAILURE")),
    entry("p", "a", "SUCCESS"),
  ];
  const flakyStatus = computeErrorBudget(flaky, "p", "a", cfg);
  assert.equal(flakyStatus.breached, true, "4/5 failures breaches");
  assert.equal(flakyStatus.failureRate, 0.8);
  const diluted = [...flaky, ...Array.from({ length: 15 }, () => entry("p", "a", "SUCCESS"))];
  assert.equal(computeErrorBudget(diluted, "p", "a", cfg).breached, false, "diluted by successes → recovered");
  assert.equal(computeErrorBudget(flaky, "other", "a", cfg).samples, 0, "other provider unaffected");
  console.log("computeErrorBudget (pure) PASS");

  // ── 2. PolicyEngine integration (memory.store = R1 in schema) ────────────
  log("memory", "store", "FAILURE", 4);
  log("memory", "store", "SUCCESS", 1);
  const breached = globalPolicyEngine.evaluateAction({ provider: "memory", action: "store" });
  assert.equal(breached.decision, "REQUIRE_APPROVAL", "breached R1 action demoted to approval");
  assert.match(breached.reason, /Error budget breached for memory\.store/);
  const healthy = globalPolicyEngine.evaluateAction({ provider: "memory", action: "create" });
  assert.equal(healthy.decision, "ALLOW", "healthy action stays auto-allowed");
  console.log("PolicyEngine error-budget demotion PASS");

  // ── 4. off-switch (fresh action to avoid dilution state) ─────────────────
  log("memory", "save", "FAILURE", 5);
  assert.equal(globalPolicyEngine.evaluateAction({ provider: "memory", action: "save" }).decision, "REQUIRE_APPROVAL");
  const savedEnv = process.env.ERROR_BUDGET_AUTONOMY_ENABLED;
  process.env.ERROR_BUDGET_AUTONOMY_ENABLED = "0";
  try {
    assert.equal(errorBudgetDenial("memory", "save"), null, "disabled → no denial");
    assert.equal(
      globalPolicyEngine.evaluateAction({ provider: "memory", action: "save" }).decision,
      "ALLOW",
      "admin off-switch restores auto-allow",
    );
  } finally {
    if (savedEnv === undefined) delete process.env.ERROR_BUDGET_AUTONOMY_ENABLED;
    else process.env.ERROR_BUDGET_AUTONOMY_ENABLED = savedEnv;
  }
  console.log("error-budget off-switch PASS");

  // ── 3. executor: breached → PENDING (no executeFn), override executes ────
  const executor = new ActionExecutor();
  let executed = 0;
  const plan = {
    context: { provider: "memory", action: "store" },
    description: "synthetic autonomy probe",
    parameters: {},
    executeFn: async () => {
      executed += 1;
      return { ok: true };
    },
  };
  const pending = await RequestContextStore.run(
    { role: "agent", authenticated: true } as RequestContext,
    () => executor.execute(plan),
  );
  assert.equal(pending.status, "PENDING_APPROVAL", "breached action goes to HITL instead of executing");
  assert.equal(executed, 0, "executeFn must not run before approval");
  assert.ok(pending.requestId);
  globalApprovalManager.resolveRequest(pending.requestId!, "APPROVED");
  const done = await RequestContextStore.run(
    { role: "agent", authenticated: true } as RequestContext,
    () => executor.execute(plan, pending.requestId),
  );
  assert.equal(done.status, "SUCCESS", "approved override executes despite breached budget");
  assert.equal(executed, 1);
  console.log("executor error-budget HITL PASS");

  console.log("error-budget autonomy (offline) PASS");
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
