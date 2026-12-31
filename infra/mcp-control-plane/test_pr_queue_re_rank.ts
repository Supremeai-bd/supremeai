/**
 * pr_queue.re_rank — agent-facing rank changer (fetch-stubbed, no network).
 *
 * বাংলা: ইউজার-চাহিদা — "agent-রা MCP-টুল দিয়ে rank change করতে পারবে"।
 * এই টেস্ট পুরো-চেইন গেট করে: pure lib (parse/serialize/ops/validation) +
 * টুল-হ্যান্ডলার (queue পড়া → অপ → CAS লেখা → queue:rank-N label sync)।
 */
import assert from "node:assert/strict";
import {
  applyPrQueueOp,
  assertValidEntries,
  parsePrQueue,
  planQueueLabels,
  serializePrQueue,
  type PrQueueEntry,
} from "./src/lib/pr_queue.js";
import { registerIntegrationTools } from "./src/tools/integrations.tools.js";
import { installFetchStub, runAs } from "./test_fetch_stub.js";

const SAMPLE = `# ============================================================================
# SupremeAI PR Priority Queue — Dynamic Rank SSOT (cross-repo)
# ============================================================================
# বাংলা: rank = তালিকার অবস্থান (1..N)।
# ============================================================================
schema_version: 1
policy_ref: pr_pipeline_policy
queue:
  - pr: 1117
    repo: supremeai
    level: 1
    lane: bridge
    status: open
    reason: "HealthStatus vocabulary"
  - pr: 1119
    repo: supremeai
    level: 1
    lane: bridge
    status: open
    reason: "VisionAnalyzer crash"
  - pr: 301
    repo: supremeai-public
    level: 2
    lane: owner-merge
    status: open
    reason: "backend-origin SSOT"
`;

const { recorded, setResponder } = installFetchStub({});

