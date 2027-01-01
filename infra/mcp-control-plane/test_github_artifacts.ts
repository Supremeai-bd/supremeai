/**
 * বাংলা: offload করা public run purge-এর পর agent যেন তার log খুঁজে পায় —
 * (১) failed-log snippet error-anchor-কেন্দ্রিক, (২) 404 = RUN_NOT_FOUND + archive-এর ঠিকানা,
 * (৩) artifact zip dependency ছাড়াই পড়া যায়, (৪) নতুন tool-গুলো read-tier gating মানে।
 * Offline: fetch সম্পূর্ণ mock, কোনো network নেই।
 */
import assert from "node:assert/strict";
import { deflateRawSync } from "node:zlib";
import { extractErrorSnippet } from "./src/adapters/github/log_snippet.js";
import { listZipEntries, readZipEntry, pickLogEntry } from "./src/adapters/github/zip.js";
import { getFailedLogs, listRunJobs, listArtifacts, readArtifact, getWorkflowRuns } from "./src/adapters/github/index.js";
import { registerGitHubTools } from "./src/tools/github.tools.js";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { STANDARD_CURATED_TOOLS } from "./src/policy/tool-visibility.js";

process.env.GITHUB_TOKEN = "fixture-only";

// ── 1. error-focused snippet ────────────────────────────────────────────────
const ts = (t: string) => `2027-01-01T18:03:04.7849483Z ${t}`;
const jobLog = [
  ts("Set up job"),
  ts("##[group]Run python3 x.py"),
  ...Array.from({ length: 60 }, (_, i) => ts(`data line ${i} all fine`)),
  ts("\u001b[36;1mTraceback (most recent call last):\u001b[0m"),
  ts('  File "x.py", line 450, in <module>'),
  ts("\u001b[31mRuntimeError: Colab MCP connection cut during execute_code\u001b[0m"),
  ts("##[error]Process completed with exit code 1"),
  ...Array.from({ length: 40 }, (_, i) => ts(`Post job cleanup ${i}`)),
  ts("Cleaning up orphan processes"),
].join("\n");
const focused = extractErrorSnippet(jobLog, 2000);
assert.equal(focused.fallbackToTail, false);
assert.ok(/RuntimeError: Colab MCP connection cut/.test(focused.snippet), "real error must be in the snippet");
assert.ok(/##\[error\]Process completed with exit code 1/.test(focused.snippet));
assert.ok(!/Cleaning up orphan processes/.test(focused.snippet), "cleanup boilerplate must not crowd out the error");
assert.ok(!focused.snippet.includes("\u001b"), "ANSI color codes stripped");
assert.deepEqual(focused.matched, ["traceback", "exception", "github_error"]); // প্রতি লাইনে প্রথম ধরনের label
// আগের চুক্তি অক্ষত: anchor না থাকলে tail
const plain = "start বাংলা 😃\n" + "0123456789".repeat(400) + "\nend";
const tail = extractErrorSnippet(plain, 2000);
assert.equal(tail.fallbackToTail, true);
assert.equal(tail.snippet, plain.slice(-2000), "tail fallback = আগের slice(-2000) চুক্তি");
const tiny = extractErrorSnippet(jobLog, 200);
assert.ok(tiny.snippet.length <= 220 && tiny.truncated === true);

// ── 2. zip fixture (local header + central directory, stored + deflate) ─────
function makeZip(files: Array<{ name: string; data: Buffer; deflate?: boolean }>): Buffer {
  const parts: Buffer[] = [];
  const central: Buffer[] = [];
  let offset = 0;
  for (const f of files) {
    const data = f.deflate === false ? f.data : deflateRawSync(f.data);
    const method = f.deflate === false ? 0 : 8;
    const name = Buffer.from(f.name, "utf8");
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt16LE(method, 8);
    local.writeUInt32LE(data.length, 18); local.writeUInt32LE(f.data.length, 22);
    local.writeUInt16LE(name.length, 26);
    const cen = Buffer.alloc(46);
    cen.writeUInt32LE(0x02014b50, 0); cen.writeUInt16LE(20, 4); cen.writeUInt16LE(20, 6); cen.writeUInt16LE(method, 10);
    cen.writeUInt32LE(data.length, 20); cen.writeUInt32LE(f.data.length, 24);
    cen.writeUInt16LE(name.length, 28); cen.writeUInt32LE(offset, 42);
    parts.push(local, name, data);
    central.push(cen, name);
    offset += local.length + name.length + data.length;
  }
  const cd = Buffer.concat(central);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0); eocd.writeUInt16LE(files.length, 8); eocd.writeUInt16LE(files.length, 10);
  eocd.writeUInt32LE(cd.length, 12); eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...parts, cd, eocd]);
}
const logA = jobLog;
const zip = makeZip([
  { name: "job-a/0_setup.txt", data: Buffer.from("setup only\n") },
  { name: "job-a/9_Colab job.txt", data: Buffer.from(logA) },
  { name: "job-b/1_Build.txt", data: Buffer.from("ok\n"), deflate: false },
]);
const entries = listZipEntries(zip);
assert.deepEqual(entries.map((e) => e.name), ["job-a/0_setup.txt", "job-a/9_Colab job.txt", "job-b/1_Build.txt"]);
assert.equal(readZipEntry(zip, entries[1]).toString("utf8"), logA);
assert.equal(readZipEntry(zip, entries[2]).toString("utf8"), "ok\n");
assert.equal(pickLogEntry(entries)!.name, "job-a/9_Colab job.txt", "largest text entry by default");
assert.equal(pickLogEntry(entries, "Build")!.name, "job-b/1_Build.txt");
assert.throws(() => listZipEntries(Buffer.from("not a zip")), /zip: (too short|end of central directory)/);
// production shape: artifact zip-এর ভেতরে আরেকটি zip (public run-এর log zip)
const OUTER_NAME = "core-pr-3273-run-53174035800-logs.zip";
const outerZip = makeZip([{ name: OUTER_NAME, data: zip }]);

