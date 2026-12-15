/**
 * #2295 follow-up — workflow log/job tools + mutator guard (fetch-stubbed, no network).
 *
 * বাংলা মন্ত্যব: tier-1 workflow-log tools (list_run_jobs / get_job_log /
 * download_run_logs), tail-নিয়ন্ত্রণ (clampLogTail), workflow_runs filters,
 * আর rerun/approve/cancel-এর তৃতীয় প্রহরী assertWorkflowRunMutator —
 * সবই এখানে গেট করা হয়। ঘরের ধরণ: tsx script, hard assert, exit = verdict।
 */
import assert from "node:assert/strict";
import {
  clampLogTail,
  getWorkflowRuns,
  getFailedLogs,
  listRunJobs,
  getJobLog,
  getRunLogsDownloadUrl,
} from "./src/adapters/github/index.js";
import { assertWorkflowRunMutator } from "./src/tools/github.tools.js";
import { installFetchStub, runAs } from "./test_fetch_stub.js";

process.env.GITHUB_TOKEN = "test-token";

const { recorded, setResponder } = installFetchStub({});

async function main(): Promise<void> {
  console.log("=== Testing #2295 follow-up workflow tools ===");

  // ── ১. clampLogTail: default / min / max / জঙ্গল ─────────────────────
  console.log("\n[1] clampLogTail");
  assert.equal(clampLogTail(undefined), 2000, "undefined → default 2000");
  assert.equal(clampLogTail(50), 100, "below min → clamp to 100");
  assert.equal(clampLogTail(999999), 20000, "above max → clamp to 20000");
  assert.equal(clampLogTail(4000), 4000, "in-range passthrough");
  assert.equal(clampLogTail(Number.NaN), 2000, "NaN → default (fail-safe)");
  console.log("  ✓ clampLogTail cases");

  // ── ২. assertWorkflowRunMutator: default-deny ক্যাস-ম্যাট্রিক্স ────────
  console.log("\n[2] assertWorkflowRunMutator");
  assert.ok(
    assertWorkflowRunMutator("github.rerun_workflow", "Supremeai-bd/supremeai"),
    "no RequestContext → deny (default-deny)",
  );
  await runAs("agent", async () => {
    assert.ok(
      assertWorkflowRunMutator("github.rerun_workflow", "Supremeai-bd/supremeai"),
      "agent role → deny (needs admin rank)",
    );
  });
  await runAs("viewer", async () => {
    assert.ok(
      assertWorkflowRunMutator("github.cancel_workflow_run", "Supremeai-bd/supremeai"),
      "viewer role → deny",
    );
  });
  await runAs("admin", async () => {
    assert.equal(
      assertWorkflowRunMutator("github.cancel_workflow_run", "Supremeai-bd/supremeai"),
      null,
      "admin + Supremeai-bd owner → allow",
    );
    assert.equal(
      assertWorkflowRunMutator("github.approve_workflow_run", "supremeai-bd/supremeai"),
      null,
      "owner match is case-insensitive (GitHub usernames are)",
    );
    assert.ok(
      assertWorkflowRunMutator("github.rerun_workflow", "evil/linux"),
      "non-Supremeai-bd owner → deny even for admin",
    );
    assert.ok(
      assertWorkflowRunMutator("github.rerun_workflow", "Supremeai-bd"),
      "ownerless repo string → deny",
    );
  });
  console.log("  ✓ mutator guard matrix");

  // ── ৩. getWorkflowRuns: branch/status/event filters + per_page ────────
  console.log("\n[3] getWorkflowRuns filters");
  recorded.length = 0;
  setResponder(() => ({ status: 200, body: { total_count: 1, workflow_runs: [{ id: 5 }] } }));
  await getWorkflowRuns("github-primary", 7, { branch: "main", status: "completed", event: "push" });
  const runsReq = recorded[recorded.length - 1];
  assert.ok(runsReq.url.includes("/actions/runs?"), `hits runs endpoint: ${runsReq.url}`);
  assert.ok(runsReq.url.includes("per_page=7"), `per_page honored: ${runsReq.url}`);
  assert.ok(runsReq.url.includes("branch=main"), `branch filter: ${runsReq.url}`);
  assert.ok(runsReq.url.includes("status=completed"), `status filter: ${runsReq.url}`);
  assert.ok(runsReq.url.includes("event=push"), `event filter: ${runsReq.url}`);
  // filter ছাড়া call — query শুধু per_page
  recorded.length = 0;
  await getWorkflowRuns("github-primary", 5);
  const plainReq = recorded[recorded.length - 1];
  assert.ok(plainReq.url.includes("per_page=5"), `plain call per_page: ${plainReq.url}`);
  assert.ok(!plainReq.url.includes("branch="), `no stray branch param: ${plainReq.url}`);
  console.log("  ✓ URL filters (URLSearchParams-encoded)");

  // ── ৪. getFailedLogs: always-jobs summary + tail_chars ────────────────
  console.log("\n[4] getFailedLogs tail + jobs summary");
  recorded.length = 0;
  const bigLog = "x".repeat(5000) + "TAILMARKER";
  setResponder((req) => {
    if (req.url.includes("/jobs/1/logs")) return { status: 200, body: bigLog };
    if (req.url.includes("/actions/runs/")) {
      return {
        status: 200,
        body: {
          jobs: [
            { id: 1, name: "build", status: "completed", conclusion: "failure" },
            { id: 2, name: "test", status: "completed", conclusion: "success" },
          ],
        },
      };
    }
    return { status: 200, body: {} };
  });
  const failed = (await getFailedLogs("github-primary", "99", 100)) as {
    runId: string;
    jobs: Array<{ id: number; conclusion: string }>;
    failedJobs: Array<{ jobName: string; logsSnippet?: string }>;
  };
  assert.equal(failed.runId, "99", "runId echoed");
  assert.equal(failed.jobs.length, 2, "jobs summary ALWAYS present (both outcomes)");
  assert.equal(failed.failedJobs.length, 1, "only failures in failedJobs");
  const snippet = failed.failedJobs[0].logsSnippet ?? "";
  assert.equal(snippet.length, 100, `tail_chars=100 honored (got ${snippet.length})`);
  assert.ok(snippet.endsWith("TAILMARKER"), "tail window keeps the log END");
  // failure-শূন্য ক্ষেত্রেও jobs summary থাকে
  setResponder(() => ({ status: 200, body: { jobs: [{ id: 9, name: "ok", status: "completed", conclusion: "success" }] } }));
  const clean = (await getFailedLogs("github-primary", "100")) as {
    message?: string;
    jobs: unknown[];
  };
  assert.ok(clean.message, "no-failure message kept");
  assert.equal(clean.jobs.length, 1, "no-failure path still carries jobs summary");
  console.log("  ✓ tail_chars + always-jobs");

  // ── ৫. listRunJobs: URL + job/step mapping ───────────────────────────
  console.log("\n[5] listRunJobs");
  recorded.length = 0;
  setResponder(() => ({
    status: 200,
    body: {
      total_count: 1,
      jobs: [{
        id: 9, name: "job-a", status: "completed", conclusion: "failure",
        started_at: "t1", completed_at: "t2", html_url: "u",
        steps: [{ name: "step-1", number: 1, status: "completed", conclusion: "failure", started_at: "a", completed_at: "b" }],
      }],
    },
  }));
  const lj = (await listRunJobs("github-primary", "77")) as {
    runId: string;
    totalCount: number;
    jobs: Array<{ id: number; steps: Array<{ conclusion: string }> }>;
  };
  const jobsReq = recorded[recorded.length - 1];
  assert.ok(jobsReq.url.includes("/actions/runs/77/jobs"), `jobs endpoint: ${jobsReq.url}`);
  assert.ok(jobsReq.url.includes("per_page=100"), `default page: ${jobsReq.url}`);
  assert.equal(lj.runId, "77");
  assert.equal(lj.totalCount, 1);
  assert.equal(lj.jobs[0].steps[0].conclusion, "failure", "step-level conclusion mapped");
  console.log("  ✓ inventory mapping");

  // ── ৬. getJobLog: tail window + offset paging ─────────────────────────
  console.log("\n[6] getJobLog");
  recorded.length = 0;
  setResponder(() => ({ status: 200, body: "ABCDEFGHIJ" }));
  const tailLog = (await getJobLog("github-primary", "42", { tailChars: 100 })) as {
    totalChars: number; offset: number; log: string;
  };
  assert.equal(tailLog.totalChars, 10, "full length reported");
  assert.equal(tailLog.log, "ABCDEFGHIJ", "short log fully inside the tail window");
  const offsetLog = (await getJobLog("github-primary", "42", { tailChars: 100, offset: 4 })) as {
    offset: number; log: string;
  };
  assert.equal(offsetLog.offset, 4, "explicit offset honored");
  assert.equal(offsetLog.log, "EFGHIJ", "window = [offset, offset+tail)");
  console.log("  ✓ tail + offset windows");

  // ── ৭. getRunLogsDownloadUrl: 302 manual redirect + 404 ──────────────
  console.log("\n[7] getRunLogsDownloadUrl");
  recorded.length = 0;
  setResponder(() => ({
    status: 302,
    body: "",
    headers: { location: "https://pipelines.actions.githubusercontent.com/signed-zip" },
  }));
  const dl = await getRunLogsDownloadUrl("github-primary", "55");
  assert.equal(dl.downloadUrl, "https://pipelines.actions.githubusercontent.com/signed-zip", "302 location captured");
  assert.equal(dl.error, undefined, "no error on success");
  const dlReq = recorded[recorded.length - 1];
  assert.ok(dlReq.url.includes("/actions/runs/55/logs"), `logs endpoint: ${dlReq.url}`);
  setResponder(() => ({ status: 404, body: { message: "Not Found" } }));
  const dl404 = await getRunLogsDownloadUrl("github-primary", "56");
  assert.ok(!dl404.downloadUrl, "404 → no URL");
  assert.ok(dl404.error?.includes("No logs found"), `404 error surfaced: ${dl404.error}`);
  console.log("  ✓ signed-URL capture + 404 path");

  console.log("\n=============================================");
  console.log("ALL GITHUB WORKFLOW TOOL TESTS PASSED (#2295 follow-up)");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
