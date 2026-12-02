/**
 * #1171 — UptimeRobot write-capability tests (create_monitor / set_monitor_status).
 * Offline, no network, no credentials. Mocks globalThis.fetch and captures tool
 * handlers via a fake McpServer, the same pattern test_supabase_security.ts uses.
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

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const agentCtx: RequestContext = { role: "agent", authenticated: true, tenantBound: false };
const adminCtx: RequestContext = { role: "admin", authenticated: true, tenantBound: false };
const viewerCtx: RequestContext = { role: "viewer", authenticated: true, tenantBound: false };

async function run(): Promise<void> {
  console.log("Running UptimeRobot write-tool tests (#1171)...");

  const savedKey = process.env.UPTIMEROBOT_API_KEY;
  const savedAdminKey = process.env.MCP_ADMIN_KEY;
  process.env.UPTIMEROBOT_API_KEY = "test-key";
  // HITL approval-link signing (policy/approvals/signing.ts) requires MCP_ADMIN_KEY
  // to be configured -- fails closed (throws) otherwise, which is correct in
  // production but means this offline test must supply a fixture key.
  process.env.MCP_ADMIN_KEY = "test-admin-key-fixture";
  const handlers = await captureTools(registerIntegrationTools as (server: unknown) => Promise<void>);

  try {
    // 1. RBAC: a viewer cannot call either tool.
    await RequestContextStore.run(viewerCtx, async () => {
      const result = await handlers.get("uptimerobot.create_monitor")!({
        friendly_name: "x", url: "https://example.com/health", interval: 300,
      });
      assert.equal(result.isError, true);
      assert.match(result.content[0].text, /Forbidden/);
    });
    console.log("  ✅ viewer forbidden from create_monitor");

    // 2. create_monitor is additive-only — no HITL gate, agent role suffices.
    let sentBody: Record<string, unknown> | null = null;
    await withMockFetch(
      (async (_url: string, init?: RequestInit) => {
        sentBody = JSON.parse(String(init?.body));
        return jsonResponse({ stat: "ok", monitor: { id: 123, status: 1 } });
      }) as typeof fetch,
      async () => {
        await RequestContextStore.run(agentCtx, async () => {
          const result = await handlers.get("uptimerobot.create_monitor")!({
            friendly_name: "SupremeAI MCP Tower",
            url: "https://supremeai-mcp-tower-live.onrender.com/health",
            interval: 300,
          });
          assert.equal(result.isError, undefined, result.content[0]?.text);
          assert.ok(result.content[0].text.includes('"stat": "ok"'));
        });
      },
    );
    assert.equal(sentBody?.friendly_name, "SupremeAI MCP Tower");
    assert.equal(sentBody?.type, 1);
    console.log("  ✅ create_monitor sends the expected payload and is not HITL-gated for agent role");

    // 3. set_monitor_status pause/resume are not HITL-gated.
    await withMockFetch(
      (async () => jsonResponse({ stat: "ok" })) as typeof fetch,
      async () => {
        await RequestContextStore.run(agentCtx, async () => {
          const result = await handlers.get("uptimerobot.set_monitor_status")!({
            monitor_id: 804077830,
            action: "pause",
          });
          assert.equal(result.isError, undefined, result.content[0]?.text);
        });
      },
    );
    console.log("  ✅ set_monitor_status(pause) succeeds without approval for agent role");

    // 4. set_monitor_status delete, as a non-admin, must be blocked pending HITL
    //    approval -- and must NOT call deleteMonitor before approval. This
    //    matches the exact existing github.merge_pr HITL gate behavior
    //    (fail-closed Forbidden error instructing the caller how to get
    //    approval), not a bespoke flow invented for this one tool.
    let deleteCalled = false;
    await withMockFetch(
      (async (url: string) => {
        if (String(url).includes("deleteMonitor")) deleteCalled = true;
        return jsonResponse({ stat: "ok" });
      }) as typeof fetch,
      async () => {
        await RequestContextStore.run(agentCtx, async () => {
          const result = await handlers.get("uptimerobot.set_monitor_status")!({
            monitor_id: 804077830,
            action: "delete",
          });
          assert.equal(result.isError, true);
          assert.match(result.content[0].text, /requires human approval \(HITL\)/);
        });
      },
    );
    assert.equal(deleteCalled, false, "deleteMonitor must never be called before HITL approval");
    console.log("  ✅ set_monitor_status(delete) requires HITL approval (fail-closed) and does not delete pre-approval");

    // 5. Admin role is exempt from the HITL gate (same pattern as merge_pr for admin+).
    let adminDeleteCalled = false;
    await withMockFetch(
      (async (url: string) => {
        if (String(url).includes("deleteMonitor")) adminDeleteCalled = true;
        return jsonResponse({ stat: "ok" });
      }) as typeof fetch,
      async () => {
        await RequestContextStore.run(adminCtx, async () => {
          const result = await handlers.get("uptimerobot.set_monitor_status")!({
            monitor_id: 804077830,
            action: "delete",
          });
          assert.equal(result.isError, undefined, result.content[0]?.text);
        });
      },
    );
    assert.equal(adminDeleteCalled, true, "admin role is HITL-exempt and should delete directly");
    console.log("  ✅ admin role bypasses HITL (self-approving), matching merge_pr precedent");
  } finally {
    if (savedKey === undefined) delete process.env.UPTIMEROBOT_API_KEY;
    else process.env.UPTIMEROBOT_API_KEY = savedKey;
    if (savedAdminKey === undefined) delete process.env.MCP_ADMIN_KEY;
    else process.env.MCP_ADMIN_KEY = savedAdminKey;
  }

  console.log("All UptimeRobot write-tool tests passed.");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
