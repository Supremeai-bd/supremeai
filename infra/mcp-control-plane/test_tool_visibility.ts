import assert from "node:assert/strict";
import type { IncomingMessage } from "node:http";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { registerHarnessTools } from "./src/tools/harness.tools.js";
import { registerTinyBrainTools } from "./src/tools/tiny_brain.tools.js";
import { RequestContextStore } from "./src/policy/auth.context.js";
import { defaultClientScopes, changeClientProfile, registerClient } from "./src/policy/client-registry.js";
import { toolAccessError } from "./src/policy/mcp-access.js";
import {
  TOOL_PROFILES,
  attachDiscoveryFilter,
  isValidToolProfile,
  profileForProvider,
  toolListAccessError,
} from "./src/policy/tool-visibility.js";

/**
 * Tool Exposure Policy contract tests.
 *
 * বাংলা মন্তব্য: যাচাই হয় —
 *   ১. profile helpers (validation, provider-derivation, profile invariants)
 *   ২. toolListAccessError = toolAccessError ∩ profile (list ⊆ call invariant)
 *   ৩. fail-closed: context ছাড়া list কখনোই tool দেখায় না
 *   ৪. attachDiscoveryFilter e2e (real InMemoryTransport): RBAC × profile
 *      matrix, wrap পথে descriptor fidelity, kill-switch no-op
 *   ৫. visibility ≠ authorization: hidden tool সরাসরি call করলে RBAC-ই ভোট দেয়
 *   ৬. client-registry integration (register/set/clear/derive-once guests)
 */

// ─── ১. Profile helpers ────────────────────────────────────────────────────
assert.equal(isValidToolProfile("chatgpt"), true);
assert.equal(isValidToolProfile("readonly"), true);
assert.equal(isValidToolProfile("full"), false);
assert.equal(isValidToolProfile(undefined), false);
assert.equal(isValidToolProfile("GODMODE"), false);

assert.equal(profileForProvider("chatgpt"), "chatgpt");
assert.equal(profileForProvider("ChatGPT"), undefined, "provider labels are lowercase — no accidental match");
assert.equal(profileForProvider("claude"), undefined, "only chatgpt gets a default profile");
assert.equal(profileForProvider(undefined), undefined);

// Profile invariants: sanitized wire names, no dupes, readonly ⊆ chatgpt,
// and NEVER a secret-class tool in any profile (invariant 1 + #695 SSoT).
const SECRET_CLASS = ["infisical_list", "infisical_get", "infisical_set", "github_list_secrets", "render_get_env_vars"];
for (const [profile, tools] of Object.entries(TOOL_PROFILES)) {
  assert.equal(new Set(tools).size, tools.length, `${profile} profile must not contain duplicates`);
  for (const name of tools) {
    assert.match(name, /^[a-z_][a-z_0-9]*$/, `${profile}/${name} must be a sanitized wire name`);
    assert.ok(!name.includes("."), `${profile}/${name} must be sanitized (dots→underscores)`);
    assert.ok(!SECRET_CLASS.includes(name), `${profile} must never expose secret-class tools (${name})`);
  }
  assert.ok(tools.length > 10, `${profile} profile must stay useful (${tools.length} tools)`);
}
for (const name of TOOL_PROFILES.readonly) {
  assert.ok(TOOL_PROFILES.chatgpt.includes(name), "readonly ⊆ chatgpt");
}
assert.ok(!TOOL_PROFILES.readonly.includes("notify_telegram"), "readonly excludes the notify write channel");
assert.ok(!TOOL_PROFILES.readonly.includes("agent_review_workflow_execute"), "readonly excludes workflow execution");

