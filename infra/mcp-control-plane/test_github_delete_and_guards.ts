// বাংলা মন্তব্য (২০২৬-১২-৩০): github.delete_file + secret-scan HITL + create_pr
// stale-base drift — আসল registered handler-এ, সম্পূর্ণ offline (fetch stub)।
// প্রমাণ করে:
//   1. secretContentReasons: পরিচিত credential আকৃতি ধরা পড়ে (label মাত্র, content নয়), পরিষ্কার কোড মুক্ত;
//   2. agent-branch push-এও secret content → HITL_APPROVAL_REQUIRED, কোনো PUT নয়; পরিষ্কার content আগের মতোই যায়;
//   3. delete_file: agent-namespace branch-এ GET(sha)+DELETE স্বায়ত্তশাসিত;
//   4. delete_file: foreign branch → target-bound HITL (কোনো HTTP নয়), approve-এর পর একই target-এই চলে;
//   5. cross-path replay (একই approval id, অন্য path) fail-closed;
//   6. main branch delete assertSafeBranch-এ ব্লক;
//   7. create_pr: base এগিয়ে গেলে baseDrift.behindBy + note; compare ব্যর্থ হলেও PR অক্ষত (status unknown)।
import assert from "node:assert/strict";
import {
  registerIntegrationTools,
  secretContentReasons,
} from "./src/tools/integrations.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

// ── pure secret scan ─────────────────────────────────────────────────────────
assert.deepEqual(secretContentReasons("export const answer = 42;\n"), [], "clean code passes");
assert.deepEqual(secretContentReasons(""), [], "empty content passes");
const leak = secretContentReasons("const k = '-----BEGIN RSA PRIVATE KEY-----\\nMIIabc'");
assert.equal(leak.length, 1);
assert.match(leak[0], /private-key-block/);
assert.ok(!leak[0].includes("MIIabc"), "reason must carry the label only, never content");
assert.match(secretContentReasons("aws = 'AKIAIOSFODNN7EXAMPLE'")[0] ?? "", /aws-access-key-id/);
assert.match(secretContentReasons("const t = 'ghp_" + "a".repeat(24) + "';")[0] ?? "", /github-token/);
assert.match(secretContentReasons("s = 'xoxb-1234567890-abcdefghij'")[0] ?? "", /slack-token/);
assert.deepEqual(secretContentReasons("const task = 'skipped'; // sk- prefix ছাড়া নিরাপদ"), [], "no false positive on ordinary words");
console.log("secretContentReasons (pure) PASS");

