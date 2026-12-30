// বাংলা মন্তব্য (২০২৬-১২-৩০, plan P2-9): approval mining report — আসল handler-এ
// offline। প্রমাণ করে:
//   1. বারবার approve + zero reject (একই target) → DB grant প্রস্তাব (github_push_file);
//   2. threshold-এর নিচে / reject-যুক্ত group প্রস্তাব হয় না;
//   3. error-budget সারসংক্ষেপ report-এ থাকে (breached flag-সহ);
//   4. non-admin scope-এ fail-closed; mining কখনো grant লেখে না (read-only)।
import assert from "node:assert/strict";
import { registerToolPolicyTools } from "./src/tools/tool-policy.tools.js";
import { captureTools } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { globalAuditLogger } from "./src/audit/audit.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

const asGlobalAdmin = <T>(fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run(
    { role: "admin", authenticated: true, isGlobalAdmin: true } as unknown as RequestContext,
    fn,
  );
const asAgent = <T>(fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role: "agent", authenticated: true } as unknown as RequestContext, fn);

function seedRequest(
  provider: string,
  action: string,
  metadata: unknown,
  decision: "APPROVED" | "REJECTED",
): void {
  const req = globalApprovalManager.createRequest({ provider, action }, metadata);
  globalApprovalManager.resolveRequest(req.id, decision);
}

async function main(): Promise<void> {
  const handlers = await captureTools(registerToolPolicyTools as Parameters<typeof captureTools>[0]);
  const mining = handlers.get("tool_policy_mining_report")!;
  assert.ok(mining, "tool_policy_mining_report must be registered");

  // candidate group: push_file একই target-এ ৬ বার APPROVED, zero rejected
  for (let i = 0; i < 6; i += 1) {
    seedRequest("github", "push_file", {
      binding: { owner: "Supremeai-bd", repo: "supremeai", branch: "agent/x", path: "a.py", contentSha256: `h${i}` },
    }, "APPROVED");
  }
  // below threshold: rollback ২ বার মাত্র
  seedRequest("render", "rollback", { target: "serviceId=srv-1&deployId=dep-1" }, "APPROVED");
  seedRequest("render", "rollback", { target: "serviceId=srv-1&deployId=dep-1" }, "APPROVED");
  // rejected-tainted: merge ৫ APPROVED + ১ REJECTED → প্রস্তাব নয়
  for (let i = 0; i < 5; i += 1) {
    seedRequest("github", "merge_pr", { target: "pr=42" }, "APPROVED");
  }
  seedRequest("github", "merge_pr", { target: "pr=42" }, "REJECTED");

  // error-budget visibility: memory.store breached
  for (let i = 0; i < 4; i += 1) {
    globalAuditLogger.log({ correlationId: `T-${i}`, provider: "memory", action: "store", status: "FAILURE", details: {} });
  }
  globalAuditLogger.log({ correlationId: "T-ok", provider: "memory", action: "store", status: "SUCCESS", details: {} });

  // non-admin fail-closed
  const denied = await asAgent(() => mining({}));
  assert.equal(denied.isError, true);
  assert.match(denied.content[0].text, /Admin scope required/);

  const res = await asGlobalAdmin(() => mining({ minApprovals: 5 }));
  assert.equal(res.isError, undefined, res.content[0]?.text);
  const report = JSON.parse(res.content[0].text);
  assert.equal(report.totals.approved, 13);
  assert.equal(report.totals.rejected, 1);
  assert.equal(report.candidateCount, 1, "only the clean repeated-approval group qualifies");
  const candidate = report.candidates[0];
  assert.equal(candidate.provider, "github");
  assert.equal(candidate.action, "push_file");
  assert.equal(candidate.approved, 6);
  assert.equal(candidate.rejected, 0);
  assert.match(candidate.target, /path=a\.py/);
  assert.equal(candidate.suggestedGrant.tool_name, "github_push_file");
  assert.equal(candidate.suggestedGrant.effect, "allow");
  assert.equal(candidate.suggestedGrant.scope_value, "agent");

  const budget = report.errorBudgets.find((b: { provider: string; action: string }) => b.provider === "memory" && b.action === "store");
  assert.ok(budget, "error budget summary includes memory.store");
  assert.equal(budget.breached, true);
  assert.equal(budget.failures, 4);

  // higher threshold filters the same group out
  const strict = await asGlobalAdmin(() => mining({ minApprovals: 10 }));
  assert.equal(JSON.parse(strict.content[0].text).candidateCount, 0);

  console.log("tool_policy_mining_report (offline handler) PASS");
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