// বাংলা (single-rule 2026-12-30): RBAC স্তর এখন DB role tool-set — test env-এ
// agent grant গুলো fetch-mock দিয়ে cache-এ তুলি (prod-এ DB-ই এই কাজ করে)।
process.env.CONTROL_PLANE_SUPABASE_URL = "https://control.example.test";
process.env.CONTROL_PLANE_SUPABASE_KEY = "test-key";
globalThis.fetch = (async (input: unknown) => {
  if (String(input).includes("tool_access_policy")) {
    return Response.json([
      "github_read_file", "notify_telegram", "system_diagnose", "echo_with_schema", "system_summary", "system_health", "tiny_brain_top_ai",
    ].map((tool_name) => ({ scope_type: "role", scope_value: "agent", tool_name, effect: "allow", priority: 100 })));
  }
  return Response.json([{ count: 1 }]);
}) as typeof fetch;
const { refreshToolAccessCache } = await import("./src/dynamic/tool-access-policy.js");
const { invalidateControlPlaneHealth } = await import("./src/dynamic/control-plane-db.js");
invalidateControlPlaneHealth();
await refreshToolAccessCache(true);

// ─── ২+৩. toolListAccessError matrix (RBAC ∩ profile, fail-closed) ─────────// No context at all → fail-closed: nothing is listable.
assert.ok(toolListAccessError("system_summary"), "no context must deny listing (fail-closed)");
assert.ok(toolListAccessError("github_read_file"), "no context must deny listing (fail-closed)");

// Anonymous ChatGPT guest (public_viewer): sees ONLY the curated tools that
// also pass RBAC — before the fix this caller saw the FULL ~90-tool registry.
await RequestContextStore.run({ role: "viewer", accessMode: "public_viewer", authenticated: false, scopes: [] }, async () => {
  assert.ok(toolListAccessError("github_read_file")?.includes("not granted"), "public_viewer must not see restricted tools");
  assert.ok(toolListAccessError("autonomy_kill_switch"), "public_viewer must never see destructive tools");
});

// Agent WITHOUT a profile → full RBAC surface (unchanged behavior).
await RequestContextStore.run({ role: "agent", authenticated: true, scopes: defaultClientScopes("agent") }, async () => {
  assert.equal(toolListAccessError("github_read_file"), null);
  assert.ok(
    toolListAccessError("autonomy_kill_switch")?.includes("not granted"),
    "single rule: agent has no grant for kill switch (DB tool set)",
  );
  assert.equal(toolListAccessError("system_diagnose"), null, "no profile → no profile filtering (agent-visible registry tool)");
  assert.equal(toolListAccessError("echo_with_schema"), null);
});

// Agent WITH the chatgpt profile → curated subset only.
await RequestContextStore.run({ role: "agent", authenticated: true, scopes: defaultClientScopes("agent"), toolProfile: "chatgpt" }, async () => {
  assert.equal(toolListAccessError("github_read_file"), null);
  assert.equal(toolListAccessError("notify_telegram"), null);
  assert.ok(toolListAccessError("system_diagnose")?.includes("'chatgpt'"), "profile hides non-curated tools");
  assert.ok(toolListAccessError("echo_with_schema")?.includes("'chatgpt'"), "profile hides unknown tools");
  assert.ok(toolListAccessError("autonomy_kill_switch")?.includes("not granted"), "RBAC denial wins over profile (#2295 secret-class)");
  assert.ok(toolListAccessError("github_list_secrets")?.includes("not granted"), "RBAC denial wins over profile (secret-class)");
});

// Agent WITH the readonly profile → notify write channel hidden too.
await RequestContextStore.run({ role: "agent", authenticated: true, scopes: defaultClientScopes("agent"), toolProfile: "readonly" }, async () => {
  assert.ok(toolListAccessError("notify_telegram")?.includes("'readonly'"), "readonly profile hides mutating tools");
  assert.equal(toolListAccessError("github_read_file"), null);
});

// Admin + profile → still curated (profile applies to every role).
await RequestContextStore.run({ role: "admin", accessMode: "admin", authenticated: true, scopes: ["*"] }, async () => {
  assert.equal(toolListAccessError("autonomy_kill_switch"), null);
});

