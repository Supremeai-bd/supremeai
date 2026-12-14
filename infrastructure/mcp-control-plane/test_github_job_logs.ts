import assert from "node:assert/strict";
import { getJobLogPage, allowedLogDownloadUrl, MAX_LOG_SCAN_BYTES } from "./src/adapters/github/job_logs.js";
import { getFailedLogs } from "./src/adapters/github/index.js";
import { registerGitHubTools } from "./src/tools/github.tools.js";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { STANDARD_CURATED_TOOLS } from "./src/policy/tool-visibility.js";
import { truncateToolResult } from "./src/lib/mcp_rate_limit.js";

process.env.GITHUB_TOKEN = "fixture-only";
const source = "start বাংলা 😃\n" + "0123456789".repeat(400) + "\nend";
const handlerMap = new Map<string, (args: any) => Promise<any>>();
await registerGitHubTools({ registerTool(name: string, _config: unknown, fn: any) { handlerMap.set(name, fn); } } as any);
assert.ok(STANDARD_CURATED_TOOLS.includes("github_get_job_log_page"));
assert.ok(handlerMap.has("github.get_job_log_page"));
const originalFetch = globalThis.fetch;
let downloadStatus = 200;
let redirect = "https://pipelines.actions.githubusercontent.com/download?sig=secret";
let calls = 0;
globalThis.fetch = async (input, init) => {
  calls++;
  const url = String(input);
  if (url.includes("/actions/runs/123/jobs")) return Response.json({ jobs: [{ id: 456, name: "test", conclusion: "failure" }] });
  if (url.endsWith("/actions/jobs/456")) return Response.json({ run_id: 123, status: "completed" });
  if (url.endsWith("/actions/jobs/456/logs")) {
    if (init?.redirect === "follow") return new Response(source);
    return new Response(null, { status: 302, headers: { location: redirect } });
  }
  assert.equal(url, redirect);
  assert.equal(init?.redirect, "manual");
  assert.equal(init?.headers, undefined, "token must not reach CDN");
  return new Response(source, { status: downloadStatus });
};
try {
  assert.ok(allowedLogDownloadUrl(redirect));
  assert.ok(!allowedLogDownloadUrl("https://pipelines.actions.githubusercontent.com.attacker.test/x"));
  assert.ok(!allowedLogDownloadUrl("http://pipelines.actions.githubusercontent.com/x"));
  const failed: any = await getFailedLogs("supremeai", "123");
  assert.equal(failed.failedJobs[0].jobId, "456");
  assert.equal(failed.failedJobs[0].logsSnippet, source.slice(-2000));
  let offset = 0, reconstructed = "";
  for (;;) {
    const page = await getJobLogPage("supremeai", "123", "456", offset, 19);
    reconstructed += page.text;
    if (!page.hasMore) { assert.equal(page.nextOffset, null); break; }
    assert.ok(page.nextOffset !== null && page.nextOffset > offset);
    offset = page.nextOffset;
  }
  assert.equal(reconstructed, source);
  for (const args of [["../x", "456", 0, 4], ["123", "0", 0, 4], ["123", "456", -1, 4], ["123", "456", MAX_LOG_SCAN_BYTES, 4], ["123", "456", 0, 3]] as const) {
    await assert.rejects(() => getJobLogPage("supremeai", ...args));
  }
  await assert.rejects(() => getJobLogPage("supremeai", "124", "456", 0, 4), /does not belong/);
  await assert.rejects(() => getJobLogPage("supremeai", "123", "456", 999999, 4), /beyond end/);
  redirect = "https://attacker.test/steal";
  await assert.rejects(() => getJobLogPage("supremeai", "123", "456", 0, 4), /untrusted/);
  redirect = "https://pipelines.actions.githubusercontent.com/download?sig=secret";
  downloadStatus = 403;
  await assert.rejects(() => getJobLogPage("supremeai", "123", "456", 0, 4), /HTTP 403/);
  downloadStatus = 200;
  const fn = handlerMap.get("github.get_job_log_page")!;
  const args = { repo: "supremeai", runId: "123", jobId: "456" };
  const before = calls;
  const denied = await RequestContextStore.run({ role: "viewer", authenticated: true, tenantBound: false }, () => fn(args));
  assert.equal(denied.isError, true);
  assert.equal(calls, before);
  const restricted = await RequestContextStore.run({ role: "restricted_viewer", authenticated: true, tenantBound: false }, () => fn(args));
  assert.equal(restricted.isError, true);
  assert.equal(calls, before);
  const ok = await RequestContextStore.run({ role: "agent", authenticated: true, tenantBound: false }, () => fn(args));
  assert.equal(ok.isError, undefined);
  assert.equal(ok.structuredContent.targetRepo, "Supremeai-bd/supremeai");
  assert.deepEqual(truncateToolResult("github_get_job_log_page", ok), ok);
  console.log("job log pages: offline tests passed");
} finally { globalThis.fetch = originalFetch; }
