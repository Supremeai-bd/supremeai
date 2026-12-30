// বাংলা মন্তব্য (২০২৬-১২-৩০): Render deploy health-gate + auto-rollback — আসল
// executor-এর মাধ্যমে, সম্পূর্ণ offline (fetch stub)। প্রমাণ করে:
//   1. R2 deploy agent কলে PENDING_APPROVAL (কোনো deploy HTTP নয়) — HITL অক্ষত;
//   2. approve-এর পর deploy → status live → SUCCESS, rollback নয়;
//   3. terminal build_failed → FAILURE + rollback POST আগের live deployId-তে;
//   4. verify timeout (চির-বিল্ডিং) → FAILURE + rollback;
//   5. আগের live deploy না থাকলে rollback POST হয় না (honest FAILURE);
//   6. deploy POST 5xx → FAILURE (error body-কে success বানানো হয় না)।
import assert from "node:assert/strict";
import { withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

type Call = { url: string; method: string; body?: string };

async function main(): Promise<void> {
  process.env.RENDER_API_KEY = "offline-fixture-render-key";
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  process.env.RENDER_DEPLOY_POLL_MS = "5";
  const { buildRenderDeployAction } = await import("./src/adapters/render/actions.js");
  const { globalActionExecutor } = await import("./src/actions/executor.js");

  let calls: Call[] = [];
  let deployStatus: () => string = () => "live";
  let previousLive: unknown[] = [{ deploy: { id: "dep-old", status: "live" } }];
  let deployPostStatus = 201;

  const route = async (input: unknown, init?: { method?: string; body?: unknown }) => {
    const url = String(input);
    const method = String(init?.method ?? "GET");
    calls.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
    if (method === "GET" && /\/deploys\?limit=/.test(url)) return jsonResponse(previousLive);
    if (method === "POST" && url.endsWith("/deploys")) {
      return deployPostStatus === 201
        ? jsonResponse({ id: "dep-new", status: "build_in_progress" }, 201)
        : new Response(JSON.stringify({ message: "boom" }), { status: deployPostStatus });
    }
    if (method === "GET" && /\/deploys\/dep-new$/.test(url)) return jsonResponse({ id: "dep-new", status: deployStatus() });
    if (method === "POST" && url.includes("/rollback")) return jsonResponse({ id: "dep-old" }, 202);
    return jsonResponse({}, 404);
  };

  const rollbackCalls = () => calls.filter((c) => c.url.includes("/rollback"));
  const deployPosts = () => calls.filter((c) => c.method === "POST" && c.url.endsWith("/deploys"));

  async function executeApproved() {
    const plan = buildRenderDeployAction("srv-test123");
    const first = await runAs("agent", () => globalActionExecutor.execute(plan));
    return { plan, first };
  }

  try {
    await withMockFetch(route, async () => {
      // 1+2. HITL first, then live → SUCCESS, no rollback.
      deployStatus = () => "live";
      previousLive = [{ deploy: { id: "dep-old", status: "live" } }];
      deployPostStatus = 201;
      calls = [];
      const { plan, first } = await executeApproved();
      assert.equal(first.status, "PENDING_APPROVAL", JSON.stringify(first));
      assert.equal(deployPosts().length, 0, "no deploy before approval");
      globalApprovalManager.resolveRequest(first.requestId!, "APPROVED");
      const done = await runAs("agent", () => globalActionExecutor.execute(plan, first.requestId));
      assert.equal(done.status, "SUCCESS", JSON.stringify(done));
      assert.equal(deployPosts().length, 1);
      assert.equal(rollbackCalls().length, 0, "healthy deploy must not roll back");

      // 3. terminal failure → auto-rollback to previous live deploy.
      deployStatus = () => "build_failed";
      calls = [];
      const s3 = await executeApproved();
      globalApprovalManager.resolveRequest(s3.first.requestId!, "APPROVED");
      const failed = await runAs("agent", () => globalActionExecutor.execute(s3.plan, s3.first.requestId));
      assert.equal(failed.status, "FAILURE");
      assert.equal(rollbackCalls().length, 1, "failed deploy must roll back");
      assert.match(rollbackCalls()[0].body ?? "", /dep-old/);

      // 4. verify timeout → rollback.
      deployStatus = () => "build_in_progress";
      process.env.RENDER_DEPLOY_VERIFY_TIMEOUT_MS = "40";
      calls = [];
      const s4 = await executeApproved();
      globalApprovalManager.resolveRequest(s4.first.requestId!, "APPROVED");
      const timedOut = await runAs("agent", () => globalActionExecutor.execute(s4.plan, s4.first.requestId));
      assert.equal(timedOut.status, "FAILURE");
      assert.equal(rollbackCalls().length, 1, "timeout must roll back");
      delete process.env.RENDER_DEPLOY_VERIFY_TIMEOUT_MS;

      // 5. no previous live deploy → rollback attempted nowhere, still FAILURE.
      deployStatus = () => "update_failed";
      previousLive = [];
      calls = [];
      const s5 = await executeApproved();
      globalApprovalManager.resolveRequest(s5.first.requestId!, "APPROVED");
      const noTarget = await runAs("agent", () => globalActionExecutor.execute(s5.plan, s5.first.requestId));
      assert.equal(noTarget.status, "FAILURE");
      assert.equal(rollbackCalls().length, 0, "nothing to roll back to — must not call rollback");

      // 6. deploy POST 5xx → FAILURE (error body never treated as success).
      deployStatus = () => "live";
      previousLive = [{ id: "dep-old", status: "live" }];
      deployPostStatus = 500;
      calls = [];
      const s6 = await executeApproved();
      globalApprovalManager.resolveRequest(s6.first.requestId!, "APPROVED");
      const fiveXx = await runAs("agent", () => globalActionExecutor.execute(s6.plan, s6.first.requestId));
      assert.equal(fiveXx.status, "FAILURE");
      assert.equal(deployPosts().length, 1, "the failed POST was attempted exactly once");
    });
    console.log("render deploy health-gate + auto-rollback (offline executor) PASS");
  } finally {
    delete process.env.RENDER_API_KEY;
    delete process.env.RENDER_DEPLOY_POLL_MS;
    delete process.env.RENDER_DEPLOY_VERIFY_TIMEOUT_MS;
  }
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
