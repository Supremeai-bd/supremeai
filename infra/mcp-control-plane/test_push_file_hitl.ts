// বাংলা মন্তব্য (2026-12-07 audit P0): github.push_file HITL policy — আসল registered
// handler-এ, সম্পূর্ণ offline (fetch stub)। প্রমাণ করে:
//   1. agent/, bridge/, feature/ ব্রাঞ্চে সাধারণ path-এ autonomous লেখা আগের মতোই চলে;
//   2. অন্য ব্রাঞ্চে HITL ছাড়া কোনো HTTP write হয় না;
//   3. অনুমোদন repo/branch/path/content-এ বাঁধা — অন্য লেখায় পুনঃব্যবহার করা যায় না;
//   4. admin+ নিজেরাই অনুমোদনকারী; TOWER_PUSH_FILE_HITL=always সব agent push-এ HITL চায়।
// বাংলা মন্তব্য (#2911): owner decision 2026-12-26 (সোর্স-কমেন্ট: PUSH_FILE_GOVERNANCE_PATH_
// PATTERNS = []) অনুযায়ী agent ব্রাঞ্চে .github/ সহ যেকোনো ফাইল এখন HITL-ছাড়া যায় — এই
// টেস্টের পুরনো "workflow edit still HITL" দাবি সেই সিদ্ধান্তের আগের; main-এ স্টেল-লাল ছিল।
import assert from "node:assert/strict";
import {
  pushFileHitlReasons,
  pushFileHitlMode,
  registerIntegrationTools,
} from "./src/tools/integrations.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { globalApprovalManager } from "./src/policy/approvals/lifecycle.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

// ── pure policy ────────────────────────────────────────────────────────────
assert.deepEqual(pushFileHitlReasons("agent/1234-fix", "core/x.py", "scoped"), []);
assert.deepEqual(pushFileHitlReasons("bridge/WO-77", "docs/a.md", "scoped"), []);
assert.deepEqual(pushFileHitlReasons("feature/login", "src/app.ts", "scoped"), []);
assert.deepEqual(pushFileHitlReasons("refs/heads/agent/x", "core/x.py", "scoped"), [], "refs/heads/ prefix normalised");
for (const branch of ["chore/deps", "fix/login-bug", "docs/readme", "refactor/router"]) {
  assert.deepEqual(pushFileHitlReasons(branch, "core/x.py", "scoped"), [], `${branch} is an agent namespace`);
  // বাংলা মন্তব্য: owner decision 2026-12-26 — agent-ব্রাঞ্চে workflow এডিটও এখন autonomous;
  assert.deepEqual(
    pushFileHitlReasons(branch, ".github/workflows/ci.yml", "scoped"),
    [],
    `${branch} workflow edit is autonomous now (owner decision 2026-12-26)`,
  );
}
for (const branch of ["arena/abc-supremeai", "sync/public", "mirror/x", "release/2.5", "gh-pages", "agentx/evil", "bot/sync-deps"]) {
  assert.equal(pushFileHitlReasons(branch, "core/x.py", "scoped").length, 1, `${branch} must need HITL`);
}
for (const path of [
  ".github/workflows/ci.yml", ".github/actions/setup/action.yml", ".github/constitution/rules.yml",
  "CODEOWNERS", ".github/CODEOWNERS", "AGENTS.md", "public-mirror/AGENTS.md",
  "config/owner_approvers.json", "render.yaml", "./.github/workflows/x.yml",
  "infra/mcp-control-plane/src/policy/auth.context.ts",
]) {
  // বাংলা মন্তব্য: governance-path HITL owner decision 2026-12-26-তে বাদ (patterns খালি);
  // প্যাটার্ন-তালিকা ভবিষ্যতে পুনঃসক্রিয় হলে এই লুপ আবার ভরতে হবে — সেটা সচেতন owner-সিদ্ধান্ত।
  assert.deepEqual(
    pushFileHitlReasons("agent/1-x", path, "scoped"),
    [],
    `${path} is autonomous on agent branches (governance-path HITL retired 2026-12-26)`,
  );
}
assert.deepEqual(pushFileHitlReasons("agent/1-x", "docs/github-notes.md", "scoped"), [], "non-governance paths stay autonomous");
assert.equal(pushFileHitlReasons("agent/1-x", "core/x.py", "always").length, 1);
assert.equal(pushFileHitlMode("always"), "always");
assert.equal(pushFileHitlMode(" ALWAYS "), "always");
for (const raw of [undefined, "", "off", "false", "0", "scoped"]) {
  assert.equal(pushFileHitlMode(raw), "scoped", `unknown mode '${raw}' must not disable the gate`);
}
console.log("push_file HITL policy (pure) PASS");

