import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { labelPolicy, normalizeIssueLabels, validateNewIssueLabels, prepareIssueLabels } from "./src/lib/issue_label_policy.js";
import { createIssue } from "./src/adapters/github/index.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { registerIntegrationTools } from "./src/tools/integrations.tools.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";
import type { HttpOptions, HttpResponse } from "./src/lib/http.js";

const base = "https://api.github.com/repos/Supremeai-bd/supremeai";
const response = (data: unknown, status = 200): HttpResponse<unknown> => ({ ok: status < 300, status, data, latencyMs: 0 });
for (const [alias, target] of Object.entries(labelPolicy.aliases)) {
  assert.deepEqual(normalizeIssueLabels([` ${alias.toUpperCase()} `, target]), [target]);
}
// বাংলা (#2063): ১৭ = লাইভে থাকা/জীবিত সব মানব-লেবেল (retired সহ) → `existing_human`।
// `human` এখন ক্যানন admission পুল (১২): retired নাম নতুন লেবেল হিসেবে তৈরি হবে না।
assert.equal(Object.values(labelPolicy.existing_human ?? labelPolicy.human).flat().length, 17);
assert.equal(Object.values(labelPolicy.human).flat().length, 12);
// বাংলা (#2063): retired নামগুলো (#2049 SSOT) এখন **alias** — normalize করলে উত্তরসূরিতে
// যায়, আর নতুন লেবেল তৈরি করতে হলে ক্যানন পুলই লাগে (`canonical_human`)। যেগুলো
// alias নয় (priority-ভিন্ন `area:memory`, ঘোষিত-নয় `queue:rank-99`) অপরিবর্তিত থাকে।
assert.deepEqual(normalizeIssueLabels(["P1-major", "medium", "risk:major", "area:memory", "queue:rank-99"]),
  ["P1-high", "medium", "risk:major", "area:memory", "queue:rank-99"]);
assert.throws(() => validateNewIssueLabels(["area:typo"], new Set()), /Unapproved/);
assert.deepEqual(validateNewIssueLabels(["legacy-custom"], new Set(["LEGACY-CUSTOM"])), ["legacy-custom"]);
assert.throws(() => validateNewIssueLabels(["bug", "enhancement"], new Set()), /Conflicting/);
for (const label of ["constructor", "__proto__", "toString"]) {
  assert.deepEqual(normalizeIssueLabels([label]), [label]);
  assert.throws(() => validateNewIssueLabels([label], new Set()), /Unapproved/);
}

// বাংলা: Python/TS policy semantics-ও parity; শুধু JSON-byte equality নয়।
const vectors = [
  ...Object.entries(labelPolicy.aliases).map(([alias, target]) => [alias, target]),
  ["BUG", "type:bug", " ", "P1-major", "risk:major"],
  ["documentation", "type:ledger"], ["bug", "status:claimed"], ["bug", "status:in-progress"],
  ["constructor", "__proto__", "toString"],
];
const python = spawnSync("python3", ["-c", "import json,sys; from issue_label_policy import normalize_labels; print(json.dumps([normalize_labels(v) for v in json.load(sys.stdin)]))"], {
  cwd: fileURLToPath(new URL("./sidecars/", import.meta.url)), input: JSON.stringify(vectors), encoding: "utf8",
});
assert.equal(python.status, 0, python.stderr);
assert.deepEqual(vectors.map(normalizeIssueLabels), JSON.parse(python.stdout));

let calls: Array<{ url: string; opts?: HttpOptions }> = [];
const paginated = async (url: string, opts?: HttpOptions) => {
  calls.push({ url, opts });
  if (url.endsWith("page=1")) return response(Array.from({ length: 100 }, (_, i) => ({ name: `legacy-${i}` })));
  if (url.endsWith("page=2")) return response([{ name: "type:bug" }]);
  throw new Error(`Unexpected request ${url}`);
};
assert.deepEqual(await prepareIssueLabels(["bug"], base, {}, paginated), ["type:bug"]);
assert.equal(calls.length, 2);
assert.ok(calls.every((x) => !x.opts?.method));

