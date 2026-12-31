// F2 experience writer (#2527, #2514 F2) — `tiny_brain.experience` contract:
// registration, disabled-by-default, ExperienceRecordRequest-shaped payload,
// BOTH auth headers (route token + experience-writer token), honest defaults
// (consent_to_learn=false, verified=false → no verified_by key), and the
// fail-open brain_unreachable path. Fully offline: fetch is mocked per call.
// #2926: decision_id/tenant_id forwarding (no zod stripping), tenant
// auto-attach for tenant-bound callers, cross-tenant mismatch fail-closed,
// and non-uuid decision_id rejection (no fabrication path).
import assert from "node:assert/strict";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { registerTinyBrainTools } from "./src/tools/tiny_brain.tools.js";
import { RequestContextStore } from "./src/policy/auth.context.js";

const priorUrl = process.env.TINY_BRAIN_URL;
const priorToken = process.env.BRAIN_AUTH_TOKEN;
const priorWriter = process.env.BRAIN_EXPERIENCE_WRITE_TOKEN;
const priorFetch = globalThis.fetch;

type ToolResult = { isError?: boolean; content: Array<{ type: string; text: string }> };

async function callExperience(
  client: Client,
  args: Record<string, unknown>,
): Promise<ToolResult> {
  try {
    return (await client.callTool({
      name: "tiny_brain.experience",
      arguments: args,
    })) as ToolResult;
  } catch (error) {
    // zod validation failures may surface as a protocol error instead of a
    // result; either shape counts as a rejection for the caller.
    return { isError: true, content: [{ type: "text", text: String(error) }] };
  }
}

