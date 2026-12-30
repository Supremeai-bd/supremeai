import assert from "node:assert/strict";
import {
  assertAuthorizedRepo,
  assertSafeBranch,
  assertSafeFilePath,
  assertApproved,
  approvalTarget,
  requestWriteApproval,
  registerIntegrationTools,
} from "./src/tools/integrations.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import {
  RequestContextStore,
  type RequestContext,
  type UserRole,
} from "./src/policy/auth.context.js";

async function registeredHandlerTests(): Promise<void> {
// বাংলা মন্তব্য (#1328): helper নয়, আসল registered handler-এ approval retry যাচাই।
// সব HTTP stubbed; fixture approval manager-এ resolve হয়, কোনো live merge/delete নয়।
const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
const envKeys = ["GITHUB_TOKEN", "GH_TOKEN", "UPTIMEROBOT_API_KEY"] as const;
const savedEnv = Object.fromEntries(envKeys.map((key) => [key, process.env[key]]));
process.env.GITHUB_TOKEN = "offline-fixture-token";
process.env.UPTIMEROBOT_API_KEY = "offline-fixture-key";
try {
  for (const fixture of [
    { name: "github.merge_pr", provider: "github", action: "merge_pr", target: approvalTarget({ owner: "Supremeai-bd", repo: "supremeai", pullNumber: 999999 }), otherTarget: approvalTarget({ owner: "Supremeai-bd", repo: "supremeai", pullNumber: 1 }), args: { owner: "Supremeai-bd", repo: "supremeai", pull_number: 999999 }, url: "https://api.github.com/repos/Supremeai-bd/supremeai/pulls/999999/merge", method: "PUT", body: { merge_method: "squash" } },
    { name: "uptimerobot.set_monitor_status", provider: "uptimerobot", action: "delete_monitor", target: approvalTarget({ monitorId: 999999 }), otherTarget: approvalTarget({ monitorId: 1 }), args: { monitor_id: 999999, action: "delete" }, url: "https://api.uptimerobot.com/v2/deleteMonitor", method: "POST", body: { api_key: "offline-fixture-key", format: "json", id: 999999 } },
  ]) {
    let dispatches = 0;
    await withMockFetch(async (input, init) => {
      assert.equal(String(input), fixture.url, "no unexpected endpoint may be reached");
      assert.equal(init?.method, fixture.method);
      assert.deepEqual(JSON.parse(String(init?.body)), fixture.body);
      dispatches++;
      return jsonResponse({ fixture: "dispatched" });
    }, async () => {
      const handler = handlers.get(fixture.name)!;
      assert.ok(handler, "the real integration tool must be registered");
      // audit P1: the first call (no id) must be actionable — it returns a
      // target-bound request id instead of a dead-end Forbidden error.
      const first = await runAs("agent", () => handler({ ...fixture.args }));
      assert.equal(first.isError, undefined, first.content[0]?.text);
      const firstBody = JSON.parse(first.content[0].text);
      assert.equal(firstBody.action, "HITL_APPROVAL_REQUIRED");
      assert.equal(globalApprovalManager.getRequest(firstBody.requestId)?.metadata?.target, fixture.target);
      assert.equal(dispatches, 0, "no action HTTP on the first (pending) call");
      const pending = globalApprovalManager.createRequest({ provider: fixture.provider, action: fixture.action }, { target: fixture.target });
      const rejected = globalApprovalManager.createRequest({ provider: fixture.provider, action: fixture.action }, { target: fixture.target });
      // an APPROVED request for a different PR / monitor must not be replayable here.
      const otherTarget = globalApprovalManager.createRequest({ provider: fixture.provider, action: fixture.action }, { target: fixture.otherTarget });
      const untargeted = globalApprovalManager.createRequest({ provider: fixture.provider, action: fixture.action }, {});
      for (const request of [otherTarget, untargeted]) globalApprovalManager.resolveRequest(request.id, "APPROVED");
      globalApprovalManager.resolveRequest(rejected.id, "REJECTED");
      const foreignProvider = globalApprovalManager.createRequest({ provider: "foreign-fixture", action: fixture.action }, {});
      const foreignAction = globalApprovalManager.createRequest({ provider: fixture.provider, action: "foreign-action" }, {});
      for (const request of [foreignProvider, foreignAction]) globalApprovalManager.resolveRequest(request.id, "APPROVED");
      for (const id of ["REQ-offline-forged", pending.id, rejected.id, foreignProvider.id, foreignAction.id, otherTarget.id, untargeted.id]) {
        const result = await runAs("agent", () => handler({ ...fixture.args, approvalRequestId: id }));
        assert.equal(result.isError, true, `${fixture.name}: invalid approval must fail closed`);
        assert.match(result.content[0].text, /not found or expired|not APPROVED|was issued for|not issued for this exact target/);
        assert.equal(dispatches, 0, "no action HTTP before matching approval");
      }
      globalApprovalManager.resolveRequest(pending.id, "APPROVED");
      const result = await runAs("agent", () => handler({ ...fixture.args, approvalRequestId: pending.id }));
      assert.equal(result.isError, undefined, result.content[0]?.text);
      assert.deepEqual(JSON.parse(result.content[0].text), { fixture: "dispatched" });
      assert.equal(dispatches, 1, "matching approved retry must dispatch exactly once");
    });
  }
  console.log("Registered HITL handlers PASS: invalid approvals blocked; approved agent merge/delete retries dispatch once (offline)");
} finally {
  for (const key of envKeys) {
    if (savedEnv[key] === undefined) delete process.env[key];
    else process.env[key] = savedEnv[key];
  }
}

}

