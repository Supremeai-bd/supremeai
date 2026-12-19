/**
 * R66 target-echo contract tests (#2447 option A): every github_* tool
 * advertises outputSchema {targetRepo, targetUrl} and emits the resolved
 * target in structuredContent, while the TextContent block stays byte-
 * identical (R65 dual-emission discipline). Network-free battery:
 *   1. describeTarget unit (parse /repos/<owner>/<repo>/, strip .git, fallback)
 *   2. tools/list outputSchema advertisement (every github tool; nullable pair
 *      on the org-wide search surface)
 *   3. error-path receipt: a context-less call stays isError text-only and
 *      exempt from output validation
 * Success-path structuredContent rides the same one-line helper the adapters
 * already feed (describeTarget of the repoUrlFor value), so the unit test in
 * (1) plus the deployed-tower observation close that half honestly.
 */
import assert from "node:assert/strict";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { describeTarget, registerGitHubTools, repoDefaultNote, repoUrlFor } from "./src/tools/github.tools.js";
import { RequestContextStore } from "./src/policy/auth.context.js";

// ─── 1. describeTarget unit ───────────────────────────────────────────────
const parsed = describeTarget("https://api.github.com/repos/Supremeai-bd/supremeai");
assert.equal(parsed.targetRepo, "Supremeai-bd/supremeai");
assert.equal(parsed.targetUrl, "https://api.github.com/repos/Supremeai-bd/supremeai");
const gitSuffix = describeTarget("https://api.github.com/repos/Supremeai-bd/supremeai.git");
assert.equal(gitSuffix.targetRepo, "Supremeai-bd/supremeai");
const query = describeTarget("https://api.github.com/repos/Supremeai-bd/x/issues?page=2");
assert.equal(query.targetRepo, "Supremeai-bd/x");
const fallback = describeTarget("https://api.github.com/orgs/Supremeai-bd");
assert.equal(fallback.targetRepo, "https://api.github.com/orgs/Supremeai-bd");
console.log("[1] describeTarget unit OK (parse, .git strip, query strip, fallback)");

// ─── harness: bare McpServer + production-shape registerTool shim ─────────
const server = new McpServer({ name: "r66-echo-test", version: "0.0.1" });
const originalRegisterTool = (server as unknown as { registerTool: (n: string, c: unknown, cb: unknown) => unknown }).registerTool.bind(server);
(server as unknown as { registerTool: unknown }).registerTool = (name: string, config: unknown, cb: unknown) => {
  const sanitizedName = name.replace(/\./g, "_");
  return originalRegisterTool(sanitizedName, config, cb);
};
await registerGitHubTools(server);

const client = new Client({ name: "r66-echo-client", version: "0.0.1" });
const [cT, sT] = InMemoryTransport.createLinkedPair();
await server.connect(sT);
await client.connect(cT);