async function main(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const savedToken = process.env.GITHUB_TOKEN;
  process.env.GITHUB_TOKEN = "offline-fixture-token";
  const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
  const pushFile = handlers.get("github.push_file")!;
  const deleteFile = handlers.get("github.delete_file")!;
  const createPr = handlers.get("github.create_pr")!;
  assert.ok(deleteFile, "github.delete_file must be registered");
  const base = { owner: "Supremeai-bd", repo: "supremeai" };

  try {
    let dispatched: Array<{ url: string; method: string }> = [];
    await withMockFetch(async (input, init) => {
      const url = String(input);
      const method = String(init?.method ?? "GET");
      dispatched.push({ url, method });
      if (method === "GET" && url.includes("/contents/")) return jsonResponse({ sha: "blob-sha-1" });
      if (method === "DELETE") return jsonResponse({ commit: { sha: "del-commit" } });
      if (method === "PUT") return jsonResponse({ content: { path: "ok" } });
      if (method === "POST" && url.endsWith("/pulls")) return jsonResponse({ number: 7, html_url: "https://example.test/pr/7" }, 201);
      if (method === "GET" && url.includes("/git/ref/heads/")) return jsonResponse({ object: { sha: "head-commit-sha" } });
      if (method === "POST" && url.endsWith("/git/blobs")) return jsonResponse({ sha: "blob-sha-2" });
      if (method === "GET" && url.includes("/git/commits/")) return jsonResponse({ sha: "head-commit-sha", tree: { sha: "tree-sha" } });
      if (method === "POST" && url.endsWith("/git/trees")) return jsonResponse({ sha: "new-tree-sha" });
      if (method === "POST" && url.endsWith("/git/commits")) return jsonResponse({ sha: "new-commit-sha" });
      if (method === "PATCH" && url.includes("/git/refs/heads/")) return jsonResponse({ object: { sha: "new-commit-sha" } });
      if (method === "GET" && url.includes("/compare/")) {
        return compareShouldFail
          ? new Response("boom", { status: 500 })
          : jsonResponse({ status: "diverged", behind_by: 3, ahead_by: 1 });
      }
      return jsonResponse({});
    }, async () => {
      // 2. secret content on an agent branch → HITL, no PUT.
      const secretPush = await runAs("agent", () => pushFile({
        ...base, path: "src/config.py", branch: "agent/work-1", message: "m",
        content: "KEY = '-----BEGIN OPENSSH PRIVATE KEY-----'\n",
      }));
      assert.equal(secretPush.isError, undefined);
      const pendingPush = JSON.parse(secretPush.content[0].text);
      assert.equal(pendingPush.action, "HITL_APPROVAL_REQUIRED");
      assert.match(JSON.stringify(pendingPush.reasons), /private-key-block/);
      assert.deepEqual(dispatched, [], "no PUT before approval");

      // clean content on agent branch → unchanged autonomous PUT.
      dispatched = [];
      const cleanPush = await runAs("agent", () => pushFile({
        ...base, path: "src/ok.py", branch: "agent/work-1", message: "m", content: "print('ok')\n",
      }));
      assert.equal(cleanPush.isError, undefined, cleanPush.content[0]?.text);
      // PUT-এর পর best-effort baseDrift compare GET (২০২৬-১২-৩০) — PUT-ই আসল লেখা।
      assert.deepEqual(dispatched.map((d) => d.method), ["PUT", "GET"]);
      assert.match(dispatched[1].url, /\/compare\/main\.\.\./);

      // 3. delete on agent-namespace branch → GET sha + DELETE, autonomous.
      dispatched = [];
      const del = await runAs("agent", () => deleteFile({
        ...base, path: "old/file.py", branch: "agent/work-1", message: "cleanup",
      }));
      assert.equal(del.isError, undefined, del.content[0]?.text);
      assert.deepEqual(dispatched.map((d) => d.method), ["GET", "DELETE"]);
      assert.match(dispatched[1].url, /\/contents\/old\/file\.py$/);

      // 4. delete on foreign branch → HITL first, no HTTP.
      dispatched = [];
      const delPending = await runAs("agent", () => deleteFile({
        ...base, path: "old/file.py", branch: "release/2026-12",
      }));
      assert.equal(delPending.isError, undefined);
      const pendingDel = JSON.parse(delPending.content[0].text);
      assert.equal(pendingDel.action, "HITL_APPROVAL_REQUIRED");
      assert.deepEqual(dispatched, [], "no HTTP before approval");

      // forged id fails closed.
      const forged = await runAs("agent", () => deleteFile({
        ...base, path: "old/file.py", branch: "release/2026-12", approvalRequestId: "REQ-forged",
      }));
      assert.equal(forged.isError, true);
      assert.deepEqual(dispatched, []);

      // approved → same target dispatches GET+DELETE.
      globalApprovalManager.resolveRequest(pendingDel.requestId, "APPROVED");
      const delOk = await runAs("agent", () => deleteFile({
        ...base, path: "old/file.py", branch: "release/2026-12", approvalRequestId: pendingDel.requestId,
      }));
      assert.equal(delOk.isError, undefined, delOk.content[0]?.text);
      assert.deepEqual(dispatched.map((d) => d.method), ["GET", "DELETE"]);

      // 5. same approval id cannot be replayed for a different path.
      dispatched = [];
      const replay = await runAs("agent", () => deleteFile({
        ...base, path: "other/file.py", branch: "release/2026-12", approvalRequestId: pendingDel.requestId,
      }));
      assert.equal(replay.isError, true, "cross-target replay must fail closed");
      assert.deepEqual(dispatched, [], "no HTTP on replay");

      // 6. main branch delete → blocked outright.
      dispatched = [];
      const mainDel = await runAs("agent", () => deleteFile({ ...base, path: "x.py", branch: "main" }));
      assert.equal(mainDel.isError, true);
      assert.deepEqual(dispatched, []);

      // 7. create_pr drift: behind_by surfaced; compare failure stays honest-unknown.
      dispatched = [];
      compareShouldFail = false;
      const prOk = await runAs("agent", () => createPr({
        ...base, title: "feat: thing", head: "agent/work-1", base: "main",
      }));
      assert.equal(prOk.isError, undefined, prOk.content[0]?.text);
      const prData = JSON.parse(prOk.content[0].text);
      assert.equal(prData.number, 7);
      assert.equal(prData.baseDrift.behindBy, 3);
      assert.match(prData.baseDrift.note ?? "", /moved 3 commit/);

      compareShouldFail = true;
      const prDegraded = await runAs("agent", () => createPr({
        ...base, title: "feat: thing 2", head: "agent/work-2", base: "main",
      }));
      assert.equal(prDegraded.isError, undefined, prDegraded.content[0]?.text);
      const prData2 = JSON.parse(prDegraded.content[0].text);
      assert.equal(prData2.number, 7, "PR still created when drift check fails");
      assert.equal(prData2.baseDrift.status, "unknown");

      // 8. oversize (lockfile incident, ২০২৬-১২-৩০): >256KB content agent branch-এও
      // HITL (refusal নয়) — content-hash-bound approval-এর পর PUT চলে।
      dispatched = [];
      const bigLine = '{"name":"lock-line","version":"1.0.0","resolved":"https://example.test/x.tgz"}\n';
      const bigContent = bigLine.repeat(4000); // ~332KB decoded
      assert.ok(Buffer.byteLength(bigContent, "utf8") > 262_144, "fixture must exceed the 256KB autonomous limit");
      const bigPush = await runAs("agent", () => pushFile({
        ...base, path: "package-lock.json", branch: "feature/frontend-audit-fixes", message: "lock",
        content: bigContent,
      }));
      assert.equal(bigPush.isError, undefined, bigPush.content[0]?.text);
      const bigPending = JSON.parse(bigPush.content[0].text);
      assert.equal(bigPending.action, "HITL_APPROVAL_REQUIRED");
      assert.match(JSON.stringify(bigPending.reasons), /256KB|autonomous limit|content is large/, "oversize reason present");
      assert.deepEqual(dispatched, [], "no PUT before admin approval for oversize");
      globalApprovalManager.resolveRequest(bigPending.requestId, "APPROVED");
      const bigRetry = await runAs("agent", () => pushFile({
        ...base, path: "package-lock.json", branch: "feature/frontend-audit-fixes", message: "lock",
        content: bigContent, approvalRequestId: bigPending.requestId,
      }));
      assert.equal(bigRetry.isError, undefined, bigRetry.content[0]?.text);
      assert.ok(dispatched.some((d) => d.method === "PUT" && d.url.includes("/contents/package-lock.json")), "approved oversize push PUTs");

      // 9. single gate (2026-12-30): decoded >1MB → same HITL as any oversize
      // (no size refusal); after approval the blob/tree flow publishes it.
      dispatched = [];
      const hugeContent = bigLine.repeat(14_000); // ~1.16MB decoded
      assert.ok(Buffer.byteLength(hugeContent, "utf8") > 1_048_576, "fixture must exceed the Contents API limit");
      const hugePush = await runAs("agent", () => pushFile({
        ...base, path: "huge.json", branch: "agent/work-1", message: "huge", content: hugeContent,
      }));
      assert.equal(hugePush.isError, undefined, hugePush.content[0]?.text);
      const hugePending = JSON.parse(hugePush.content[0].text);
      assert.equal(hugePending.action, "HITL_APPROVAL_REQUIRED");
      assert.deepEqual(dispatched, [], "no HTTP before approval for >1MB content either");
      globalApprovalManager.resolveRequest(hugePending.requestId, "APPROVED");
      const hugeRetry = await runAs("agent", () => pushFile({
        ...base, path: "huge.json", branch: "agent/work-1", message: "huge", content: hugeContent,
        approvalRequestId: hugePending.requestId,
      }));
      assert.equal(hugeRetry.isError, undefined, hugeRetry.content[0]?.text);
      assert.ok(dispatched.some((d) => d.method === "POST" && d.url.endsWith("/git/blobs")), "approved >1MB push creates a blob");
      assert.ok(dispatched.some((d) => d.method === "POST" && d.url.endsWith("/git/trees")), "approved >1MB push creates a tree");
      assert.ok(dispatched.some((d) => d.method === "POST" && d.url.endsWith("/git/commits")), "approved >1MB push creates a commit");
      assert.ok(dispatched.some((d) => d.method === "PATCH" && d.url.includes("/git/refs/heads/")), "approved >1MB push advances the ref");
      assert.ok(!dispatched.some((d) => d.method === "PUT" && d.url.includes("/contents/huge.json")), "no Contents PUT over the API limit");
    });
    console.log("github.delete_file + secret-scan + create_pr drift (offline handler) PASS");
  } finally {
    if (savedToken === undefined) delete process.env.GITHUB_TOKEN;
    else process.env.GITHUB_TOKEN = savedToken;
  }
}

let compareShouldFail = false;
main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
