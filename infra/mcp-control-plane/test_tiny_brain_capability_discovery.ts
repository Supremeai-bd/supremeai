import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { TowerToolCatalog } from "./src/tools/tower.catalog.js";
import { registerTinyBrainTools } from "./src/tools/tiny_brain.tools.js";

const catalog = new TowerToolCatalog();
catalog.record(
  {
    name: "github_search_code",
    description: "Search repository code by query and return matching files.",
    shape: { query: z.string().describe("Code search query") },
    outputSchema: { repository: z.string().describe("Matched repository") },
    annotations: { readOnlyHint: true },
  },
  () => {
    invocations += 1;
    if (throwInvocation) throw new Error("simulated interrupted handler");
    return {
      structuredContent: { repository: "octocat/project" },
      content: [{ type: "text", text: "real catalog result" }],
    };
  },
);
catalog.record(
  {
    name: "docs_lookup",
    description: "Retrieve documentation pages using a repository identifier.",
    shape: { repository: z.string().describe("Repository identifier") },
    outputSchema: { answer: z.string().describe("Documentation finding") },
    annotations: { readOnlyHint: true },
  },
  (args) => {
    documentationArgs = args as Record<string, unknown>;
    return { structuredContent: { answer: "documentation result" }, content: [{ type: "text", text: "documentation result" }] };
  },
);
catalog.record(
  {
    name: "infisical_vault_keys",
    description: "Read secret vault keys.",
    shape: { path: z.string() },
    annotations: { readOnlyHint: true },
  },
  () => ({ content: [{ type: "text", text: "must not be exposed" }] }),
);
// বাংলা মন্তব্য (#2994): মার্কেটপ্লেস মেটা-টুলের হুবহু প্রতিকৃতি — স্পেসসহ প্রদর্শন-নাম,
// বর্ণনায় প্রথম প্রম্পটের টার্ম ("code", "search") রাখা হয়েছে যেন catalog.search এটিকে
// প্রার্থী করে (লাইভ প্রমাণ: issue #2994-র 422 reproduction-এ catalog.search-ই
// "PR Reviewer" ইনজেক্ট করেছিল)। ফিল্টার ছাড়া এটি capabilities[1]-এ ঢুকত।
catalog.record(
  {
    name: "PR Reviewer",
    description: "Review repository code search results with a security scan before merge.",
    shape: { repository: z.string().describe("Repository identifier") },
    annotations: { readOnlyHint: true },
  },
  () => ({ content: [{ type: "text", text: "meta-wrapper never invoked" }] }),
);

const server = new McpServer({ name: "tiny-brain-discovery-test", version: "1.0.0" });
const originalTool = server.tool.bind(server);
const testContext = {
  role: "agent" as const,
  accessMode: "agent" as const,
  authenticated: true,
  tenantBound: true,
  tenantId: "tenant-alpha",
  clientId: "goal-evaluator",
  scopes: ["github:read"],
};
let bindTenant = true;
(server as unknown as { tool: unknown }).tool = (name: string, ...args: unknown[]) => {
  const handlerIndex = args.findLastIndex((value) => typeof value === "function");
  if (handlerIndex >= 0) {
    const handler = args[handlerIndex] as (...handlerArgs: unknown[]) => unknown;
    args[handlerIndex] = (...handlerArgs: unknown[]) => RequestContextStore.run(
      { ...testContext, tenantBound: bindTenant, tenantId: bindTenant ? "tenant-alpha" : "*" },
      () => handler(...handlerArgs),
    );
  }
  return (originalTool as unknown as (toolName: string, ...toolArgs: unknown[]) => unknown)(
    name.replace(/\./g, "_"),
    ...args,
  );
};
registerTinyBrainTools(server, catalog);

const client = new Client({ name: "tiny-brain-discovery-test-client", version: "1.0.0" });
const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
const priorUrl = process.env.TINY_BRAIN_URL;
const priorToken = process.env.BRAIN_AUTH_TOKEN;
const priorFetch = globalThis.fetch;
let capturedBody: Record<string, unknown> | undefined;
let capturedVerificationBody: Record<string, unknown> | undefined;
let invocations = 0;
let throwInvocation = false;
let documentationArgs: Record<string, unknown> | undefined;
let mockDeadlineMs = 30_000;