// ── 3+4. adapters + tools with mocked fetch ─────────────────────────────────
const handlerMap = new Map<string, (args: any) => Promise<any>>();
await registerGitHubTools({ registerTool(name: string, _config: unknown, fn: any) { handlerMap.set(name, fn); } } as any);
assert.ok(STANDARD_CURATED_TOOLS.includes("github_list_artifacts"));
assert.ok(STANDARD_CURATED_TOOLS.includes("github_read_artifact"));
assert.ok(handlerMap.has("github.read_artifact"));

const PURGED = "53174035800";
const CDN = "https://productionresultssa7.blob.core.windows.net/artifacts/x?sig=secret";
const originalFetch = globalThis.fetch;
let mode: "live" | "purged" | "evil" = "live";
let cdnCalls = 0;
globalThis.fetch = async (input, init) => {
  const url = String(input);
  if (url.includes(`/actions/runs/${PURGED}/jobs`)) {
    return mode === "purged" ? Response.json({ message: "Not Found" }, { status: 404 })
      : Response.json({ total_count: 2, jobs: [
          { id: 1, name: "Mine dataset", status: "completed", conclusion: "success", steps: [{ name: "Train", conclusion: "success" }] },
          { id: 2, name: "Colab job", status: "completed", conclusion: "failure", steps: [{ name: "Run job", conclusion: "failure" }] },
        ] });
  }
  if (url.includes("/actions/runs/99999999999/jobs")) return Response.json({ message: "Not Found" }, { status: 404 });
  if (url.endsWith("/actions/jobs/2/logs")) return new Response(jobLog);
  if (url.includes("/actions/artifacts?per_page=100&page=")) {
    // #3287: pagination-aware — page 1 has the archived artifact, later pages are empty.
    const page = Number(new URL(url).searchParams.get("page"));
    return Response.json(page >= 2
      ? { total_count: 1, artifacts: [] }
      : { total_count: 1, artifacts: [
          { id: 777, name: `core-pr-3273-ci-logs-${PURGED}`, size_in_bytes: 536286, expired: false, expires_at: "2027-01-31T00:00:00Z", workflow_run: { id: 53174714125 } },
        ] });
  }
  // #3287: offload lifecycle DELETEs the run → run-scoped artifact listing 404s (any run except the live callback run)
  if (url.includes("/actions/runs/") && url.endsWith("/artifacts?per_page=50") && !url.includes("/runs/53174714125/")) {
    return Response.json({ message: "Not Found" }, { status: 404 });
  }
  if (url.endsWith("/actions/runs/53174714125/artifacts?per_page=50")) {
    return Response.json({ total_count: 1, artifacts: [{ id: 777, name: "core-pr-3273-ci-logs-x", size_in_bytes: 10, expired: false, created_at: "c", expires_at: "e", workflow_run: { id: 53174714125 } }] });
  }
  if (url.endsWith("/actions/artifacts/777/zip")) {
    assert.equal(init?.redirect, "manual");
    if (mode === "evil") return new Response(null, { status: 302, headers: { location: "https://attacker.test/steal" } });
    return new Response(null, { status: 302, headers: { location: CDN } });
  }
  if (url === CDN) { cdnCalls++; assert.equal(init?.headers, undefined, "token must never reach the CDN"); return new Response(outerZip); }
  if (url.includes("/actions/runs?per_page=3")) {
    return Response.json({ total_count: 2, workflow_runs: [
      { id: 10, name: "CI", display_title: "t", event: "push", status: "completed", conclusion: "failure", head_branch: "main", head_sha: "abcdef1234567890", created_at: "2027-01-01T00:00:00Z", run_number: 5, html_url: "u", actor: { login: "x", avatar_url: "big" } },
      { id: 11, name: "CI", display_title: "t2", event: "push", status: "queued", conclusion: null, head_branch: "dev", head_sha: "fedcba0987654321", created_at: "2027-01-01T01:00:00Z", run_number: 6, html_url: "u2" },
    ] });
  }
  throw new Error(`unexpected fetch ${url}`);
};
try {
  // live failed run → error-focused snippet + failed step
  mode = "live";
  const failed: any = await getFailedLogs("supremeai", PURGED);
  assert.equal(failed.error, undefined);
  assert.equal(failed.failedJobs[0].snippetMode, "error_anchor");
  assert.deepEqual(failed.failedJobs[0].failedSteps, ["Run job"]);
  assert.ok(/RuntimeError: Colab MCP/.test(failed.failedJobs[0].logsSnippet));
  // purged run → RUN_NOT_FOUND + archived artifact pointer (never "no failed jobs")
  mode = "purged";
  const purged: any = await getFailedLogs("Supremeai-bd/supremeai-public", PURGED);
  assert.equal(purged.error, "RUN_NOT_FOUND");
  assert.equal(purged.archived.artifactId, "777");
  assert.equal(purged.archived.name, `core-pr-3273-ci-logs-${PURGED}`);
  const purgedJobs: any = await listRunJobs("Supremeai-bd/supremeai-public", PURGED);
  assert.equal(purgedJobs.error, "RUN_NOT_FOUND");
  const unknown: any = await listRunJobs("supremeai", "99999999999");
  assert.equal(unknown.error, "RUN_NOT_FOUND");
  assert.equal(unknown.archived, null);
  // #3287: purged run-scoped listing falls back to a repo-wide name-suffix scan
  const purgedList: any = await listArtifacts("supremeai", { runId: PURGED });
  assert.equal(purgedList.error, undefined);
  assert.equal(purgedList.artifacts[0].id, "777");
  assert.equal(purgedList.artifacts[0].name, `core-pr-3273-ci-logs-${PURGED}`);
  assert.match(String(purgedList.note), /deleted/);
  const noMatch: any = await listArtifacts("supremeai", { runId: "99988877766" });
  assert.equal(noMatch.error, "ARTIFACTS_UNAVAILABLE");
  assert.match(String(noMatch.note), /no archived artifact name ends with/);
  assert.ok(String(noMatch.hint).includes("github-primary"));
  // compact workflow runs
  const runs: any = await getWorkflowRuns("supremeai", 3, undefined, true);
  assert.equal(runs.returned, 2);
  assert.equal(runs.runs[0].head_sha, "abcdef12");
  assert.equal(runs.runs[0].actor, undefined);
  // artifacts: list + read (default error snippet, grep, path)
  const list: any = await listArtifacts("supremeai", { runId: "53174714125" });
  assert.equal(list.artifacts[0].id, "777");
  // default = সব ফাইল জুড়ে error digest (##[error]-বিশিষ্ট ফাইল আগে)
  const read: any = await readArtifact("supremeai", "777");
  assert.equal(read.nestedArchive, OUTER_NAME, "nested run-log zip is opened");
  assert.equal(read.digest[0].file, "job-a/9_Colab job.txt");
  assert.ok(/Colab MCP connection cut/.test(read.digest[0].snippet));
  assert.ok(!read.digest[0].snippet.includes("\u001b"));
  assert.equal(read.fileCount, 3);
  const grepped: any = await readArtifact("supremeai", "777", { grep: "Traceback" });
  assert.equal(grepped.matches[0].file, "job-a/9_Colab job.txt");
  assert.ok(grepped.matches[0].lines.some((l: string) => /Traceback/.test(l)));
  const byPath: any = await readArtifact("supremeai", "777", { path: "Build" });
  assert.equal(byPath.file, "job-b/1_Build.txt");
  assert.equal(cdnCalls, 3);
  // untrusted redirect → refuse (no CDN call, no token leak)
  mode = "evil";
  await assert.rejects(() => readArtifact("supremeai", "777"), /Untrusted/);
  assert.equal(cdnCalls, 3);
  mode = "live";
  // role gating mirrors the other read-tier github tools
  const fn = handlerMap.get("github.read_artifact")!;
  const args = { repo: "supremeai", artifact_id: "777" };
  const denied = await RequestContextStore.run({ role: "viewer", authenticated: true, tenantBound: false }, () => fn(args));
  assert.equal(denied.isError, true);
  const ok = await RequestContextStore.run({ role: "agent", authenticated: true, tenantBound: false }, () => fn(args));
  assert.equal(ok.isError, undefined);
  assert.equal(JSON.parse(ok.content[0].text).digest[0].file, "job-a/9_Colab job.txt");
  console.log("archived log artifacts: offline tests passed");
} finally { globalThis.fetch = originalFetch; }