calls = [];
const empty = async (url: string, opts?: HttpOptions) => {
  calls.push({ url, opts }); return response([]);
};
await assert.rejects(prepareIssueLabels(["bug", "area:typo"], base, {}, empty), /Unapproved/);
assert.equal(calls.length, 1, "whole batch admission must precede first POST");
await assert.rejects(prepareIssueLabels(["bug"], base, {}, async () => response({}, 403)), /inventory/);
await assert.rejects(prepareIssueLabels(["bug"], base, {}, async () => response([{}])), /Malformed/);
let pages = 0;
await assert.rejects(prepareIssueLabels(["bug"], base, {}, async () => {
  pages++; return response(Array.from({ length: 100 }, (_, i) => ({ name: `label-${pages}-${i}` })));
}), /cap reached/);
assert.equal(pages, 50);
for (const raced of [true, false]) {
  let reads = 0;
  const run = prepareIssueLabels(["bug"], base, {}, async (_url, opts) => {
    if (opts?.method === "POST") return response({ message: "validation" }, 422);
    return response(++reads > 1 && raced ? [{ name: "type:bug" }] : []);
  });
  if (raced) assert.deepEqual(await run, ["type:bug"]);
  else await assert.rejects(run, /creation failed/);
}
await prepareIssueLabels(["foreign-label"], "https://api.github.com/repos/other/repo", {}, async () => { throw new Error("must not dispatch"); });

// বাংলা: আসল create adapter/registered edit handler পরীক্ষা; সমস্ত HTTP mocked।
const saved = process.env.GITHUB_TOKEN;
process.env.GITHUB_TOKEN = "offline-label-policy-fixture";
try {
  let posted: any;
  await withMockFetch(async (input, init) => {
    const url = String(input);
    if (url.includes("/labels?")) return jsonResponse([{ name: "type:bug" }]);
    assert.equal(url, `${base}/issues`);
    posted = JSON.parse(String(init?.body));
    return jsonResponse({ number: 9999, html_url: "https://github.com/Supremeai-bd/supremeai/issues/9999" }, 201);
  }, async () => {
    await createIssue("supremeai", "offline fixture", "no live write", ["bug"]);
    assert.deepEqual(posted.labels, ["type:bug"]);
  });
  const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
  const context: RequestContext = { clientId: "offline-label-policy", role: "agent", clientName: "offline" } as RequestContext;
  await withMockFetch(async (input, init) => {
    const url = String(input);
    if (url.includes("/labels?")) return jsonResponse([{ name: "type:bug" }, { name: "P1-high" }]);
    assert.equal(url, `${base}/issues/9999`);
    assert.equal(init?.method, "PATCH");
    posted = JSON.parse(String(init?.body));
    return jsonResponse({ number: 9999 });
  }, async () => {
    const handler = handlers.get("github.edit_issue")!;
    const result = await RequestContextStore.run(context, () => handler({ repo: "supremeai", owner: "Supremeai-bd", issue_number: 9999, labels: ["bug", "P1-high"] }));
    assert.ok(!result.isError, result.content[0]?.text);
    assert.deepEqual(posted.labels, ["type:bug", "P1-high"]);
    const blocked = await RequestContextStore.run(context, () => handler({ repo: "supremeai", owner: "Supremeai-bd", issue_number: 9999, labels: ["area:typo"] }));
    assert.equal(blocked.isError, true);
  });
} finally {
  if (saved === undefined) delete process.env.GITHUB_TOKEN; else process.env.GITHUB_TOKEN = saved;
}
assert.ok(readFileSync(new URL("./Dockerfile", import.meta.url), "utf8").includes("COPY sidecars ./sidecars"));
console.log("PASS — static 17-label policy, Python/TS parity, safe admission, pagination, verified races, real create/edit wiring (offline)");
