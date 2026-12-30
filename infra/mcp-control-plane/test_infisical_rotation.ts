// বাংলা মন্তব্য (২০২৬-১২-৩০, plan P2-12): secret rotation request flow — আসল
// registered handler-এ, সম্পূর্ণ offline (fetch stub; INFISICAL_TOKEN direct path)।
// প্রমাণ করে:
//   1. viewer fail-closed; agent candidate scan (age>threshold, মান কখনো নয়);
//   2. প্রথম কল → PENDING_APPROVAL (কিছুই বদলায় না), forged id fail-closed;
//   3. admin APPROVED-এর পর retry → APPROVED + audit entry + dashboard নির্দেশ;
//   4. approval-এ অন্তর্ভুক্ত নয় এমন key দিয়ে retry binding fail-closed;
//   5. অজানা key / কোনো candidate নেই → honest, approval তৈরি হয় না।
import assert from "node:assert/strict";
import { registerInfisicalTools } from "./src/tools/infisical.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { globalAuditLogger } from "./src/audit/audit.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function main(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const savedToken = process.env.INFISICAL_TOKEN;
  process.env.INFISICAL_TOKEN = "offline-fixture-infisical-token";
  const handlers = await captureTools(registerInfisicalTools as Parameters<typeof captureTools>[0]);
  const requestRotation = handlers.get("infisical.request_rotation")!;
  assert.ok(requestRotation, "infisical.request_rotation must be registered");

  const daysAgo = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
  const inventory = [
    { _id: "id-old", secretKey: "OLD_API_KEY", version: 3, createdAt: daysAgo(200), secretValue: "SHOULD-NEVER-SURFACE" },
    { _id: "id-mid", secretKey: "MID_KEY", version: 1, createdAt: daysAgo(120) },
    { _id: "id-new", secretKey: "FRESH_KEY", version: 1, createdAt: daysAgo(5) },
  ];

  try {
    await withMockFetch(async (input) => {
      const url = String(input);
      if (url.includes("/api/v3/secrets/raw")) return jsonResponse({ secrets: inventory });
      if (url.includes("/api/v3/secrets")) return jsonResponse({ secrets: [] });
      return jsonResponse({}, 404);
    }, async () => {
      // 1. viewer fail-closed
      const viewer = await runAs("viewer", () => requestRotation({}));
      assert.equal(viewer.isError, true);
      assert.match(viewer.content[0].text, /Forbidden/);

      // candidate scan: >90d → OLD_API_KEY + MID_KEY (oldest first), no values
      const scan = await runAs("agent", () => requestRotation({}));
      assert.equal(scan.isError, undefined, scan.content[0]?.text);
      const scanText = scan.content[0].text;
      assert.ok(!scanText.includes("SHOULD-NEVER-SURFACE"), "values never surface through rotation flow");
      const pending = JSON.parse(scanText);
      assert.equal(pending.status, "PENDING_APPROVAL");
      assert.ok(pending.requestId);
      assert.deepEqual(pending.candidates.map((c: { key: string }) => c.key), ["OLD_API_KEY", "MID_KEY"]);
      assert.ok(pending.candidates[0].ageDays >= 200);

      // 2. forged id fail-closed
      const forged = await runAs("agent", () => requestRotation({ approvalRequestId: "REQ-forged" }));
      assert.equal(forged.isError, true);

      // 4. key outside the approved set → binding refuse (after approval below)
      globalApprovalManager.resolveRequest(pending.requestId, "APPROVED");
      const wrongKey = await runAs("agent", () =>
        requestRotation({ key: "FRESH_KEY", approvalRequestId: pending.requestId }));
      assert.equal(wrongKey.isError, true);
      assert.match(wrongKey.content[0].text, /not issued for this key/);

      // 3. approved retry → APPROVED + audit + dashboard action
      const auditsBefore = globalAuditLogger.getLogs(50).length;
      const done = await runAs("agent", () => requestRotation({ approvalRequestId: pending.requestId }));
      assert.equal(done.isError, undefined, done.content[0]?.text);
      const doneData = JSON.parse(done.content[0].text);
      assert.equal(doneData.status, "APPROVED");
      assert.deepEqual(doneData.rotationKeys, ["OLD_API_KEY", "MID_KEY"]);
      assert.match(doneData.actionRequired, /Infisical dashboard/);
      const auditsAfter = globalAuditLogger.getLogs(50);
      assert.ok(auditsAfter.length > auditsBefore, "rotation confirmation is audited");
      const rotEntry = auditsAfter.filter((e) => e.provider === "infisical" && e.action === "request_rotation").pop();
      assert.equal(rotEntry?.status, "SUCCESS");

      // 5a. unknown explicit key → honest not-found, no approval created
      const unknown = await runAs("agent", () => requestRotation({ key: "DOES_NOT_EXIST" }));
      assert.equal(unknown.isError, true);
      assert.match(unknown.content[0].text, /not found in vault inventory/);

      // 5b. threshold beyond all ages → NO_CANDIDATES
      const none = await runAs("agent", () => requestRotation({ maxAgeDays: 3650 }));
      const noneData = JSON.parse(none.content[0].text);
      assert.equal(noneData.status, "NO_CANDIDATES");
      assert.equal(noneData.scanned, 3);

      console.log("infisical.request_rotation HITL flow (offline handler) PASS");
    });
  } finally {
    if (savedToken === undefined) delete process.env.INFISICAL_TOKEN;
    else process.env.INFISICAL_TOKEN = savedToken;
  }
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