// ─── ৪. attachDiscoveryFilter — real InMemoryTransport e2e ────────────────
async function makeFilteredServer(includeIntegrations = false): Promise<McpServer> {
  const server = new McpServer({ name: "tower-visibility-test", version: "1.0.0" });
  // Mirror index.ts: sanitize names + wrap EVERY handler in the RBAC gate.
  const originalTool = server.tool.bind(server);
  (server as unknown as { tool: unknown }).tool = (name: string, ...args: unknown[]) => {
    const sanitizedName = name.replace(/\./g, "_");
    let handlerIndex = -1;
    for (let i = args.length - 1; i >= 0; i--) {
      if (typeof args[i] === "function") { handlerIndex = i; break; }
    }
    if (handlerIndex >= 0) {
      const originalHandler = args[handlerIndex] as (toolArgs: unknown, extra: unknown) => unknown;
      args[handlerIndex] = async (toolArgs: unknown) => {
        const denial = toolAccessError(sanitizedName);
        if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
        return originalHandler(toolArgs, {});
      };
    }
    return (originalTool as unknown as (n: string, ...a: unknown[]) => unknown)(sanitizedName, ...args);
  };

  server.tool("system.summary", "System summary", {}, async () => ({ content: [{ type: "text", text: "summary" }] }));
  server.tool("system.health", "Tower health", {}, async () => ({ content: [{ type: "text", text: "healthy" }] }));
  server.tool("github.read_file", "Read a repo file", { path: z.string() }, async () => ({ content: [{ type: "text", text: "file" }] }));
  server.tool("notify.telegram", "Send a telegram note", { text: z.string() }, async () => ({ content: [{ type: "text", text: "sent" }] }));
  server.tool("autonomy.kill_switch", "Destructive admin action", {}, async () => ({ content: [{ type: "text", text: "killed" }] }));
  server.tool("echo.with_schema", "Nested schema echo", { payload: z.object({ value: z.string() }) }, async (toolArgs: unknown) => ({ content: [{ type: "text", text: JSON.stringify(toolArgs) }] }));

  if (includeIntegrations) {
    registerHarnessTools(server);
    registerTinyBrainTools(server);
  }
  attachDiscoveryFilter(server);
  return server;
}

async function listToolsUnder(context: Parameters<typeof RequestContextStore.run>[0]): Promise<string[]> {
  const server = await makeFilteredServer();
  const client = new Client({ name: "visibility-test-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    return await RequestContextStore.run(context, async () => {
      const result = await client.listTools();
      return (result.tools ?? []).map((tool) => tool.name);
    });
  } finally {
    try { await client.close(); } catch { /* already closed */ }
    try { await server.close(); } catch { /* already closed */ }
  }
}

const adminCtx = { role: "admin" as const, accessMode: "admin" as const, authenticated: true, scopes: ["*"] };
const agentCtx = { role: "agent" as const, authenticated: true, scopes: defaultClientScopes("agent") };
const agentChatgptCtx = { ...agentCtx, toolProfile: "chatgpt" as const };
const viewerCtx = { role: "viewer" as const, authenticated: true, scopes: defaultClientScopes("viewer") };

// Admin, no profile → everything (registration order preserved by the wrap).
const adminList = await listToolsUnder(adminCtx);
assert.deepEqual(adminList, ["system_summary", "system_health", "github_read_file", "notify_telegram", "autonomy_kill_switch", "echo_with_schema"]);

// Agent, no profile → full RBAC surface MINUS secret-class (#2295:
// autonomy_kill_switch is admin-only, so it drops out of agent discovery).
const agentList = await listToolsUnder(agentCtx);
assert.deepEqual(agentList, adminList.filter((t) => t !== "autonomy_kill_switch"));

// Agent + chatgpt profile → exactly the curated members of this fixture.
const agentChatgptList = await listToolsUnder(agentChatgptCtx);
assert.deepEqual(agentChatgptList, ["system_summary", "system_health", "github_read_file", "notify_telegram"]);

// Authenticated viewer, no profile → single rule: no DB grant row for the
// viewer role in this fixture → empty discovery (admin grants per role in prod).
const viewerList = await listToolsUnder(viewerCtx);
assert.deepEqual(viewerList, []);