console.log("=== Testing MCP Tower GitHub Security Guards ===");

// 1. Repo Allowlist Tests
assert.doesNotThrow(() => assertAuthorizedRepo("Supremeai-bd", "supremeai", "test"));
assert.doesNotThrow(() => assertAuthorizedRepo("supremeai-bd", "supremeai-public", "test"));

assert.throws(
  () => assertAuthorizedRepo("evil-corp", "supremeai", "test"),
  /Forbidden: Tool 'test' is restricted to Supremeai-bd organization repositories only/,
  "Must block unauthorized organization"
);
assert.throws(
  () => assertAuthorizedRepo("Supremeai-bd", "arbitrary-private-repo", "test"),
  /Forbidden: Tool 'test' is restricted to Supremeai-bd organization repositories only/,
  "Must block unauthorized repo name"
);

// 2. Protected Branch Guard Tests (No Direct Push to main / master)
assert.doesNotThrow(() => assertSafeBranch("agent/issue-123-fix", "test"));
assert.doesNotThrow(() => assertSafeBranch("feature/user-auth", "test"));
assert.doesNotThrow(() => assertSafeBranch("bot/sync-deps", "test"));

assert.throws(
  () => assertSafeBranch("main", "test"),
  /Direct push to protected branch 'main' is prohibited by SupremeAI Constitution/,
  "Must block direct push to main"
);
assert.throws(
  () => assertSafeBranch(undefined, "test"),
  /Direct push to protected branch 'main' is prohibited by SupremeAI Constitution/,
  "Must block undefined branch (default main)"
);
assert.throws(
  () => assertSafeBranch("master", "test"),
  /Direct push to protected branch 'master' is prohibited by SupremeAI Constitution/,
  "Must block direct push to master"
);
assert.throws(
  () => assertSafeBranch("refs/heads/main", "test"),
  /Direct push to protected branch 'refs\/heads\/main' is prohibited by SupremeAI Constitution/,
  "Must block refs/heads/main"
);

// 3. Sensitive Path Guard Tests
assert.doesNotThrow(() => assertSafeFilePath("src/index.ts", "test"));
assert.doesNotThrow(() => assertSafeFilePath("docs/README.md", "test"));
assert.doesNotThrow(() => assertSafeFilePath("gateway/service/app.py", "test"));