const anon = { authenticated: false } as never;
await RequestContextStore.run(anon, async () => {
  // ─── 2. tools/list outputSchema advertisement ───────────────────────────
  const list = await client.listTools();
  const tools = list.tools ?? [];
  const github = tools.filter((t) => t.name.startsWith("github_"));
  // বাংলা মন্তব্য (#1596): hard-coded সংখ্যা (9) নতুন github tool যোগ হতেই পচে গিয়েছিল
  // (এখন 14)। আসল R66 চুক্তি — প্রতিটা github_* tool targetRepo/targetUrl echo করবে।
  assert.ok(github.length >= 9, `expected at least the 9 original github tools, got ${github.length}`);
  for (const t of github) {
    const os = (t as { outputSchema?: { properties?: Record<string, unknown> } }).outputSchema;
    assert.ok(os?.properties?.targetRepo && os?.properties?.targetUrl,
      `${t.name} must advertise outputSchema {targetRepo, targetUrl} (R66 option A)`);
  }

  type OS = { required?: string[]; properties?: Record<string, { type?: unknown }> };
  const schemaOf = (wire: string): OS => {
    const t = github.find((x) => x.name === wire);
    assert.ok(t, `${wire} missing from tools/list`);
    const os = (t as { outputSchema?: OS }).outputSchema;
    assert.ok(os, `${wire} must advertise outputSchema (R66 option A)`);
    return os as OS;
  };

  // Repo-targeted pair sample: required keys lock the echo from birth.
  for (const wire of ["github_read_file", "github_list_prs", "github_workflow_runs", "github_create_issue"]) {
    const os = schemaOf(wire);
    for (const key of ["targetRepo", "targetUrl"]) {
      assert.ok(os.required?.includes(key), `${wire}.outputSchema.required must include ${key}`);
      assert.ok(os.properties?.[key], `${wire}.outputSchema.properties must include ${key}`);
    }
  }
  // Org-wide search pair: keys present, nullable (null = org-wide, honest).
  for (const wire of ["github_code_search", "github_search_code"]) {
    const os = schemaOf(wire);
    assert.ok(os.properties?.targetRepo, `${wire} must declare targetRepo`);
    const t = os.properties?.targetRepo?.type;
    const nullable = Array.isArray(t) ? t.includes("null") : t === ["string", "null"];
    assert.ok(nullable, `${wire}.targetRepo must be nullable (org-wide sentinel), got ${JSON.stringify(t)}`);
  }
  console.log(`[2] outputSchema advertisement OK (${github.length} tools; required echoes + nullable search pair)`);

  // ─── 3. error-path receipt: text-only, validation-exempt ────────────────
  const r = (await client.callTool({ name: "github_read_file", arguments: { path: "package.json" } })) as {
    isError?: boolean;
    structuredContent?: unknown;
    content?: Array<{ type: string; text?: string }>;
  };
  assert.equal(r.isError, true, "context-less github_read_file must deny");
  assert.equal(r.structuredContent, undefined, "isError results must stay exempt from output validation (R65 class)");
  assert.match(r.content?.[0]?.text ?? "", /Forbidden/i, "deny shape preserved");
  console.log("[3] error-path OK (isError text-only, structuredContent absent)");

  // ─── 4. default-repo disclosure (#2452/#2469): no silent fallback ───────
  // The no-repo call MUST be documented in tools/list itself, derived from
  // the same repoUrlFor producer the runtime uses — the description and the
  // actual request target can never disagree (drift can never re-hide).
  const expectedDefault = describeTarget(repoUrlFor("github-primary")).targetRepo;
  const repoTargeted = [
    "github_actions_op", "github_workflow_runs", "github_get_failed_logs",
    "github_list_secrets", "github_read_file", "github_list_prs",
    // #2295 follow-up: workflow-log tools + mutators (repoDefaultNote disclosure)
    "github_list_run_jobs", "github_get_job_log", "github_download_run_logs",
    "github_cancel_workflow_run", "github_approve_workflow_run", "github_rerun_workflow",
  ];
  for (const wire of repoTargeted) {
    const t = github.find((x) => x.name === wire);
    assert.ok(t, `${wire} missing from tools/list`);
    type IS = { inputSchema?: { properties?: { repo?: { description?: string } } } };
    const desc = (t as IS).inputSchema?.properties?.repo?.description ?? "";
    assert.match(desc, /When 'repo' is omitted/, `${wire}.repo must disclose the no-repo default (R66 #2452/#2469)`);
    assert.ok(desc.includes(expectedDefault), `${wire}.repo disclosure must name the resolved account default (${expectedDefault}) — got: ${desc}`);
    assert.match(desc, /R66/, `${wire}.repo disclosure must carry the R66 marker`);
  }
  // helper itself stays on the single producer (self-consistency)
  assert.ok(repoDefaultNote().includes(expectedDefault), "repoDefaultNote must derive from repoUrlFor");
  console.log(`[4] default-repo disclosure OK (6 tools disclose '${expectedDefault}' from the single registry producer)`);
});

console.log("ALL R66 TARGET-ECHO CONTRACT TESTS PASSED (#2447 option A + #2452/#2469 default disclosure)");