// No context → empty list (fail-closed).
{
  const server = await makeFilteredServer();
  const client = new Client({ name: "visibility-test-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    // NOTE: deliberately NO RequestContextStore.run — discovery must fail closed.
    const result = await client.listTools();
    assert.deepEqual(result.tools ?? [], [], "no request context ⇒ EMPTY discovery (fail-closed)");
  } finally {
    try { await client.close(); } catch { /* already closed */ }
    try { await server.close(); } catch { /* already closed */ }
  }
}

// list ⊆ call invariant, checked per context over the REAL decision fns.
for (const [label, context, list] of [
  ["admin", adminCtx, adminList],
  ["agent", agentCtx, agentList],
  ["agent+chatgpt", agentChatgptCtx, agentChatgptList],
  ["viewer", viewerCtx, viewerList],
] as const) {
  await RequestContextStore.run(context, async () => {
    for (const name of list) {
      assert.equal(toolAccessError(name), null, `${label}: listed tool '${name}' must be callable`);
      assert.equal(toolListAccessError(name), null, `${label}: listed tool '${name}' must pass the full discovery gate`);
    }
  });
}

// ─── ৫. Visibility ≠ authorization: hidden-but-callable stays RBAC-gated ──
{
  const server = await makeFilteredServer();
  const client = new Client({ name: "visibility-test-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    await RequestContextStore.run(agentChatgptCtx, async () => {
      // autonomy_kill_switch is HIDDEN from this caller's list (profile AND #2295 RBAC)…
      const list = await client.listTools();
      assert.ok(!(list.tools ?? []).some((tool) => tool.name === "autonomy_kill_switch"));
      // …and a profile-hidden but RBAC-allowed tool stays callable: visibility ≠ authorization.
      const call = await client.callTool({ name: "echo_with_schema", arguments: { payload: { value: "x" } } });
      assert.notEqual((call as { isError?: boolean }).isError, true, "profile hides; RBAC decides calls");
      // And the RBAC gate still denies roles that lack permission.
      const viewerResult = await RequestContextStore.run(viewerCtx, async () =>
        client.callTool({ name: "github_read_file", arguments: { path: "x" } }),
      );
      assert.equal((viewerResult as { isError?: boolean }).isError, true, "viewer still denied by the call-path RBAC gate");
    });
  } finally {
    try { await client.close(); } catch { /* already closed */ }
    try { await server.close(); } catch { /* already closed */ }
  }
}

// Wrap path preserves SDK descriptor fidelity (schemas survive).
{
  const server = await makeFilteredServer();
  const client = new Client({ name: "visibility-test-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    await RequestContextStore.run(adminCtx, async () => {
      const result = await client.listTools();
      const echo = (result.tools ?? []).find((tool) => tool.name === "echo_with_schema");
      assert.ok(echo, "admin must see echo_with_schema");
      const props = (echo!.inputSchema as { properties?: Record<string, unknown> }).properties ?? {};
      assert.ok(props["payload"], "wrapped handler must keep the SDK-built input schema");
    });
  } finally {
    try { await client.close(); } catch { /* already closed */ }
    try { await server.close(); } catch { /* already closed */ }
  }
}