async function main(): Promise<void> {
  console.log("=== Testing pr_queue.re_rank (agent rank changer) ===");

  // ── ১. pure lib: parse/serialize roundtrip byte-stable ──────────────────
  const parsed = parsePrQueue(SAMPLE);
  assert.equal(parsed.entries.length, 3);
  assert.equal(parsed.entries[2].repo, "supremeai-public", "cross-repo entry সংরক্ষিত");
  assert.equal(serializePrQueue(parsed.header, parsed.entries), SAMPLE, "roundtrip byte-identical (header অক্ষত)");

  // ── ২. ops ───────────────────────────────────────────────────────────────
  const promoted = applyPrQueueOp(parsed.entries, { action: "promote", pr: 301, repo: "supremeai-public", reason: "owner ready", agentId: "a1" });
  assert.equal(promoted[0].pr, 301, "promote → rank-1");
  const moved = applyPrQueueOp(parsed.entries, { action: "set_position", pr: 1119, position: 3, reason: "dep order", agentId: "a1" });
  assert.equal(moved[2].pr, 1119);
  const demoted = applyPrQueueOp(parsed.entries, { action: "demote", pr: 1117, reason: "later", agentId: "a1" });
  assert.equal(demoted[2].pr, 1117);
  const added = applyPrQueueOp(parsed.entries, { action: "add", pr: 1124, level: 1, lane: "agent", reason: "critical", agentId: "a1" });
  assert.equal(added[3].pr, 1124, "add → শেষ-অবস্থান");
  const removed = applyPrQueueOp(parsed.entries, { action: "remove", pr: 1117, reason: "merged", agentId: "a1" });
  assert.ok(!removed.some((e) => e.pr === 1117));
  const fixed = applyPrQueueOp(parsed.entries, { action: "set_status", pr: 1119, status: "needs-fix", fixNote: "cast bug", reason: "ci", agentId: "a1" });
  assert.equal(fixed[1].status, "needs-fix");
  assert.equal(fixed[1].fixNote, "cast bug");
  const leveled = applyPrQueueOp(parsed.entries, { action: "promote", pr: 301, repo: "supremeai-public", level: 1, reason: "owner hotfix", agentId: "a1" });
  assert.equal(leveled[0].pr, 301);
  assert.equal(leveled[0].level, 1, "promote+level → স্থায়ী-প্রায়োরিটি (reconcile (level, PR#)-ক্রমে টিকে)");
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "promote", pr: 301, repo: "supremeai-public", level: 9, reason: "x", agentId: "a1" }), /invalid level/);

  // ── ৩. validation ────────────────────────────────────────────────────────
  assert.throws(() => assertValidEntries([{ pr: 1, repo: "unknown-x", level: 1, lane: "bridge", status: "open", reason: "x" }]), /cross-repo/);
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "promote", pr: 1117, reason: "", agentId: "a1" }), /reason is required/);
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "promote", pr: 1117, reason: "x", agentId: "" }), /agentId is required/);
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "set_status", pr: 1119, status: "needs-fix", reason: "x", agentId: "a1" }), /fixNote/);
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "add", pr: 1117, reason: "x", agentId: "a1" }), /duplicate/);
  assert.throws(() => applyPrQueueOp(parsed.entries, { action: "promote", pr: 9999, reason: "x", agentId: "a1" }), /not in the queue/);

  // ── ৪. টুল-হ্যান্ডলার এন্ড-টু-এন্ড (fetch-stub) ───────────────────────────
  process.env.GITHUB_TOKEN = "test-token";
  const handlers = new Map<string, (args: Record<string, unknown>) => Promise<{ content: Array<{ type: string; text: string }>; isError?: boolean }>>();
  const fakeServer = {
    tool(name: string, _desc: string, _schema: unknown, _opts: unknown, handler: (args: Record<string, unknown>) => Promise<{ content: Array<{ type: string; text: string }>; isError?: boolean }>) {
      handlers.set(name, handler);
    },
  } as unknown as Parameters<typeof registerIntegrationTools>[0];
  await registerIntegrationTools(fakeServer);
  const reRank = handlers.get("pr_queue.re_rank");
  assert.ok(reRank, "pr_queue.re_rank নিবন্ধিত-ই নেই");

  // সুখী-পথ: promote 301 → CAS PUT + label sync
  let putPayload: { content?: string; sha?: string; message?: string } | null = null;
  setResponder((req) => {
    if (req.method === "GET" && req.url.includes("/contents/config/pr_pipeline_queue.yaml")) {
      return { status: 200, body: { sha: "filesha123", encoding: "base64", content: Buffer.from(SAMPLE, "utf8").toString("base64") } };
    }
    if (req.method === "PUT" && req.url.includes("/contents/config/pr_pipeline_queue.yaml")) {
      putPayload = JSON.parse(req.body ?? "{}");
      return { status: 200, body: { commit: { sha: "newsha" } } };
    }
    if (req.method === "GET" && req.url.includes("/labels")) {
      return { status: 200, body: [{ name: "bug" }, { name: "queue:rank-3" }] };
    }
    if (req.method === "PUT" && req.url.includes("/labels")) {
      return { status: 200, body: [] };
    }
    if (req.method === "POST" && req.url.includes("/labels")) {
      return { status: 201, body: {} };
    }
    return { status: 404, body: { message: "unexpected:" + req.method + ":" + req.url } };
  });
  const good = await runAs("agent", () => reRank!({ action: "promote", pr: 301, repo: "supremeai-public", reason: "owner requested rank 1", agentId: "arena-agent" }));
  assert.equal(good.isError, undefined, "সুখী-পথ isError হবে না: " + (good.isError ? good.content[0].text.slice(0, 200) : ""));
  const parsedOut = JSON.parse(good.content[0].text);
  assert.equal(parsedOut?.previousRank, 3);
  assert.equal(parsedOut.newRank, 1);
  assert.ok(parsedOut.labelsSynced, "label sync বেস্ট-এফোর্ট সফল");
  assert.ok(putPayload && typeof putPayload.sha === "string" && putPayload.sha === "filesha123", "CAS sha ফুল-৪০-অক্ষরের বদলে ফেচ-করা sha-ই");
  const written = Buffer.from(String(putPayload?.content), "base64").toString("utf8");
  const roundTrip = parsePrQueue(written);
  assert.equal(roundTrip.entries[0].pr, 301, "PUT-করা ফাইলে 301 rank-1");
  assert.ok(String(putPayload?.message).includes("[agent:arena-agent]"), "কমিট-মেসেজে attribution");
  const labelPuts = recorded.filter((r) => r.method === "PUT" && r.url.includes("/issues/"));
  assert.ok(labelPuts.length >= 3, "সব-এন্ট্রির label sync (≥3 PUT)");

  // role-guard: visitor-কল ব্লকড
  const denied = await runAs("viewer", () => reRank!({ action: "promote", pr: 301, repo: "supremeai-public", reason: "x", agentId: "a" }));
  assert.equal(denied.isError, true, "agent রোলের নিচে কল ব্লক হবে");
  assert.match(denied.content[0].text, /Forbidden/);

  // অজানা-PR → স্পষ্ট-বার্তা (/pulls আনতে ব্যর্থ → fail-open, reconcile কিছুই বদলায় না)
  setResponder((req) => {
    if (req.method === "GET" && req.url.includes("/contents/")) {
      return { status: 200, body: { sha: "filesha123", encoding: "base64", content: Buffer.from(SAMPLE, "utf8").toString("base64") } };
    }
    if (req.method === "GET" && req.url.includes("/pulls?state=open")) {
      return { status: 500, body: { message: "rate limited" } };
    }
    return { status: 200, body: {} };
  });
  const missing = await runAs("agent", () => reRank!({ action: "promote", pr: 5555, reason: "nope", agentId: "arena-agent" }));
  assert.equal(missing.isError, true);
  assert.match(missing.content[0].text, /not in the queue/);

  // ── ৫. live-reconcile wired through the real handler (2026-12-02 incident) ──
  // SAMPLE এর 1117 ইতিমধ্যে মার্জড (live সেটে নেই); handler নিজেই সেটি বাদ দেবে
  // এবং queue-বহির্ভূত live PR 1130-কে যোগ করবে — কোনো explicit remove/add ছাড়াই।
  let reconcilePut: { content?: string; sha?: string } | null = null;
  setResponder((req) => {
    if (req.method === "GET" && req.url.includes("/contents/config/pr_pipeline_queue.yaml")) {
      return { status: 200, body: { sha: "filesha999", encoding: "base64", content: Buffer.from(SAMPLE, "utf8").toString("base64") } };
    }
    if (req.method === "PUT" && req.url.includes("/contents/config/pr_pipeline_queue.yaml")) {
      reconcilePut = JSON.parse(req.body ?? "{}");
      return { status: 200, body: { commit: { sha: "newsha2" } } };
    }
    if (req.method === "GET" && req.url.includes("/repos/Supremeai-bd/supremeai/pulls?state=open")) {
      return req.url.includes("page=1")
        ? { status: 200, body: [{ number: 1119 }, { number: 1130 }] }
        : { status: 200, body: [] };
    }
    if (req.method === "GET" && req.url.includes("/repos/Supremeai-bd/supremeai-blood/pulls?state=open")) {
      // বাংলা মন্তব্য (#3147): KNOWN_REPOS-এর তৃতীয় repo — live-এ ০টি open PR; মক-এ
      // এটা না থাকলে 404-fallback live[supremeai-blood]=null → reconcile পুরোপুরি no-op।
      return { status: 200, body: [] };
    }
    if (req.method === "GET" && req.url.includes("/repos/Supremeai-bd/supremeai-public/pulls?state=open")) {
      return req.url.includes("page=1") ? { status: 200, body: [{ number: 301 }] } : { status: 200, body: [] };
    }
    if (req.method === "GET" && req.url.includes("/labels")) return { status: 200, body: [] };
    if (req.method === "PUT" && req.url.includes("/labels")) return { status: 200, body: [] };
    if (req.method === "POST" && req.url.includes("/labels")) return { status: 201, body: {} };
    return { status: 404, body: { message: "unexpected:" + req.method + ":" + req.url } };
  });
  const healed = await runAs("agent", () => reRank!({ action: "set_status", pr: 1119, status: "needs-fix", fixNote: "flaky test", reason: "ci red", agentId: "arena-agent" }));
  assert.equal(healed.isError, undefined, "healed call সফল হওয়া উচিত: " + (healed.isError ? healed.content[0].text.slice(0, 300) : ""));
  const healedOut = JSON.parse(healed.content[0].text);
  assert.deepEqual(healedOut.reconciled.dropped, ["supremeai#1117"], "মার্জড 1117 স্বয়ংক্রিয়ভাবে বাদ গেছে — কোনো explicit remove লাগেনি");
  assert.deepEqual(healedOut.reconciled.added, ["supremeai#1130"], "queue-বহির্ভূত live PR 1130 স্বয়ংক্রিয়ভাবে যোগ হয়েছে");
  assert.ok(!healedOut.queue.some((e: { pr: number }) => e.pr === 1117), "চূড়ান্ত queue-তে 1117 নেই");
  assert.ok(healedOut.queue.some((e: { pr: number }) => e.pr === 1130), "চূড়ান্ত queue-তে 1130 আছে");
  const writtenHealed = Buffer.from(String(reconcilePut?.content), "base64").toString("utf8");
  assert.ok(!writtenHealed.includes("pr: 1117"), "লেখা ফাইলেও 1117 নেই — CAS-write reconciled-queue-ই রাখে");

  // explicit 'add' যেন নিজের PR-কে reconcile-এর জেনেরিক auto-add দিয়ে ছাপিয়ে না যায়
  const added2 = await runAs("agent", () => reRank!({ action: "add", pr: 1130, level: 1, lane: "bridge", reason: "my own critical fix", agentId: "arena-agent" }));
  assert.equal(added2.isError, undefined, "নিজের live PR explicit-add করলে duplicate এরর আসা উচিত নয়: " + (added2.isError ? added2.content[0].text.slice(0, 300) : ""));
  const added2Out = JSON.parse(added2.content[0].text);
  const own = added2Out.queue.find((e: { pr: number }) => e.pr === 1130);
  assert.equal(own.lane, "bridge", "agent-এর explicit lane auto-reconcile-এর জেনেরিক 'agent' দিয়ে ওভাররাইট হয়নি");

  // বাংলা (2026-12-03 বাগ): needs-fix/blocked/admin-hold PR rank পায় না, rank ক্রমিক,
  // hold:owner-review কখনো মোছে না, পুরনো rank বদলে যায়।
  const mk = (pr: number, status: PrQueueEntry["status"]): PrQueueEntry =>
    ({ pr, repo: "supremeai", level: 1, lane: "bridge", status, reason: "t" } as PrQueueEntry);
  const plan = planQueueLabels(
    [mk(1, "needs-fix"), mk(2, "open"), mk(3, "open"), mk(4, "blocked"), mk(5, "open")],
    [["queue:rank-1", "bug"], ["hold:owner-review", "queue:rank-2"], ["queue:rank-9"], [], ["hold:needs-fix"]],
  );
  assert.deepEqual(plan[0], ["bug", "hold:needs-fix"], "needs-fix → rank নয়, পুরনো rank মোছে");
  assert.deepEqual(plan[1], ["hold:owner-review"], "admin-hold অক্ষত, rank নয়");
  assert.deepEqual(plan[2], ["queue:rank-1"], "প্রথম যোগ্য PR = rank-1 (ফাঁক নেই)");
  assert.deepEqual(plan[3], ["queue:blocked"], "blocked → rank নয়");
  assert.deepEqual(plan[4], ["queue:rank-2"], "status open হলে পুরনো needs-fix সরে, পরের rank");

  console.log("✅ All pr_queue.re_rank tests PASSED!");
}

main().catch((e) => {
  console.error("pr_queue.re_rank test suite failed:", e);
  process.exit(1);
});

