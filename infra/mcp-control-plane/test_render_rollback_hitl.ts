// বাংলা মন্তব্য (২০২৬-১২-৩০): render.rollback HITL policy — আসল registered handler-এ,
// সম্পূর্ণ offline (fetch stub)। প্রমাণ করে:
//   1. agent approval ছাড়া rollback কল করলে HITL_APPROVAL_REQUIRED আসে, কোনো HTTP হয় না;
//   2. admin APPROVED-এর পর একই target-এ retry তবেই POST /rollback পাঠায়;
//   3. approval অন্য service/deploy-এ replay করা যায় না (target-bound);
//   4. forged/pending/rejected id fail-closed;
//   5. unauthenticated context-এ assertRenderAccess fail-closed Forbidden;
//   6. render.list_deploys read-only — approval ছাড়া চলে, GET পাঠায়।
import assert from "node:assert/strict";
import { registerRenderTools } from "./src/tools/render.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function main(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const savedKey = process.env.RENDER_API_KEY;
  process.env.RENDER_API_KEY = "offline-fixture-render-key";
  const handlers = await captureTools(registerRenderTools as Parameters<typeof captureTools>[0]);
  const rollback = handlers.get("render.rollback")!;
  const listDeploys = handlers.get("render.list_deploys")!;
  assert.ok(rollback, "render.rollback must be registered");
  assert.ok(listDeploys, "render.list_deploys must be registered");

  const base = { accountId: "render-primary", serviceId: "srv-test123", deployId: "dep-good-1" };

  try {
    let dispatched: Array<{ url: string; method: string }> = [];
    await withMockFetch(async (input, init) => {
      dispatched.push({ url: String(input), method: String(init?.method ?? "GET") });
      return jsonResponse({ id: "dep-good-1", status: "live" });
    }, async () => {
      // 5. unauthenticated → fail-closed, no HTTP.
      const anon = await rollback({ ...base });
      assert.equal(anon.isError, true);
      assert.match(anon.content[0].text, /Forbidden/);
      assert.deepEqual(dispatched, [], "no HTTP for unauthenticated call");

      // 1. agent, no approval → HITL pending, no HTTP write.
      const pendingRes = await runAs("agent", () => rollback({ ...base }));
      assert.equal(pendingRes.isError, undefined);
      const pending = JSON.parse(pendingRes.content[0].text);
      assert.equal(pending.action, "HITL_APPROVAL_REQUIRED");
      assert.ok(pending.requestId, "pending must carry a requestId");
      assert.deepEqual(dispatched, [], "no rollback HTTP before approval");

      // 4. forged / still-pending / rejected ids fail closed.
      const rejected = globalApprovalManager.createRequest({ provider: "render", action: "rollback" }, {});
      globalApprovalManager.resolveRequest(rejected.id, "REJECTED");
      for (const id of ["REQ-forged", pending.requestId, rejected.id]) {
        const res = await runAs("agent", () => rollback({ ...base, approvalRequestId: id }));
        assert.equal(res.isError, true, `approval id ${id} must fail closed`);
      }
      assert.deepEqual(dispatched, [], "no HTTP with invalid approval ids");

      // 2. approved → exact same target dispatches exactly one POST /rollback.
      globalApprovalManager.resolveRequest(pending.requestId, "APPROVED");
      const approvedRes = await runAs("agent", () => rollback({ ...base, approvalRequestId: pending.requestId }));
      assert.equal(approvedRes.isError, undefined, approvedRes.content[0]?.text);
      assert.equal(dispatched.length, 1);
      assert.equal(dispatched[0].method, "POST");
      assert.match(dispatched[0].url, /\/services\/srv-test123\/rollback$/);

      // 3. same approval cannot be replayed for a different deploy target.
      dispatched = [];
      const replay = await runAs("agent", () =>
        rollback({ ...base, deployId: "dep-other-9", approvalRequestId: pending.requestId }));
      assert.equal(replay.isError, true, "cross-target replay must fail closed");
      assert.deepEqual(dispatched, [], "no HTTP on cross-target replay");

      // 6. list_deploys is a plain read — agent runs it without approval.
      dispatched = [];
      const listRes = await runAs("agent", () => listDeploys({ accountId: "render-primary", serviceId: "srv-test123" }));
      assert.equal(listRes.isError, undefined, listRes.content[0]?.text);
      assert.equal(dispatched.length, 1);
      assert.equal(dispatched[0].method, "GET");
      assert.match(dispatched[0].url, /\/services\/srv-test123\/deploys\?limit=10$/);
    });
    console.log("render.rollback HITL + render.list_deploys (offline handler) PASS");
  } finally {
    if (savedKey === undefined) delete process.env.RENDER_API_KEY;
    else process.env.RENDER_API_KEY = savedKey;
  }
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
