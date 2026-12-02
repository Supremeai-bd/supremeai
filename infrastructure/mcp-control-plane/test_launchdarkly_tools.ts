/**
 * #1172 — LaunchDarkly flag-creation write-tool tests (launchdarkly.create_flag).
 * Offline, no network, no credentials.
 */
import assert from "node:assert/strict";
import { registerIntegrationTools } from "./src/tools/integrations.tools.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

type ToolHandler = (args: Record<string, unknown>) => Promise<{
  isError?: boolean;
  content: Array<{ type: string; text: string }>;
}>;

function captureTools(registerFn: (server: unknown) => Promise<void>): Promise<Map<string, ToolHandler>> {
  const handlers = new Map<string, ToolHandler>();
  const fakeServer = {
    tool(name: string, ...rest: unknown[]) {
      const handler = rest[rest.length - 1] as ToolHandler;
      handlers.set(name, handler);
    },
  };
  return registerFn(fakeServer).then(() => handlers);
}

async function withMockFetch(mockFetch: typeof fetch, run: () => Promise<void>): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = mockFetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

function jsonResponse(body: unknown, status = 201): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const agentCtx: RequestContext = { role: "agent", authenticated: true, tenantBound: false };
const viewerCtx: RequestContext = { role: "viewer", authenticated: true, tenantBound: false };

async function run(): Promise<void> {
  console.log("Running LaunchDarkly create_flag tests (#1172)...");

  const savedKey = process.env.LAUNCHDARKLY_API_KEY;
  const savedAdminKey = process.env.MCP_ADMIN_KEY;
  process.env.LAUNCHDARKLY_API_KEY = "test-ld-key";
  process.env.MCP_ADMIN_KEY = "test-admin-key-fixture";
  const handlers = await captureTools(registerIntegrationTools as (server: unknown) => Promise<void>);

  try {
    // 1. RBAC: a viewer cannot create a flag.
    await RequestContextStore.run(viewerCtx, async () => {
      const result = await handlers.get("launchdarkly.create_flag")!({
        key: "feature.agent-autonomy-l2",
        name: "Agent Autonomy L2 Kill Switch",
      });
      assert.equal(result.isError, true);
      assert.match(result.content[0].text, /Forbidden/);
    });
    console.log("  ✅ viewer forbidden from create_flag");

    // 2. create_flag is additive-only -- no HITL gate, agent role suffices,
    //    and sends a well-formed boolean-flag payload.
    let sentBody: Record<string, unknown> | null = null;
    let sentAuth: string | null = null;
    await withMockFetch(
      (async (_url: string, init?: RequestInit) => {
        sentBody = JSON.parse(String(init?.body));
        sentAuth = (init?.headers as Record<string, string>)?.Authorization ?? null;
        return jsonResponse({ key: "feature.agent-autonomy-l2", kind: "boolean" });
      }) as typeof fetch,
      async () => {
        await RequestContextStore.run(agentCtx, async () => {
          const result = await handlers.get("launchdarkly.create_flag")!({
            key: "feature.agent-autonomy-l2",
            name: "Agent Autonomy L2 Kill Switch",
            description: "Disables autonomous remediation when off",
            tags: ["kill-switch"],
          });
          assert.equal(result.isError, undefined, result.content[0]?.text);
        });
      },
    );
    assert.equal(sentBody?.key, "feature.agent-autonomy-l2");
    assert.equal(sentBody?.name, "Agent Autonomy L2 Kill Switch");
    assert.deepEqual(sentBody?.tags, ["kill-switch"]);
    assert.equal(sentAuth, "test-ld-key");
    const variations = sentBody?.variations as Array<{ value: boolean }>;
    assert.equal(variations.length, 2);
    assert.equal(variations[0].value, true);
    assert.equal(variations[1].value, false);
    console.log("  ✅ create_flag sends a well-formed boolean flag payload and is not HITL-gated for agent role");

    // 3. Optional fields (description/tags) are omitted, not sent as empty/undefined junk.
    let bareBody: Record<string, unknown> | null = null;
    await withMockFetch(
      (async (_url: string, init?: RequestInit) => {
        bareBody = JSON.parse(String(init?.body));
        return jsonResponse({ key: "ops.maintenance-banner", kind: "boolean" });
      }) as typeof fetch,
      async () => {
        await RequestContextStore.run(agentCtx, async () => {
          await handlers.get("launchdarkly.create_flag")!({
            key: "ops.maintenance-banner",
            name: "Maintenance Banner",
          });
        });
      },
    );
    assert.equal("description" in (bareBody as object), false);
    assert.equal("tags" in (bareBody as object), false);
    console.log("  ✅ optional description/tags are omitted entirely when not supplied");
  } finally {
    if (savedKey === undefined) delete process.env.LAUNCHDARKLY_API_KEY;
    else process.env.LAUNCHDARKLY_API_KEY = savedKey;
    if (savedAdminKey === undefined) delete process.env.MCP_ADMIN_KEY;
    else process.env.MCP_ADMIN_KEY = savedAdminKey;
  }

  console.log("All LaunchDarkly create_flag tests passed.");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