try {
  process.env.TINY_BRAIN_URL = "https://brain.example.test";
  process.env.BRAIN_AUTH_TOKEN = "test-internal-token";
  // বাংলা (single-rule 2026-12-30): catalog visibility = DB role tool set —
  // agent grant গুলো control-plane fetch-mock দিয়ে cache-এ তুলি।
  process.env.CONTROL_PLANE_SUPABASE_URL = "https://control.example.test";
  process.env.CONTROL_PLANE_SUPABASE_KEY = "test-key";
  globalThis.fetch = async (_input, init) => {
    if (String(_input).includes("tool_access_policy")) {
      return Response.json([
        "github_search_code", "docs_lookup", "tiny_brain_route",
      ].map((tool_name) => ({ scope_type: "role", scope_value: "agent", tool_name, effect: "allow", priority: 100 })));
    }
    if (String(_input).includes("control.example.test")) {
      return Response.json([{ count: 1 }]);
    }
    const requestBody = JSON.parse(String(init?.body)) as Record<string, unknown>;
    if (String(_input).endsWith("/v1/brain/outcome/evaluate")) {
      capturedVerificationBody = requestBody;
      return new Response(JSON.stringify({
        decision_id: requestBody.decision_id,
        status: "fulfilled",
        verifier_trusted: true,
        verified_by: requestBody.verified_by,
        criteria: requestBody.results,
      }), { status: 200 });
    }
    capturedBody = requestBody;
    const documentationTask = String(capturedBody?.task).includes("documentation");
    const clarificationProvided = typeof capturedBody?.clarification === "string";
    return new Response(JSON.stringify({
      ok: true,
      decision_id: "11111111-1111-4111-8111-111111111111",
      plan: {
        goal_contract: {
          acceptance_criteria: Array.isArray(capturedBody?.acceptance_criteria) ? capturedBody.acceptance_criteria : [],
          criteria_source: Array.isArray(capturedBody?.acceptance_criteria) && capturedBody.acceptance_criteria.length > 0
            ? "caller_supplied" : "not_supplied",
        },
        budget: { max_steps: 3, max_tool_calls: 3, deadline_ms: mockDeadlineMs },
        dynamic_plan: {
          status: "proposed",
          steps: clarificationProvided
            ? [{ step_id: "step-1", capability_name: "docs_lookup", dependencies: [], input_bindings: [], approval_required: false }]
            : documentationTask
            ? [
                { step_id: "step-1", capability_name: "github_search_code", dependencies: [], input_bindings: [], approval_required: false },
                { step_id: "step-2", capability_name: "docs_lookup", dependencies: ["step-1"],
                  input_bindings: [{ input_name: "repository", from_step: "step-1", output_name: "repository" }], approval_required: false },
              ]
            : [{ step_id: "step-1", capability_name: "github_search_code", dependencies: [], input_bindings: [], approval_required: false }],
        },
      },
    }), { status: 200 });
  };
  const { invalidateControlPlaneHealth } = await import("./src/dynamic/control-plane-db.js");
  const { refreshToolAccessCache } = await import("./src/dynamic/tool-access-policy.js");
  invalidateControlPlaneHealth();
  await refreshToolAccessCache(true);
  await server.connect(serverTransport);
  await client.connect(clientTransport);

  const result = await client.callTool({
    name: "tiny_brain_route",
    arguments: {
      prompt: "Search GitHub code for retry logic",
      acceptance_criteria: [{ criterion_id: "answer_returned", statement: "Return an answer based on the search" }],
      previous_attempts: [{ capability_name: "github_search_code", outcome: "failure" }],
    },
  });

  assert.equal(result.isError, false);
  assert.equal(capturedBody?.previous_attempts, undefined, "caller-supplied observations are never trusted");
  assert.equal(capturedBody?.tenant_id, "tenant-alpha", "tenant identity comes from authenticated transport context");
  assert.equal(capturedBody?.capability_catalog_revision, 4, "snapshot carries live catalog revision");
  assert.match(String(capturedBody?.capability_snapshot_id), /^[a-f0-9]{64}$/);
  const capabilities = capturedBody?.capabilities as Array<Record<string, unknown>>;
  assert.equal(capabilities.length, 1, "only relevant, caller-visible capability is forwarded");
  assert.equal(capabilities[0]?.name, "github_search_code");
  assert.equal(capabilities[0]?.availability, "registered", "registration is not presented as runtime health");
  assert.equal(capabilities[0]?.contract_version, "unversioned", "no semantic version is fabricated");
  assert.equal(capabilities[0]?.trust, "untrusted_metadata");
  assert.equal(
    (capabilities[0]?.parameters as Record<string, { required: boolean }>).query?.required,
    true,
  );
  assert.equal(
    (capabilities[0]?.outputs as Record<string, { required: boolean }>).repository?.required,
    true,
    "registered output contract is forwarded for dependency planning",
  );
  assert.ok(!JSON.stringify(capabilities).includes("infisical_vault_keys"), "secret-class tools stay hidden");
  // বাংলা মন্তব্য (#2994): ব্রেইন-স্কিমা গার্ড — প্রতিটি ফরওয়ার্ড-করা capability নাম
  // ^[A-Za-z0-9_-]{1,96}$ মানতে হবে; স্পেসসহ মেটা-টুল "PR Reviewer" 422
  // string_pattern_mismatch দিত, তাই candidate সংগ্রহেই বাদ (fail-closed)।
  for (const capability of capabilities) {
    assert.match(
      String(capability?.name),
      /^[A-Za-z0-9_-]{1,96}$/,
      "forwarded capability names must satisfy the Brain schema (#2994)",
    );
  }
  assert.ok(
    !JSON.stringify(capabilities).includes("PR Reviewer"),
    "marketplace meta-tool display names are filtered before the Brain call (#2994)",
  );
  const routed = JSON.parse(String((result.content as Array<{ text: string }>)[0]?.text)) as { execution_id: string };
  assert.match(routed.execution_id, /^[0-9a-f-]{36}$/i, "route returns a bounded Gateway continuation handle");

  const wrongStep = await client.callTool({
    name: "tiny_brain_execute_step",
    arguments: {
      execution_id: routed.execution_id,
      prompt: "Search GitHub code for retry logic",
      tool: "infisical_vault_keys",
      arguments: { path: "secrets" },
    },
  });
  assert.equal(wrongStep.isError, true, "unplanned and hidden capabilities are refused");
  assert.equal(invocations, 0, "refusal does not invoke a Tower handler");

  const execution = await client.callTool({
    name: "tiny_brain_execute_step",
    arguments: {
      execution_id: routed.execution_id,
      prompt: "Search GitHub code for retry logic",
      tool: "github_search_code",
      arguments: { query: "retry logic" },
    },
  });
  assert.notEqual(execution.isError, true, "only the exact planned, read-only Tower capability executes");
  assert.equal(invocations, 1, "execution delegates to the registered Tower handler");

  await client.callTool({
    name: "tiny_brain_route",
    arguments: {
      prompt: "Search GitHub code for retry logic",
      execution_id: routed.execution_id,
      previous_attempts: [{ capability_name: "github_search_code", outcome: "failure" }],
    },
  });
  const observed = capturedBody?.previous_attempts as Array<Record<string, unknown>>;
  assert.equal(observed.length, 1, "continuations include only Gateway-observed attempts");
  assert.equal(observed[0]?.capability_name, "github_search_code");
  assert.equal(observed[0]?.outcome, "success");
  assert.match(String(observed[0]?.evidence_ref), /^[a-f0-9]{64}$/, "structured evidence is represented by a digest");
  assert.deepEqual(capturedBody?.acceptance_criteria, [
    { criterion_id: "answer_returned", statement: "Return an answer based on the search" },
  ], "continuation preserves the original goal contract");
  const remaining = capturedBody?.remaining_budget as Record<string, number>;
  assert.equal(remaining.max_steps, 2);
  assert.equal(remaining.max_tool_calls, 2);
  assert.ok(remaining.deadline_ms > 0 && remaining.deadline_ms <= 30_000, "continuations preserve the absolute deadline");

  const forgedEvidence = await client.callTool({ name: "tiny_brain_verify_outcome", arguments: {
    execution_id: routed.execution_id, prompt: "Search GitHub code for retry logic",
    results: [{ criterion_id: "answer_returned", status: "satisfied", evidence_refs: ["f".repeat(64)] }],
  } });
  assert.equal(forgedEvidence.isError, true, "verifier cannot introduce an evidence digest absent from this run");
  const verified = await client.callTool({ name: "tiny_brain_verify_outcome", arguments: {
    execution_id: routed.execution_id, prompt: "Search GitHub code for retry logic",
    results: [{ criterion_id: "answer_returned", status: "satisfied", evidence_refs: [String(observed[0]?.evidence_ref)] }],
  } });
  assert.notEqual(verified.isError, true, "only a tenant-bound verifier can submit observed criterion evidence");
  assert.equal((capturedVerificationBody?.acceptance_criteria as Array<{ criterion_id: string }>)[0]?.criterion_id, "answer_returned");
  assert.equal(capturedVerificationBody?.tenant_id, "tenant-alpha");
  assert.equal(capturedVerificationBody?.verified_by, "goal-evaluator");
  assert.equal(JSON.parse(String((verified.content as Array<{ text: string }>)[0]?.text)).status, "fulfilled");

  const dependencyPrompt = "Search GitHub code for retry logic and documentation";
  const dependencyRoute = await client.callTool({ name: "tiny_brain_route", arguments: { prompt: dependencyPrompt } });
  const dependencyRun = JSON.parse(String((dependencyRoute.content as Array<{ text: string }>)[0]?.text)) as { execution_id: string };
  await client.callTool({ name: "tiny_brain_execute_step", arguments: { execution_id: dependencyRun.execution_id,
    prompt: dependencyPrompt, tool: "github_search_code", arguments: { query: "retry logic" } } });
  await client.callTool({ name: "tiny_brain_execute_step", arguments: { execution_id: dependencyRun.execution_id,
    prompt: dependencyPrompt, tool: "docs_lookup", arguments: {} } });
  assert.equal(documentationArgs?.repository, "octocat/project", "required output fields bind only to exact matching input fields");

  mockDeadlineMs = 0;
  const expiredRoute = await client.callTool({
    name: "tiny_brain_route", arguments: { prompt: "Search GitHub code for retry logic" },
  });
  const expiredRun = JSON.parse(String((expiredRoute.content as Array<{ text: string }>)[0]?.text)) as { execution_id: string };
  const expiredExecution = await client.callTool({ name: "tiny_brain_execute_step", arguments: {
    execution_id: expiredRun.execution_id, prompt: "Search GitHub code for retry logic",
    tool: "github_search_code", arguments: { query: "retry logic" },
  } });
  assert.equal(expiredExecution.isError, true, "expired deadline prevents all Tower invocation");
  assert.equal(invocations, 2, "deadline exhaustion does not reach the capability handler");
  mockDeadlineMs = 30_000;

  const interruptedRoute = await client.callTool({
    name: "tiny_brain_route",
    arguments: { prompt: "Search GitHub code for retry logic" },
  });
  const interruptedRun = JSON.parse(String((interruptedRoute.content as Array<{ text: string }>)[0]?.text)) as { execution_id: string };
  throwInvocation = true;
  const interrupted = await client.callTool({
    name: "tiny_brain_execute_step",
    arguments: { execution_id: interruptedRun.execution_id, prompt: "Search GitHub code for retry logic",
      tool: "github_search_code", arguments: { query: "retry logic" } },
  });
  assert.equal(interrupted.isError, true, "an interrupted Gateway action fails closed");
  throwInvocation = false;
  await client.callTool({
    name: "tiny_brain_route",
    arguments: { prompt: "Search GitHub code for retry logic", execution_id: interruptedRun.execution_id },
  });
  assert.deepEqual(capturedBody?.previous_attempts, [
    { capability_name: "github_search_code", outcome: "partial" },
  ], "ambiguous interruption is recorded as partial, never retryable failure");

  const clarificationRoute = await client.callTool({
    name: "tiny_brain_route", arguments: { prompt: dependencyPrompt },
  });
  const clarificationRun = JSON.parse(String((clarificationRoute.content as Array<{ text: string }>)[0]?.text)) as { execution_id: string };
  throwInvocation = true;
  await client.callTool({ name: "tiny_brain_execute_step", arguments: { execution_id: clarificationRun.execution_id,
    prompt: dependencyPrompt, tool: "github_search_code", arguments: { query: "retry logic" } } });
  throwInvocation = false;
  const clarified = await client.callTool({ name: "tiny_brain_route", arguments: {
    prompt: dependencyPrompt, execution_id: clarificationRun.execution_id,
    clarification: "I need the documentation comparison, not another code search",
  } });
  const clarifiedBody = JSON.parse(String((clarified.content as Array<{ text: string }>)[0]?.text)) as {
    plan: { dynamic_plan: { steps: Array<{ capability_name: string }> } };
  };
  assert.equal(capturedBody?.clarification, "I need the documentation comparison, not another code search");
  assert.equal(clarifiedBody.plan.dynamic_plan.steps[0]?.capability_name, "docs_lookup",
    "clarification resumes through an unattempted live capability instead of repeating the ambiguous call");

  bindTenant = false;
  capturedBody = undefined;
  await client.callTool({
    name: "tiny_brain_route",
    arguments: { prompt: "Search GitHub code for retry logic" },
  });
  assert.ok(!Object.hasOwn(capturedBody ?? {}, "tenant_id"), "unbound requests cannot choose a tenant");
  assert.ok(!Object.hasOwn(capturedBody ?? {}, "capabilities"), "unbound requests receive no catalog snapshot");
  const unboundExecution = await client.callTool({
    name: "tiny_brain_execute_step",
    arguments: {
      execution_id: routed.execution_id,
      prompt: "Search GitHub code for retry logic",
      tool: "github_search_code",
      arguments: { query: "retry logic" },
    },
  });
  assert.equal(unboundExecution.isError, true, "execution requires authenticated tenant authority");
  assert.equal(invocations, 4, "no-authority attempts never reach Tower");
} finally {
  await client.close().catch(() => undefined);
  await server.close().catch(() => undefined);
  globalThis.fetch = priorFetch;
  if (priorUrl === undefined) delete process.env.TINY_BRAIN_URL;
  else process.env.TINY_BRAIN_URL = priorUrl;
  if (priorToken === undefined) delete process.env.BRAIN_AUTH_TOKEN;
  else process.env.BRAIN_AUTH_TOKEN = priorToken;
}

console.log("Tiny Brain capability discovery: tenant binding, caller filtering, and live contract snapshot OK");