async function main(): Promise<void> {
  const server = new McpServer({ name: "tiny-brain-experience-test", version: "1.0.0" });
  registerTinyBrainTools(server);
  const client = new Client({ name: "tiny-brain-experience-test-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();

  try {
    // ── 1. Registered + DISABLED by default (no TINY_BRAIN_URL) ──
    delete process.env.TINY_BRAIN_URL;
    delete process.env.BRAIN_AUTH_TOKEN;
    delete process.env.BRAIN_EXPERIENCE_WRITE_TOKEN;
    await server.connect(serverTransport);
    await client.connect(clientTransport);

    const listed = await client.listTools();
    assert.ok(
      listed.tools.some((tool) => tool.name === "tiny_brain.experience"),
      "tiny_brain.experience must be registered",
    );

    const disabled = await callExperience(client, {
      goal: "ship the release",
      strategy_key: "chat:turn",
      outcome: "success",
    });
    assert.notEqual(disabled.isError, true, "disabled path is not an error");
    const disabledBody = JSON.parse(disabled.content[0].text) as Record<string, unknown>;
    assert.equal(disabledBody.disabled, true, "no URL → DISABLED_TINY_BRAIN");
    assert.equal(disabledBody.reason?.includes("TINY_BRAIN_URL"), true);

    // ── 2. Blank goal rejected by the schema (brain rule: non-blank goal) ──
    const blankGoal = await callExperience(client, {
      goal: "",
      strategy_key: "chat:turn",
      outcome: "success",
    });
    assert.equal(blankGoal.isError, true, "blank goal must be rejected");

    // ── 3. Enabled: payload shape + both headers + honest defaults ──
    process.env.TINY_BRAIN_URL = "https://brain.example.test";
    process.env.BRAIN_AUTH_TOKEN = "route-token-value";
    process.env.BRAIN_EXPERIENCE_WRITE_TOKEN = "writer-token-value";
    let capturedUrl = "";
    let capturedInit: RequestInit | undefined;
    globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
      capturedUrl = String(input);
      capturedInit = init;
      return new Response(JSON.stringify({ ok: true, id: "exp-1" }), { status: 200 });
    }) as typeof fetch;

    // বাংলা মন্তব্য (#3147): decision_id এখন schema-optional — enabled হোক বা disabled,
    // অনুপস্থিত হলে Brain-এর কাছেই forward হয় (422 সততার সাথে পৃষ্ঠে আসে, #2926)।
    const decisionId = "1b3e0f1a-2c4d-4e5f-9a8b-7c6d5e4f3a2b";
    const recorded = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      strategy_steps: ["plan", "apply"],
      outcome: "success",
    });
    assert.notEqual(recorded.isError, true, "200 → success result");
    assert.ok(capturedUrl.endsWith("/v1/brain/experience"), "posts to the experience endpoint");
    const headers = (capturedInit?.headers ?? {}) as Record<string, string>;
    assert.equal(headers["Content-Type"], "application/json");
    assert.equal(headers["x-brain-token"], "route-token-value", "verify_brain_token header");
    assert.equal(
      headers["x-brain-experience-write-token"],
      "writer-token-value",
      "verify_experience_writer header",
    );
    const body = JSON.parse(String(capturedInit?.body)) as Record<string, unknown>;
    assert.equal(body.goal, "deploy the marketing site");
    assert.deepEqual(body.strategy, { key: "chat:turn", steps: ["plan", "apply"] });
    assert.equal(body.outcome, "success");
    assert.equal(body.consent_to_learn, false, "consent defaults to false (Brain 403s honestly)");
    assert.equal(body.verified, false, "never auto-verified");
    assert.equal(
      Object.hasOwn(body, "verified_by"),
      false,
      "no verified_by without verified=true (no fabricated verifier)",
    );

    // ── 4. Explicit consent passes through (the only way Brain stores) ──
    const consented = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "partial",
      consent_to_learn: true,
      decision_id: decisionId,
    });
    assert.notEqual(consented.isError, true);
    const consentBody = JSON.parse(String(capturedInit?.body)) as Record<string, unknown>;
    assert.equal(consentBody.consent_to_learn, true);
    assert.equal(consentBody.outcome, "partial");

    // ── 5. Network failure → fail-open brain_unreachable (never throws) ──
    globalThis.fetch = (async () => {
      throw new TypeError("network disabled in hermetic test run");
    }) as typeof fetch;
    const unreachable = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      decision_id: decisionId,
      outcome: "success",
    });
    assert.equal(unreachable.isError, true, "fetch throw → isError result");
    const unreachableBody = JSON.parse(unreachable.content[0].text) as Record<string, unknown>;
    assert.equal(unreachableBody.reason, "brain_unreachable");

    // ── 6. #2926: decision_id + tenant_id ফরওয়ার্ড হয় (zod আর strip করে না) ──
    globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
      capturedUrl = String(input);
      capturedInit = init;
      return new Response(JSON.stringify({ ok: true, id: "exp-2" }), { status: 200 });
    }) as typeof fetch;
    // বাংলা মন্তব্য (#3147): section-3-এর decisionId-ই পুনর্ব্যবহার — নতুন declare নয়।
    const forwarded = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "success",
      consent_to_learn: true,
      decision_id: decisionId,
      tenant_id: "tenant-alpha",
    });
    assert.notEqual(forwarded.isError, true, "422-fix: decision_id/tenant_id accepted by the schema");
    const fwdBody = JSON.parse(String(capturedInit?.body)) as Record<string, unknown>;
    assert.equal(fwdBody.decision_id, decisionId, "real route output forwarded verbatim");
    assert.equal(fwdBody.tenant_id, "tenant-alpha", "explicit tenant_id forwarded (unbound caller)");

    // ── 7. #2926: non-uuid decision_id zod-reject (fabrication-পথ নেই) ──
    const badDecision = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "success",
      decision_id: "not-a-uuid",
    });
    assert.equal(badDecision.isError, true, "non-uuid decision_id must be rejected");

    // ── 8. #2926: tenant-বাউন্ড caller — param না থাকলে নিজ tenant auto-attach;
    //    অমিল হলে fail-closed (cross-tenant write অচল) ──
    const boundContext = {
      role: "agent" as const,
      authenticated: true,
      tenantBound: true,
      tenantId: "tenant-alpha",
    };
    const auto = await RequestContextStore.run(boundContext, () => callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "success",
      decision_id: decisionId,
    }));
    assert.notEqual(auto.isError, true, "bound caller auto-attach is not an error");
    const autoBody = JSON.parse(String(capturedInit?.body)) as Record<string, unknown>;
    assert.equal(autoBody.tenant_id, "tenant-alpha", "bound tenant auto-attached when param absent");

    const mismatch = await RequestContextStore.run(boundContext, () => callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "success",
      decision_id: decisionId,
      tenant_id: "tenant-other",
    }));
    assert.equal(mismatch.isError, true, "cross-tenant write must be fail-closed");
    const mismatchBody = JSON.parse(mismatch.content[0].text) as Record<string, unknown>;
    assert.equal(mismatchBody.reason, "tenant_id_mismatch_with_bound_caller");

    // ── 9. #2926: decision_id/tenant_id দুটোই অনুপস্থিত + আনবাউন্ড caller →
    //    বডিতে নতুন কোনো কী ভুয়া যোগ হয় না (Brain 422 সততার সাথে পৃষ্ঠে আসে) ──
    const bare = await callExperience(client, {
      goal: "deploy the marketing site",
      strategy_key: "chat:turn",
      outcome: "success",
    });
    assert.notEqual(bare.isError, true);
    const bareBody = JSON.parse(String(capturedInit?.body)) as Record<string, unknown>;
    assert.equal(Object.hasOwn(bareBody, "decision_id"), false, "no fabricated decision_id");
    assert.equal(Object.hasOwn(bareBody, "tenant_id"), false, "no fabricated tenant_id");

    console.log("test_tiny_brain_experience: all assertions passed");
  } finally {
    globalThis.fetch = priorFetch;
    if (priorUrl === undefined) delete process.env.TINY_BRAIN_URL;
    else process.env.TINY_BRAIN_URL = priorUrl;
    if (priorToken === undefined) delete process.env.BRAIN_AUTH_TOKEN;
    else process.env.BRAIN_AUTH_TOKEN = priorToken;
    if (priorWriter === undefined) delete process.env.BRAIN_EXPERIENCE_WRITE_TOKEN;
    else process.env.BRAIN_EXPERIENCE_WRITE_TOKEN = priorWriter;
    await client.close();
    await server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
