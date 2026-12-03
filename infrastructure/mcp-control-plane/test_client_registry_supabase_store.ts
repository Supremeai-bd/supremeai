/**
 * #1135 ফেজ P1 — SupabaseClientRegistryStore চুক্তি-টেস্ট (offline, fake fetch)।
 *
 * চুক্তি: `mcp_clients` টেবিল client identity/role-এর DB SSOT; hydration
 * fail-closed (unreachable ≠ খালি); upsert on_conflict=id; snake_case রো-ম্যাপ;
 * factory explicit opt-in (`MCP_CLIENT_REGISTRY_BACKEND=supabase`)।
 */
import assert from "node:assert/strict";

process.env.SUPABASE_URL = "https://stub-project.supabase.co";
process.env.SUPABASE_SERVICE_ROLE_KEY = "stub-service-role-key";

const { SupabaseClientRegistryStore, createClientRegistryStore } = await import(
  "./src/policy/client-registry.store.js"
);
const { UpstashClientRegistryStore } = await import("./src/policy/client-registry.store.js");

type FetchCall = { url: string; method: string; headers: Record<string, string>; body?: string };
let calls: FetchCall[] = [];
let getBody: unknown = [];
let getStatus = 200;
let postStatus = 200;  // বাংলা: Node Response 204+body নেয় না — হার্নেস আর্টিফ্যাক্ট এড়াতে 200

const originalFetch = globalThis.fetch;
(globalThis as unknown as { fetch: typeof fetch }).fetch = (async (input: unknown, init?: RequestInit) => {
  const url = String(input);
  const method = (init?.method ?? "GET").toUpperCase();
  calls.push({ url, method, headers: (init?.headers ?? {}) as Record<string, string>, body: init?.body as string | undefined });
  const status = method === "GET" ? getStatus : postStatus;
  const payload = method === "GET" ? JSON.stringify(getBody) : "";
  return new Response(payload, { status, headers: { "content-type": "application/json" } });
}) as typeof fetch;

let passed = 0;
let failed = 0;
function check(name: string, cond: boolean, detail?: unknown): void {
  if (cond) { passed++; console.log(`  ✅ ${name}`); }
  else { failed++; console.error(`  ❌ ${name}${detail !== undefined ? ` — ${JSON.stringify(detail)}` : ""}`); }
}

const SAMPLE_ROWS = [
  {
    id: "cl_1",
    tenant_id: "tenant_default",
    name: "ops-agent",
    provider: "cursor",
    protocol: "streamable-http",
    role: "agent",
    scopes: ["health:read", "github:read"],
    tool_profile: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    expires_at: null,
    last_seen_at: null,
    status: "active",
    suspended_reason: null,
    rotated_at: null,
    token_hash: "abc123",
  },
];

// ১. loadAsync mapping — DB rows → camelCase রেকর্ড
calls = [];
getBody = SAMPLE_ROWS; getStatus = 200;
const store = new SupabaseClientRegistryStore();
const loaded = await store.loadAsync();
check("loadAsync maps snake_case rows to records", loaded.length === 1
  && loaded[0].id === "cl_1"
  && loaded[0].tenantId === "tenant_default"
  && loaded[0].role === "agent"
  && loaded[0].scopes.length === 2
  && loaded[0].tokenHash === "abc123", loaded);
check("GET hits mcp_clients with supabase headers", calls[0].url.endsWith("/rest/v1/mcp_clients?select=*")
  && calls[0].headers.apikey === "stub-service-role-key"
  && String(calls[0].headers.Authorization).startsWith("Bearer "), calls[0]);

// ২. খালি কিন্তু reachable → [] (fresh registry, ভুল নয়)
getBody = [];
const empty = await new SupabaseClientRegistryStore().loadAsync();
check("reachable empty registry → [] (honest fresh)", Array.isArray(empty) && empty.length === 0);

// ৩. fail-closed — unreachable store কখনো খালি দেখায় না (#48 Invariant 5)
getStatus = 500;
let threw: Error | null = null;
try { await new SupabaseClientRegistryStore().loadAsync(); } catch (err) { threw = err as Error; }
check("HTTP 500 → fail-closed throw (never silent-empty)", Boolean(threw) && /Client registry store unverifiable/.test(threw!.message), threw?.message);
getStatus = 200;

// ৪. flushNow — upsert on_conflict=id, merge-duplicates Prefer, snake_case body
calls = [];
const store2 = new SupabaseClientRegistryStore();
store2.save([
  { id: "cl_2", name: "reviewer", provider: "chatgpt", protocol: "sse", role: "viewer",
    scopes: ["health:read"], createdAt: "2026-12-03T00:00:00Z", updatedAt: "2026-12-03T00:00:00Z",
    status: "active", tokenHash: "def456" },
]);
await store2.flushNow();
const post = calls.find((c) => c.method === "POST");
check("flush POSTs mcp_clients?on_conflict=id", Boolean(post) && post!.url.includes("/rest/v1/mcp_clients?on_conflict=id"), post?.url);
check("flush sends merge-duplicates Prefer", String(post?.headers.Prefer ?? "").includes("resolution=merge-duplicates"), post?.headers);
const sentRows = JSON.parse(post!.body ?? "[]") as Record<string, unknown>[];
check("flush body is snake_case rows", sentRows.length === 1
  && sentRows[0].id === "cl_2"
  && sentRows[0].token_hash === "def456"
  && sentRows[0].tool_profile === null
  && Array.isArray(sentRows[0].scopes), sentRows);

// ৫. flush failure → নীরব throw নয়, retry নির্ধারিত (fail-honest + #2588 চুক্তি)
postStatus = 500;
calls = [];
const store3 = new SupabaseClientRegistryStore();
store3.save([{ id: "cl_3", name: "x", provider: "p", protocol: "sse", role: "viewer",
  scopes: [], createdAt: "t", updatedAt: "t", status: "active", tokenHash: "h" }]);
let flushThrew = false;
try { await store3.flushNow(); } catch { flushThrew = true; }
check("flush failure does not throw (retry scheduled, fail-honest)", flushThrew === false);
postStatus = 204;

// ৬. factory — explicit opt-in, default unchanged
const origBackend = process.env.MCP_CLIENT_REGISTRY_BACKEND;
process.env.MCP_CLIENT_REGISTRY_BACKEND = "supabase";
check("factory: backend=supabase → SupabaseClientRegistryStore", (createClientRegistryStore() as { backend: string }).backend === "supabase-mcp-clients");
process.env.MCP_CLIENT_REGISTRY_BACKEND = "upstash";
check("factory: backend=upstash → UpstashClientRegistryStore", (createClientRegistryStore() as { backend: string }).backend === "upstash-chain");
process.env.MCP_CLIENT_REGISTRY_BACKEND = origBackend;
check("factory: unset → default upstash (no silent migration)", (createClientRegistryStore() as { backend: string }).backend === "upstash-chain");
check("factory: filePath → file store (unchanged)", (createClientRegistryStore("/tmp/x.json") as { backend: string }).backend === "file");

(globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
console.log(`\n=== #1135 P1 supabase store: ${passed} passed, ${failed} failed ===`);
process.exit(failed === 0 ? 0 : 1);