// ── registered handler, offline ───────────────────────────────────────────
async function handlerTests(): Promise<void> {
  process.env.MCP_ADMIN_KEY ||= "test-only-admin-key-for-hitl-signing";
  const saved = { token: process.env.GITHUB_TOKEN, mode: process.env.TOWER_PUSH_FILE_HITL };
  process.env.GITHUB_TOKEN = "offline-fixture-token";
  delete process.env.TOWER_PUSH_FILE_HITL;
  const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
  const push = handlers.get("github.push_file")!;
  assert.ok(push, "github.push_file must be registered");
  const base = { owner: "Supremeai-bd", repo: "supremeai", message: "m", content: "hello\n" };
  const contentsUrl = (path: string) => `https://api.github.com/repos/Supremeai-bd/supremeai/contents/${path}`;

  try {
    let dispatched: string[] = [];
    await withMockFetch(async (input, init) => {
      assert.equal(init?.method, "PUT");
      dispatched.push(String(input));
      return jsonResponse({ content: { path: "ok" } });
    }, async () => {
      // 1. autonomous agent-branch write: unchanged behaviour, exactly one PUT.
      const okRes = await runAs("agent", () => push({ ...base, path: "docs/a.md", branch: "agent/9-docs" }));
      assert.equal(okRes.isError, undefined, okRes.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl("docs/a.md")]);

      // 2. foreign branch → HITL, no HTTP.
      dispatched = [];
      const pendingRes = await runAs("agent", () => push({ ...base, path: "core/x.py", branch: "arena/abc-supremeai" }));
      assert.equal(pendingRes.isError, undefined);
      const pending = JSON.parse(pendingRes.content[0].text);
      assert.equal(pending.action, "HITL_APPROVAL_REQUIRED");
      assert.match(pending.reasons[0], /outside the agent work namespaces/);
      assert.deepEqual(dispatched, [], "no write before approval");

      // 2b. workflow file on an agent branch → autonomous now (owner decision 2026-12-26):
      // write dispatches without HITL; assert the PUT actually happened.
      dispatched = [];
      const wfRes = await runAs("agent", () => push({ ...base, path: ".github/workflows/x.yml", branch: "agent/9-x" }));
      assert.equal(wfRes.isError, undefined, wfRes.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl(".github/workflows/x.yml")]);

      // 2c. invalid approval ids fail closed.
      dispatched = []; // 2b এখন বৈধ PUT করে (owner decision) — তাই এখানে কাউন্টার রিসেট
      const rejected = globalApprovalManager.createRequest({ provider: "github", action: "push_file" }, {});
      globalApprovalManager.resolveRequest(rejected.id, "REJECTED");
      for (const id of ["REQ-forged", pending.requestId, rejected.id]) {
        const res = await runAs("agent", () => push({ ...base, path: "core/x.py", branch: "arena/abc-supremeai", approvalRequestId: id }));
        assert.equal(res.isError, true, `approval id ${id} must fail closed`);
      }
      assert.deepEqual(dispatched, []);

      // 3. approved → the exact same write dispatches once …
      globalApprovalManager.resolveRequest(pending.requestId, "APPROVED");
      const approvedRes = await runAs("agent", () =>
        push({ ...base, path: "core/x.py", branch: "arena/abc-supremeai", approvalRequestId: pending.requestId }));
      assert.equal(approvedRes.isError, undefined, approvedRes.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl("core/x.py")]);

      // … but the approval cannot be replayed for other content, path, branch or repo.
      dispatched = [];
      for (const variant of [
        { content: "tampered\n" },
        { path: "core/other.py" },
        { branch: "release/2.5" },
        { repo: "supremeai-public" },
      ]) {
        const res = await runAs("agent", () => push({
          ...base, path: "core/x.py", branch: "arena/abc-supremeai", approvalRequestId: pending.requestId, ...variant,
        }));
        assert.equal(res.isError, true, `replay with ${JSON.stringify(variant)} must be blocked`);
        assert.match(res.content[0].text, /not issued for this exact write/);
      }
      assert.deepEqual(dispatched, [], "no replayed write reached GitHub");

      // 4. admin is its own approver.
      const adminRes = await runAs("admin", () => push({ ...base, path: ".github/workflows/x.yml", branch: "arena/abc" }));
      assert.equal(adminRes.isError, undefined, adminRes.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl(".github/workflows/x.yml")]);

      // 4b. strict mode: even an agent-branch write needs HITL.
      dispatched = [];
      process.env.TOWER_PUSH_FILE_HITL = "always";
      const strictRes = await runAs("agent", () => push({ ...base, path: "docs/a.md", branch: "agent/9-docs" }));
      assert.equal(JSON.parse(strictRes.content[0].text).action, "HITL_APPROVAL_REQUIRED");
      assert.deepEqual(dispatched, []);
    });
    console.log("push_file HITL registered handler PASS: autonomous agent-branch write, HITL + binding elsewhere (offline)");
  } finally {
    if (saved.token === undefined) delete process.env.GITHUB_TOKEN; else process.env.GITHUB_TOKEN = saved.token;
    if (saved.mode === undefined) delete process.env.TOWER_PUSH_FILE_HITL; else process.env.TOWER_PUSH_FILE_HITL = saved.mode;
  }
}

handlerTests().catch((e) => {
  console.error("push_file HITL test suite failed:", e);
  process.exit(1);
});
