/**
 * B.1/V.10 (2027-01-02) — browser.view / browser.action proxy contract:
 * default-deny without context, agent read with owner-proof headers,
 * honest disabled without secret, HITL admin gate on action (fetch-stubbed).
 *
 * বাংলা মন্তব্য: proof HMAC পুনঃহিসাব করে যাচাই হয় (browser-owner-v1.<owner>.<ts>),
 * আর disabled অবস্থায় fetch একবারও ডাকা হয় না — session fabricate নয়।
 */
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { registerBrowserTools } from "./src/tools/browser.tools.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";

const SECRET_KEYS = ["BROWSER_SERVICE_TOKEN", "STEALTH_WEBHOOK_SECRET", "SUPREMEAI_MASTER_KEY", "API_KEY_SIGNING_SECRET"] as const;
const saved = new Map<string, string | undefined>();
for (const k of [...SECRET_KEYS, "BROWSER_TOWER_OWNER", "BROWSER_SERVICE_URL"]) saved.set(k, process.env[k]);

interface SeenRequest { url: string; method: string; headers: Record<string, string>; body?: string }
const seen: SeenRequest[] = [];
let responder: (req: SeenRequest) => { status: number; body: unknown } = () => ({ status: 200, body: { sessions: [] } });

const realFetch = globalThis.fetch;
globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
  const headers: Record<string, string> = {};
  const h = (init?.headers ?? {}) as Record<string, string>;
  for (const [k, v] of Object.entries(h)) headers[k.toLowerCase()] = String(v);
  const req: SeenRequest = { url: String(input), method: init?.method ?? "GET", headers, body: typeof init?.body === "string" ? init.body : undefined };
  seen.push(req);
  const res = responder(req);
  return new Response(JSON.stringify(res.body), { status: res.status, headers: { "Content-Type": "application/json" } });
}) as typeof fetch;

process.env.BROWSER_SERVICE_URL = "https://browser.example.test";
process.env.BROWSER_SERVICE_TOKEN = "test-proof-secret";
delete process.env.STEALTH_WEBHOOK_SECRET;
delete process.env.SUPREMEAI_MASTER_KEY;
delete process.env.API_KEY_SIGNING_SECRET;
delete process.env.BROWSER_TOWER_OWNER;

async function callTool<T>(name: string, args: Record<string, unknown>, ctx?: RequestContext): Promise<T> {
  const server = new McpServer({ name: "browser-test", version: "1.0.0" });
  registerBrowserTools(server);
  const client = new Client({ name: "browser-test-client", version: "1.0.0" });
  const [ct, st] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(st);
    await client.connect(ct);
    const run = () => client.callTool({ name, arguments: args });
    const result = ctx ? await RequestContextStore.run(ctx, run) : await run();
    return result as T;
  } finally {
    try { await client.close(); } catch { /* noop */ }
    try { await server.close(); } catch { /* noop */ }
  }
}

type ToolResult = { isError?: boolean; content?: Array<{ type: string; text?: string }> };
const textOf = (r: ToolResult): string => r.content?.[0]?.text ?? "";

const agentCtx: RequestContext = { role: "agent", authenticated: true } as RequestContext;
const adminCtx: RequestContext = { role: "admin", authenticated: true, isGlobalAdmin: true } as RequestContext;

try {
  // 1) No context → default-deny, fetch untouched.
  seen.length = 0;
  const denied = await callTool<ToolResult>("browser.view", {});
  assert.equal(denied.isError, true);
  assert.ok(textOf(denied).includes("default-deny"), textOf(denied));
  assert.equal(seen.length, 0);

  // 2) Agent + secret → sessions passthrough with verifiable proof headers.
  responder = () => ({ status: 200, body: { sessions: [{ id: "s1", label: "Live" }] } });
  seen.length = 0;
  const viewed = await callTool<ToolResult>("browser.view", {}, agentCtx);
  assert.notEqual(viewed.isError, true);
  assert.ok(textOf(viewed).includes('"s1"'), textOf(viewed));
  assert.equal(seen.length, 1);
  assert.ok(seen[0].url.startsWith("https://browser.example.test/api/browser/automation/sessions"), seen[0].url);
  assert.equal(seen[0].headers["x-supremeai-browser-owner"], "supremeai-tower");
  const proof = seen[0].headers["x-supremeai-browser-owner-proof"];
  assert.match(proof, /^\d+\.[a-f0-9]{64}$/);
  const [ts, sig] = proof.split(".");
  const expected = createHmac("sha256", "test-proof-secret").update(`browser-owner-v1.supremeai-tower.${ts}`).digest("hex");
  assert.equal(sig, expected, "proof must be HMAC of browser-owner-v1.<owner>.<ts>");

  // 3) No secret anywhere → honest disabled, zero fetch calls.
  delete process.env.BROWSER_SERVICE_TOKEN;
  seen.length = 0;
  const disabled = await callTool<ToolResult>("browser.view", {}, agentCtx);
  assert.notEqual(disabled.isError, true);
  assert.ok(textOf(disabled).includes('"disabled": true'), textOf(disabled));
  assert.equal(seen.length, 0, "disabled tool must never call the browser service");

  // 4) browser.action as agent → HITL admin gate refuses before any fetch.
  process.env.BROWSER_SERVICE_TOKEN = "test-proof-secret";
  seen.length = 0;
  const refused = await callTool<ToolResult>("browser.action", { operation: "create", label: "x" }, agentCtx);
  assert.equal(refused.isError, true);
  assert.ok(textOf(refused).includes("admin scope"), textOf(refused));
  assert.equal(seen.length, 0);

  // 5) browser.action as global admin → proxies create, honest 201 passthrough.
  responder = () => ({ status: 201, body: { id: "s9", label: "Tower browser" } });
  seen.length = 0;
  const created = await callTool<ToolResult>("browser.action", { operation: "create" }, adminCtx);
  assert.notEqual(created.isError, true);
  assert.ok(textOf(created).includes('"s9"'), textOf(created));
  assert.equal(seen[0].method, "POST");
  assert.ok(seen[0].url.endsWith("/api/browser/automation/sessions"), seen[0].url);

  // 6) Upstream failure surfaces honestly (503 → isError with detail, no fake success).
  responder = () => ({ status: 503, body: { detail: "Live browser runtime is unavailable or at capacity." } });
  const failed = await callTool<ToolResult>("browser.action", { operation: "create" }, adminCtx);
  assert.equal(failed.isError, true);
  assert.ok(textOf(failed).includes("http_503"), textOf(failed));
} finally {
  globalThis.fetch = realFetch;
  for (const [k, v] of saved) {
    if (v === undefined) delete process.env[k];
    else process.env[k] = v;
  }
}

console.log("browser.view/browser.action (B.1/V.10) tests passed");
