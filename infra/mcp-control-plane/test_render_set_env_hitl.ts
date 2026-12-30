// বাংলা মন্তব্য (২০২৬-১২-৩০, plan P1-5): render env SET write-only HITL — আসল
// registered handler-এ, সম্পূর্ণ offline (stateful fetch stub)। প্রমাণ করে:
//   1. dry_run preview label-only (service/key/valueHash) — মান কোথাও নেই, কোনো HTTP নয়;
//   2. agent initiate → PENDING_APPROVAL, কোনো PUT নয়; approval metadata-তেও মান নেই;
//   3. approved override-এ একই মান PUT হয়; response/audit-এ মান কখনো ফেরত নয়;
//   4. binding: অন্য মান দিয়ে একই approval id replay fail-closed (PUT নয়);
//   5. verify ব্যর্থ হলে rollback আগের মান ফেরত দেয়; আগে না থাকলে key মুছে দেয়;
//   6. viewer DENIED (executor RBAC), কোনো HTTP নয়।
import assert from "node:assert/strict";
import { registerActionTools } from "./src/tools/action.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

const SECRET = "s3cr3t-value-never-echoed-987";

async function main(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const savedKey = process.env.RENDER_API_KEY;
  process.env.RENDER_API_KEY = "offline-fixture-render-key";
  const handlers = await captureTools(registerActionTools as Parameters<typeof captureTools>[0]);
  const setEnv = handlers.get("action.render_set_env_var")!;
  assert.ok(setEnv, "action.render_set_env_var must be registered");

  const base = { accountId: "render-primary", serviceId: "srv-envtest1" };

  try {
    let envState = new Map<string, string>([["EXISTING_KEY", "old-value-keep"]]);
    let dispatched: Array<{ url: string; method: string; body?: string }> = [];
    let getCount = 0;
    let failVerifyGets = false;

    const puts = () => dispatched.filter((d) => d.method === "PUT");

    await withMockFetch(async (input, init) => {
      const url = String(input);
      const method = String(init?.method ?? "GET");
      const body = typeof init?.body === "string" ? init.body : undefined;
      dispatched.push({ url, method, body });
      if (url.includes("/env-vars") && method === "GET") {
        getCount += 1;
        if (failVerifyGets && getCount > 1) return jsonResponse([]);
        return jsonResponse([...envState.entries()].map(([key, value]) => ({ envVar: { key, value } })));
      }
      const putMatch = url.match(/\/env-vars\/([^/?]+)$/);
      if (putMatch && method === "PUT") {
        const key = decodeURIComponent(putMatch[1]);
        const parsed = JSON.parse(body ?? "{}") as { value?: string };
        envState.set(key, parsed.value ?? "");
        return jsonResponse({ envVar: { key, value: parsed.value ?? "" } });
      }
      if (putMatch && method === "DELETE") {
        envState.delete(decodeURIComponent(putMatch[1]));
        return new Response(null, { status: 204 });
      }
      return jsonResponse({}, 404);
    }, async () => {
      // ── 1. dry_run preview: label-only, no value, no HTTP ─────────────────
      const previewRes = await runAs("agent", () =>
        setEnv({ ...base, key: "NEW_SECRET_KEY", value: SECRET, dry_run: true }));
      assert.equal(previewRes.isError, undefined, previewRes.content[0]?.text);
      const previewText = previewRes.content[0].text;
      assert.ok(!previewText.includes(SECRET), "dry_run preview must never echo the value");
      const preview = JSON.parse(previewText);
      assert.equal(preview.dry_run, true);
      assert.equal(preview.plan.context.action, "set_env_var");
      assert.equal(preview.plan.parameters.key, "NEW_SECRET_KEY");
      assert.match(preview.plan.parameters.valueHash, /^[0-9a-f]{64}$/);
      assert.ok(!("value" in preview.plan.parameters));
      assert.equal(dispatched.length, 0, "dry_run performs no HTTP");

      // ── 2. agent initiate → PENDING_APPROVAL, zero HTTP ───────────────────
      const pendingRes = await runAs("agent", () =>
        setEnv({ ...base, key: "NEW_SECRET_KEY", value: SECRET, confirm: true }));
      const pending = JSON.parse(pendingRes.content[0].text);
      assert.equal(pending.status, "PENDING_APPROVAL");
      assert.ok(pending.requestId);
      assert.equal(dispatched.length, 0, "no Render HTTP before approval");
      const reqMeta = JSON.stringify(globalApprovalManager.getRequest(pending.requestId)?.metadata ?? {});
      assert.ok(!reqMeta.includes(SECRET), "approval metadata must not carry the value");
      assert.match(reqMeta, /valueHash/);

      // ── 4. replay with a DIFFERENT value → binding mismatch, no PUT ───────
      const replay = await runAs("agent", () =>
        setEnv({ ...base, key: "NEW_SECRET_KEY", value: "totally-different-value", confirm: true, overrideRequestId: pending.requestId }));
      assert.equal(replay.isError, true);
      assert.match(replay.content[0].text, /binding mismatch/i);
      assert.equal(puts().length, 0, "replayed different value must not PUT");

      // ── 3. approve + same value → SUCCESS, value only reaches Render PUT ──
      globalApprovalManager.resolveRequest(pending.requestId, "APPROVED");
      const doneRes = await runAs("agent", () =>
        setEnv({ ...base, key: "NEW_SECRET_KEY", value: SECRET, confirm: true, overrideRequestId: pending.requestId }));
      const done = JSON.parse(doneRes.content[0].text);
      assert.equal(done.status, "SUCCESS", JSON.stringify(done));
      assert.ok(!doneRes.content[0].text.includes(SECRET), "success response must not echo the value");
      assert.equal(envState.get("NEW_SECRET_KEY"), SECRET, "value written to Render (mock state)");
      assert.equal(puts().length, 1);
      assert.ok((puts()[0].body ?? "").includes(SECRET), "the one PUT carries the value to Render only");

      // ── 5a. verify-fail rollback restores previous value ─────────────────
      dispatched = [];
      getCount = 0;
      failVerifyGets = true;
      const restorePending = await runAs("agent", () =>
        setEnv({ ...base, key: "EXISTING_KEY", value: "new-bad-value", confirm: true }));
      const restorePid = JSON.parse(restorePending.content[0].text).requestId as string;
      assert.ok(restorePid);
      globalApprovalManager.resolveRequest(restorePid, "APPROVED");
      const restoreRes = await runAs("agent", () =>
        setEnv({ ...base, key: "EXISTING_KEY", value: "new-bad-value", confirm: true, overrideRequestId: restorePid }));
      const restoreDone = JSON.parse(restoreRes.content[0].text);
      assert.equal(restoreDone.status, "FAILURE", "verification failure surfaces honestly");
      const putBodies = puts().map((p) => p.body ?? "");
      assert.ok(putBodies.some((b) => b.includes("new-bad-value")), "first PUT wrote the new value");
      assert.ok(putBodies.some((b) => b.includes("old-value-keep")), "rollback PUT restored the previous value");
      assert.ok(!restoreRes.content[0].text.includes("old-value-keep"), "response never echoes values");
      failVerifyGets = false;

      // ── 5b. verify-fail on a brand-new key → rollback DELETEs it ──────────
      dispatched = [];
      getCount = 0;
      failVerifyGets = true;
      const newPending = await runAs("agent", () =>
        setEnv({ ...base, key: "BRAND_NEW_KEY", value: "temp-value-1", confirm: true }));
      const newPid = JSON.parse(newPending.content[0].text).requestId as string;
      globalApprovalManager.resolveRequest(newPid, "APPROVED");
      const newRes = await runAs("agent", () =>
        setEnv({ ...base, key: "BRAND_NEW_KEY", value: "temp-value-1", confirm: true, overrideRequestId: newPid }));
      assert.equal(JSON.parse(newRes.content[0].text).status, "FAILURE");
      assert.ok(dispatched.some((d) => d.method === "DELETE" && d.url.includes("BRAND_NEW_KEY")), "rollback deletes the new key");
      assert.equal(envState.has("BRAND_NEW_KEY"), false);
      failVerifyGets = false;

      // ── 6. viewer → executor DENIED, no HTTP ──────────────────────────────
      dispatched = [];
      const viewerRes = await runAs("viewer", () =>
        setEnv({ ...base, key: "NEW_SECRET_KEY", value: SECRET, confirm: true }));
      const viewerDone = JSON.parse(viewerRes.content[0].text);
      assert.equal(viewerDone.status, "DENIED");
      assert.equal(dispatched.length, 0);
    });
    console.log("render env-set HITL (offline handler+executor) PASS");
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
