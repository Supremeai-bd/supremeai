/**
 * #1057 — github.create_branch tool core tests (fetch-stubbed, no network).
 *
 * বাংলা মন্তব্য: মাল্টি-এজেন্ট ওয়ার্কফ্লোর প্রথম বাধা ছিল ব্রাঞ্চ-তৈরির টুল না থাকা।
 * এই টেস্টগুলো create_branch কোর-লজিককে গেট করে: base-head রেজোলিউশন, refs-POST
 * পেলোড, নাম-ভ্যালিডেশন, same-base রিফিউজাল, আর Constitution-এর main-ব্লক।
 */
import assert from "node:assert/strict";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";
import { assertSafeBranch, createBranchFromBase, BRANCH_NAME_RE } from "./src/tools/integrations.tools.js";

interface RecordedRequest {
  url: string;
  method?: string;
  body?: string;
}

const recorded: RecordedRequest[] = [];
let responder: (req: RecordedRequest) => { status: number; body: unknown } = () => ({
  status: 200,
  body: { ref: "refs/heads/agent/x", object: { sha: "deadbeef" } },
});

// httpJson গ্লোবাল fetch ব্যবহার করে — এখানে স্টাব করা হলো
(globalThis as { fetch: typeof fetch }).fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const req: RecordedRequest = {
    url: String(input),
    method: init?.method,
    body: typeof init?.body === "string" ? init.body : undefined,
  };
  recorded.push(req);
  const res = responder(req);
  return new Response(typeof res.body === "string" ? res.body : JSON.stringify(res.body), {
    status: res.status,
    headers: { "Content-Type": "application/json" },
  }) as unknown as Response;
}) as typeof fetch;

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function main(): Promise<void> {
  console.log("=== Testing github.create_branch core (#1057) ===");

  // ১. সুখী-পথ: base-head রেজোলভ → refs-POST সঠিক পেলোডসহ
  process.env.GITHUB_TOKEN = "test-token";
  responder = (req) => {
    if (req.method === "GET") {
      assert.ok(req.url.endsWith("/git/ref/heads/main"), "must resolve base-head from main");
      return { status: 200, body: { ref: "refs/heads/main", object: { sha: "bashead123" } } };
    }
    return { status: 201, body: { ref: "refs/heads/agent/fix-x", object: { sha: "bashead123" } } };
  };
  const data = (await createBranchFromBase("Supremeai-bd", "supremeai", "agent/fix-x")) as {
    ref: string;
  };
  assert.equal(data.ref, "refs/heads/agent/fix-x");
  const post = recorded.find((r) => r.method === "POST");
  assert.ok(post, "refs POST must happen");
  assert.ok(post.url.endsWith("/git/refs"), "POST must hit git/refs");
  const payload = JSON.parse(post.body ?? "{}") as { ref: string; sha: string };
  assert.equal(payload.ref, "refs/heads/agent/fix-x");
  assert.equal(payload.sha, "bashead123");

  // ২. কাস্টম base_branch
  recorded.length = 0;
  responder = (req) => {
    if (req.method === "GET") {
      assert.ok(req.url.endsWith(encodeURIComponent("feature/base")), "custom base must be resolved");
      return { status: 200, body: { object: { sha: "custombase" } } };
    }
    return { status: 201, body: {} };
  };
  await createBranchFromBase("Supremeai-bd", "supremeai", "agent/fix-y", "feature/base");
  assert.equal(JSON.parse(recorded.find((r) => r.method === "POST")?.body ?? "{}").sha, "custombase");

  // ৩. same-base রিফিউজাল
  await assert.rejects(
    () => createBranchFromBase("Supremeai-bd", "supremeai", "agent/same", "agent/same"),
    /must differ from base branch/,
  );

  // ৪. অবৈধ নাম
  await assert.rejects(
    () => createBranchFromBase("Supremeai-bd", "supremeai", "agent/bad name with spaces"),
    /Invalid branch name/,
  );
  assert.ok(!BRANCH_NAME_RE.test("agent/bad name"), "charset regex must reject spaces");

  // ৫. base-head রেজোলভ ব্যর্থ → স্পষ্ট এরর
  responder = () => ({ status: 404, body: { message: "Not Found" } });
  await assert.rejects(
    () => createBranchFromBase("Supremeai-bd", "supremeai", "agent/fix-z"),
    /Could not resolve head SHA/,
  );

  // ৬. টুকেন-অনুপস্থিতি → স্পষ্ট এরর
  delete process.env.GITHUB_TOKEN;
  delete process.env.GH_TOKEN;
  responder = () => ({ status: 200, body: { object: { sha: "x" } } });
  await assert.rejects(() => createBranchFromBase("Supremeai-bd", "supremeai", "agent/no-token"), /not configured/);

  // ৭. Constitution গার্ড: নতুন ব্রাঞ্চ main/master হতে পারবে না (টুল-স্তরে assertSafeBranch)
  assert.throws(() => assertSafeBranch("main", "github.create_branch"), /protected branch/);
  assert.throws(() => assertSafeBranch(undefined, "github.create_branch"), /protected branch/);
  assert.doesNotThrow(() => assertSafeBranch("agent/ok", "github.create_branch"));

  console.log("✅ All github.create_branch core tests PASSED!");
}

main().catch((e) => {
  console.error("create_branch test suite failed:", e);
  process.exit(1);
});