assert.throws(
  () => assertSafeFilePath(".env", "test"),
  /Direct write to sensitive path '.env' is blocked/,
  "Must block .env"
);
assert.throws(
  () => assertSafeFilePath("config/.env.production", "test"),
  /Direct write to sensitive path 'config\/.env.production' is blocked/,
  "Must block nested .env"
);
assert.throws(
  () => assertSafeFilePath("certs/private.key", "test"),
  /Direct write to sensitive path 'certs\/private.key' is blocked/,
  "Must block .key files"
);
assert.throws(
  () => assertSafeFilePath("keys/cert.pem", "test"),
  /Direct write to sensitive path 'keys\/cert.pem' is blocked/,
  "Must block .pem files"
);
assert.throws(
  () => assertSafeFilePath("secrets/credentials.json", "test"),
  /Direct write to sensitive path 'secrets\/credentials.json' is blocked/,
  "Must block credential files"
);
assert.throws(
  () => assertSafeFilePath(".git/config", "test"),
  /Direct write to sensitive path '.git\/config' is blocked/,
  "Must block .git path"
);


// ── 4. HITL Approval Gate (#757 follow-up) ──────────────────────────────────
// বাংলা মন্তব্য: allowlist ও ব্রাঞ্চ গার্ড "কোথায়" ঠিক করে; HITL ঠিক করে "মানুষ সম্মত কি না"।
console.log("=== Testing HITL Approval Gate ===");