// Verify the six real tool descriptors as they appear on the SDK wire.
{
  const server = await makeFilteredServer(true);
  const client = new Client({ name: "integration-descriptor-client", version: "1.0.0" });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  const hints = new Map([
    ["harness_ping", true], ["harness_pipeline_status", true], ["harness_list_environments", true],
    ["tiny_brain_route", false], ["tiny_brain_top_ai", false], ["kaggle_shadow_status", true],
  ]);
  const originalFetch = globalThis.fetch;
  let refreshCalls = 0;
  globalThis.fetch = async () => {
    refreshCalls++;
    return new Response("{}", { status: 200 });
  };
  try {
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    await RequestContextStore.run(adminCtx, async () => {
      const tools = (await client.listTools()).tools;
      for (const [name, isRead] of hints) {
        const descriptor = tools.find((tool) => tool.name === name);
        assert.ok(descriptor, `${name} should be listed for an admin`);
        assert.deepEqual(descriptor.annotations, {
          readOnlyHint: isRead, destructiveHint: false, idempotentHint: isRead, openWorldHint: true,
        }, name);
      }
    });
    await RequestContextStore.run(agentChatgptCtx, async () => {
      const list = await client.listTools();
      assert.ok(list.tools.every((tool) => !hints.has(tool.name)), "profile still curates discovery");
      // Disabled-by-default: without TINY_BRAIN_URL the tool returns the disabled
      // payload and never fetches (the default HF space is retired).
      const disabled = await client.callTool({ name: "tiny_brain_top_ai", arguments: { force: true } });
      assert.notEqual(disabled.isError, true, "disabled mode is a clean result, not an error");
      assert.ok(JSON.stringify(disabled.content).includes("disabled"), "disabled payload returned");
      assert.equal(refreshCalls, 0);
      // With TINY_BRAIN_URL set, the original call policy still applies.
      process.env.TINY_BRAIN_URL = "https://tinybrain.test";
      const call = await client.callTool({ name: "tiny_brain_top_ai", arguments: { force: true } });
      assert.notEqual(call.isError, true, "the hidden tool still uses the original call policy");
      delete process.env.TINY_BRAIN_URL;
    });
    assert.equal(refreshCalls, 1);
  } finally {
    globalThis.fetch = originalFetch;
    await client.close();
    await server.close();
  }
}

// ─── ৪ক. tools/list pagination — backward compatible + cursor follow ───────
// Default page size (200) is far above this fixture's 6 tools, so the existing
// assertions above (deepEqual full lists, no nextCursor) already prove the
// no-regression path. Here we force a tiny page size and verify cursor paging.
{
  const previous = process.env.MCP_TOOLS_PAGE_SIZE;
  process.env.MCP_TOOLS_PAGE_SIZE = "2";
  try {
    const server = await makeFilteredServer();
    const client = new Client({ name: "pagination-test-client", version: "1.0.0" });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    try {
      await server.connect(serverTransport);
      await client.connect(clientTransport);
      await RequestContextStore.run(adminCtx, async () => {
        const page1 = await client.listTools();
        assert.deepEqual((page1.tools ?? []).map((t) => t.name), ["system_summary", "system_health"]);
        assert.equal(page1.nextCursor, "2", "first page must advertise a nextCursor");

        const page2 = await client.listTools({ cursor: page1.nextCursor });
        assert.deepEqual((page2.tools ?? []).map((t) => t.name), ["github_read_file", "notify_telegram"]);
        assert.equal(page2.nextCursor, "4");

        const page3 = await client.listTools({ cursor: page2.nextCursor });
        assert.deepEqual((page3.tools ?? []).map((t) => t.name), ["autonomy_kill_switch", "echo_with_schema"]);
        assert.equal(page3.nextCursor, undefined, "last page carries no nextCursor");

        // Paginated traversal must reconstruct the unpaginated list exactly.
        const seen = [...(page1.tools ?? []), ...(page2.tools ?? []), ...(page3.tools ?? [])].map((t) => t.name);
        assert.deepEqual(seen, adminList, "paginated traversal must equal the unpaginated list");
      });
    } finally {
      try { await client.close(); } catch { /* already closed */ }
      try { await server.close(); } catch { /* already closed */ }
    }
  } finally {
    if (previous === undefined) delete process.env.MCP_TOOLS_PAGE_SIZE;
    else process.env.MCP_TOOLS_PAGE_SIZE = previous;
  }
}

