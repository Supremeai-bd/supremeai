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
  () => ({ content: [{ type: "text", text: "unused" }] }),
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

const server = new McpServer({ name: "tiny-brain-discovery-test", version: "1.0.0" });
const originalTool = server.tool.bind(server);
const testContext = {
  role: "agent" as const,
  accessMode: "agent" as const,
  authenticated: true,
  tenantBound: true,
  tenantId: "tenant-alpha",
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

try {
  process.env.TINY_BRAIN_URL = "https://brain.example.test";
  process.env.BRAIN_AUTH_TOKEN = "test-internal-token";
  globalThis.fetch = async (_input, init) => {
    capturedBody = JSON.parse(String(init?.body)) as Record<string, unknown>;
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  };
  await server.connect(serverTransport);
  await client.connect(clientTransport);

  const result = await client.callTool({
    name: "tiny_brain_route",
    arguments: {
      prompt: "Search GitHub code for retry logic",
      previous_attempts: [{ capability_name: "github_search_code", outcome: "failure" }],
    },
  });

  assert.equal(result.isError, false);
  assert.deepEqual(capturedBody?.previous_attempts, [
    { capability_name: "github_search_code", outcome: "failure" },
  ], "bounded observations are forwarded as advisory-only replan context");
  assert.equal(capturedBody?.tenant_id, "tenant-alpha", "tenant identity comes from authenticated transport context");
  assert.equal(capturedBody?.capability_catalog_revision, 2, "snapshot carries live catalog revision");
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

  bindTenant = false;
  capturedBody = undefined;
  await client.callTool({
    name: "tiny_brain_route",
    arguments: { prompt: "Search GitHub code for retry logic" },
  });
  assert.ok(!Object.hasOwn(capturedBody ?? {}, "tenant_id"), "unbound requests cannot choose a tenant");
  assert.ok(!Object.hasOwn(capturedBody ?? {}, "capabilities"), "unbound requests receive no catalog snapshot");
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