// বাংলা মন্তব্য: requestWriteApproval async, তাই async context-এ চালাতে হবে
const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function hitlTests(): Promise<void> {
  // বাংলা মন্তব্য: HITL অনুমোদন-লিংক HMAC সাইনে MCP_ADMIN_KEY লাগে (signing.ts:32)
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  await registeredHandlerTests();

// agent রোলের জন্য approval request তৈরি হয় (admin নয়)
const agentDecision = await runAs("agent", () =>
  requestWriteApproval("push_file", { repo: "supremeai-public", path: "docs/x.md" }),
);
assert.notEqual(agentDecision, null, "agent must receive an approval request");
assert.equal(typeof (agentDecision as any).request.id, "string", "request must carry an ID");

// admin নিজেই অনুমোদনকারী — তাই কোনো অতিরিক্ত request নয়
const adminDecision = await runAs("admin", () =>
  requestWriteApproval("push_file", { repo: "supremeai-public", path: "docs/x.md" }),
);
assert.equal(adminDecision, null, "admin must not be blocked by HITL");

// requestId ছাড়া → fail-closed
assert.throws(
  () => assertApproved(undefined, "github", "push_file"),
  /requires human approval \(HITL\)/,
  "must reject a write with no approval request ID",
);

// PENDING request দিয়ে → fail-closed
const pendingId = (agentDecision as any).request.id;
assert.throws(
  () => assertApproved(pendingId, "github", "push_file"),
  /is PENDING, not APPROVED/,
  "must reject a write whose request is still pending",
);

// অজানা/মিথ্যা requestId → fail-closed
assert.throws(
  () => assertApproved("REQ-forged-id", "github", "push_file"),
  /not found or expired/,
  "must reject a forged approval request ID",
);

// admin অনুমোদনের পরেই কেবল অনুমতি
globalApprovalManager.resolveRequest(pendingId, "APPROVED");
assert.doesNotThrow(
  () => assertApproved(pendingId, "github", "push_file"),
  "must allow a write whose request was genuinely approved",
);

// প্রত্যাখ্যাত request → fail-closed
const rejected = await runAs("agent", () =>
  requestWriteApproval("merge_pr", { pullNumber: 64 }),
);
globalApprovalManager.resolveRequest((rejected as any).request.id, "REJECTED");
assert.throws(
  () => assertApproved((rejected as any).request.id, "github", "merge_pr"),
  /is REJECTED, not APPROVED/,
  "must reject a write whose approval was denied",
);

// ── 5. #1296 regression — অনুমোদনের পরে রিট্রাই আসল কাজ পর্যন্ত যেতে হবে ────
// বাংলা মন্তব্য: বাগ ছিল — requestWriteApproval সবসময় নতুন PENDING request বানাত,
// তাই APPROVED id জমা দিলেও হ্যান্ডলার আবার "HITL_APPROVAL_REQUIRED" ফেরত দিত;
// HITL-gated লেখা অনুমোদনের পরেও কখনোই চালানো হত না।
console.log("=== Testing #1296 HITL retry proceeds to action ===");

// (১) agent প্রথম কল → request A (PENDING)
const firstCall = await runAs("agent", () =>
  requestWriteApproval("merge_pr", { pullNumber: 1296 }),
);
assert.notEqual(firstCall, null, "first call must create a pending request");

// (২) এখনো PENDING id জমা দিলে → proceed নয়, fail-closed নতুন request তৈরি হয়
const retryPending = await runAs("agent", () =>
  requestWriteApproval("merge_pr", { pullNumber: 1296 }, "github", (firstCall as any).request.id),
);
assert.notEqual(retryPending, null, "a PENDING id must not grant the proceed signal");
assert.notEqual(
  (retryPending as any).request.id,
  (firstCall as any).request.id,
  "fail-closed path must create a fresh request, not reuse the pending one",
);

// (৩) admin অনুমোদনের পরে সেই id দিয়ে রিট্রাই → null (proceed সিগন্যাল) — মূল #1296 ফিক্স
globalApprovalManager.resolveRequest((firstCall as any).request.id, "APPROVED");
const retryApproved = await runAs("agent", () =>
  requestWriteApproval("merge_pr", { pullNumber: 1296 }, "github", (firstCall as any).request.id),
);
assert.equal(
  retryApproved,
  null,
  "#1296: an APPROVED id for the same action must short-circuit to proceed instead of manufacturing a new pending request",
);

// (৪) অন্য action-এর অনুমোদিত id → proceed নয়; assertApproved স্পষ্ট ত্রুটি দেয়
const pushCall = await runAs("agent", () =>
  requestWriteApproval("push_file", { repo: "supremeai-public", path: "docs/y.md" }),
);
globalApprovalManager.resolveRequest((pushCall as any).request.id, "APPROVED");
const crossAction = await runAs("agent", () =>
  requestWriteApproval("merge_pr", { pullNumber: 77 }, "github", (pushCall as any).request.id),
);
assert.notEqual(
  crossAction,
  null,
  "an APPROVED id from a different action must not grant the proceed signal",
);
assert.throws(
  () => assertApproved((pushCall as any).request.id, "github", "merge_pr"),
  /was issued for github\.push_file, not github\.merge_pr/,
  "must reject reusing a foreign action's approved request",
);
assert.doesNotThrow(
  () => assertApproved((pushCall as any).request.id, "github", "push_file"),
  "the same action's approved request still passes (tool-name form)",
);

// ── 6. #1296 regression (non-github provider) — assertApproved must not
//     hardcode "github"; a genuinely approved non-github request (e.g.
//     uptimerobot.set_monitor_status(delete)) must pass, and the short-circuit
//     in requestWriteApproval must also work for non-github providers. ───────
console.log("=== Testing #1296 HITL retry proceeds to action (non-github provider) ===");

const urFirstCall = await runAs("agent", () =>
  requestWriteApproval("delete_monitor", { monitorId: 804077830 }, "uptimerobot"),
);
assert.notEqual(urFirstCall, null, "non-github first call must also create a pending request");

globalApprovalManager.resolveRequest((urFirstCall as any).request.id, "APPROVED");
const urRetryApproved = await runAs("agent", () =>
  requestWriteApproval("delete_monitor", { monitorId: 804077830 }, "uptimerobot", (urFirstCall as any).request.id),
);
assert.equal(
  urRetryApproved,
  null,
  "#1296 (non-github): an APPROVED uptimerobot request must also short-circuit to proceed",
);
assert.doesNotThrow(
  () => assertApproved((urFirstCall as any).request.id, "uptimerobot", "delete_monitor"),
  "assertApproved must not hardcode provider=\"github\" -- a genuinely approved non-github request must pass",
);
assert.throws(
  () => assertApproved((urFirstCall as any).request.id, "github", "delete_monitor"),
  /was issued for uptimerobot\.delete_monitor, not github\.delete_monitor/,
  "an approved request issued for one provider must not validate against a different provider",
);

console.log("✅ All HITL Approval Gate tests PASSED!");
}