// ─── Kill-switch: MCP_DISCOVERY_FILTER=off installs NOTHING ───────────────
{
  process.env.MCP_DISCOVERY_FILTER = "off";
  try {
    const server = await makeFilteredServer();
    // makeFilteredServer already ran attachDiscoveryFilter with the kill-switch
    // ON — it must have been a NO-OP: the profile below would otherwise filter
    // the list down, but the SDK's unfiltered handler still returns all 6.
    const client = new Client({ name: "visibility-test-client", version: "1.0.0" });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    try {
      await server.connect(serverTransport);
      await client.connect(clientTransport);
      await RequestContextStore.run({ role: "agent", authenticated: true, scopes: [], toolProfile: "chatgpt" }, async () => {
        const result = await client.listTools();
        assert.equal((result.tools ?? []).length, 6, "kill-switch → unfiltered SDK behavior");
      });
    } finally {
      try { await client.close(); } catch { /* already closed */ }
      try { await server.close(); } catch { /* already closed */ }
    }
  } finally {
    delete process.env.MCP_DISCOVERY_FILTER;
  }
}

// ─── ৬. Client-registry integration ──────────────────────────────────────
function fakeReq(userAgent: string, ip = "203.0.113.99"): IncomingMessage {
  return {
    headers: { "user-agent": userAgent, "x-forwarded-for": ip },
    socket: { remoteAddress: ip },
  } as unknown as IncomingMessage;
}

const profiled = registerClient("Profiled AI", "agent", defaultClientScopes("agent"), undefined, "generic", "streamable-http", "tenant_default", undefined, "chatgpt");
assert.equal(profiled.client.toolProfile, "chatgpt");

const updated = changeClientProfile(profiled.client.id, "readonly");
assert.equal(updated?.toolProfile, "readonly");
const cleared = changeClientProfile(profiled.client.id, null);
assert.equal(cleared?.toolProfile, undefined);
assert.throws(() => changeClientProfile(profiled.client.id, "godmode" as never), /toolProfile must be/);

// Profile derivation (single-rule 2026-12-30): auto-register/guests are gone.
// Dashboard registration carries the profile explicitly: a chatgpt-profile
// client keeps it, a full-surface client has none.
const chatgptClient = registerClient("ChatGPT Visibility Probe", "viewer", defaultClientScopes("viewer"), undefined, "chatgpt", "streamable-http", undefined, undefined, "chatgpt");
assert.equal(chatgptClient.client.toolProfile, "chatgpt", "registered chatgpt client carries the curated profile");
const fullClient = registerClient("Claude Visibility Probe", "viewer", defaultClientScopes("viewer"), undefined, "claude", "streamable-http");
assert.equal(fullClient.client.toolProfile, undefined, "non-chatgpt clients keep the full surface");

// ─── ৭. Curated ⊆ registered guard (V.8, 2027-01-02) ─────────────────────
// বাংলা: curated নামের প্রতিটিই কোথাও না কোথাও register হতে হবে — ghost
// (retired AI tools #643, unregistered bridge_*) ফেরত এলে এই guard ধরে।
// Static extraction: .tool("…") / .registerTool("…") / registerSchemaInspect("…")
// (memory adapter-এর variable-name registration curated-এ নেই বলে allowlist লাগে না)।
{
  const { readFileSync, readdirSync } = await import("node:fs");
  const { join } = await import("node:path");
  const { STANDARD_CURATED_TOOLS } = await import("./src/policy/tool-visibility.js");
  const srcRoot = join(process.cwd(), "src");
  const walk = (dir: string): string[] =>
    readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
      e.isDirectory() ? walk(join(dir, e.name)) : e.name.endsWith(".ts") ? [join(dir, e.name)] : []);
  const registered = new Set<string>();
  const patterns = [/\.(?:tool|registerTool)\(\s*"([^"]+)"/g, /registerSchemaInspect\(\s*"([^"]+)"/g];
  for (const file of walk(srcRoot)) {
    const text = readFileSync(file, "utf8");
    for (const pattern of patterns) {
      for (const m of text.matchAll(pattern)) registered.add(m[1].replaceAll(".", "_"));
    }
  }
  const ghosts = STANDARD_CURATED_TOOLS.filter((name) => !registered.has(name));
  assert.deepEqual(ghosts, [], `curated tools must all be registered (ghosts: ${ghosts.join(", ")})`);
}

console.log("Tool visibility (Tool Exposure Policy) tests passed");