hitlTests().catch((e) => {
  console.error("HITL test suite failed:", e);
  process.exit(1);
});

// ── workflow mutator tiers (CI-repair loop, ২০২৬-১২-৩০) ──────────────────────
// বাংলা: rerun/rerun-failed-jobs idempotent — agent (rank>=1) চালাতে পারে (failed
// logs দেখে repair loop বন্ধ করা); approve (fork-PR trust) ও cancel admin-ই থাকে;
// viewer কোনোটাই নয়। org allowlist + authenticated context সব ক্ষেত্রেই বাধ্যতামূলক।
{
  const { assertWorkflowRunMutator } = await import("./src/tools/github.tools.js");
  const as = (role: UserRole, kind?: "approve" | "rerun" | "rerun-failed-jobs" | "cancel") =>
    RequestContextStore.run(
      { role, authenticated: true } as unknown as RequestContext,
      () => assertWorkflowRunMutator("github.rerun_workflow", "Supremeai-bd/supremeai", kind),
    );
  assert.equal(as("agent", "rerun"), null, "agent may rerun a workflow (CI repair loop)");
  assert.equal(as("agent", "rerun-failed-jobs"), null, "agent may rerun failed jobs only");
  assert.match(as("agent", "approve") ?? "", /admin role/, "approve stays admin (fork-PR trust decision)");
  assert.match(as("agent", "cancel") ?? "", /admin role/, "cancel stays admin (disruptive)");
  assert.match(as("agent") ?? "", /admin role/, "no kind given → legacy admin contract");
  assert.match(as("viewer", "rerun") ?? "", /agent role/, "viewer can never mutate");
  assert.equal(as("admin", "approve"), null, "admin approve unaffected");
  assert.match(
    RequestContextStore.run({ role: "agent", authenticated: true } as unknown as RequestContext,
      () => assertWorkflowRunMutator("github.rerun_workflow", "evil-org/repo", "rerun")) ?? "",
    /Supremeai-bd organization/,
    "org allowlist still applies to agent reruns",
  );
  console.log("✅ workflow mutator tiers (agent rerun / admin approve+cancel) passed");
}

// ── rerun loop-guard (plan P0-2 বাকি অংশ, ২০২৬-১২-৩০) ──────────────────────
// বাংলা: একই run-এ agent-tier rerun cap (ডিফল্ট ২/window) — তৃতীয় চেষ্টা
// loop-guard বার্তায় আটকায়; window পেরোলে আবার অনুমোদিত; অন্য run আলাদা key।
{
  const { checkRerunLoopGuard, recordRerunAttempt, resetRerunLoopGuard } = await import("./src/tools/github.tools.js");
  resetRerunLoopGuard();
  const key = "Supremeai-bd/supremeai#4242";
  const t0 = 1_700_000_000_000;
  assert.equal(checkRerunLoopGuard(key, t0), null, "first rerun allowed");
  recordRerunAttempt(key, t0);
  assert.equal(checkRerunLoopGuard(key, t0 + 1000), null, "second rerun allowed (cap 2)");
  recordRerunAttempt(key, t0 + 1000);
  assert.match(checkRerunLoopGuard(key, t0 + 2000) ?? "", /loop-guard/, "third rerun inside window blocked");
  assert.equal(checkRerunLoopGuard("Supremeai-bd/supremeai#7777", t0 + 2000), null, "different run unaffected");
  assert.equal(checkRerunLoopGuard(key, t0 + 3_600_001), null, "window expired → allowed again (default 1h window)");
  resetRerunLoopGuard();
  console.log("✅ rerun loop-guard (cap 2/window, per-run) passed");
}

console.log("✅ All MCP Tower GitHub Security Guards PASSED!");
