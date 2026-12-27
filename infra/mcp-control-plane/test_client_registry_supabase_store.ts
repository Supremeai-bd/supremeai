/**
 * #1135 ফেজ P1 — SupabaseClientRegistryStore চুক্তি-টেস্ট (offline, fake fetch)।
 *
 * চুক্তি: `mcp_clients` টেবিল client identity/role-এর DB SSOT; hydration
 * fail-closed (unreachable ≠ খালি); upsert on_conflict=id; snake_case রো-ম্যাপ;
 * factory explicit opt-in (`MCP_CLIENT_REGISTRY_BACKEND=supabase`)।
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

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
const { withMockFetch, jsonResponse } = await import("./test_integration_harness.js");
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
check("GET hits mcp_clients with supabase headers", calls[0].url.endsWith("/rest/v1/mcp_clients?select=*&order=id.asc")
  && calls[0].headers.Range === "0-999"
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

// বাংলা মন্তব্য (#1328): সুখের-পথ ছাড়াও auth-store durability regressions বাস্তবে ধরি।
async function withClock(run: (pending: Map<object, { delay: number; callback: () => void }>) => Promise<void>) {
  const savedSet = globalThis.setTimeout;
  const savedClear = globalThis.clearTimeout;
  const pending = new Map<object, { delay: number; callback: () => void }>();
  globalThis.setTimeout = ((callback: () => void, delay: number) => {
    const handle = { unref() { return handle; } };
    pending.set(handle, { delay, callback });
    return handle;
  }) as unknown as typeof setTimeout;
  globalThis.clearTimeout = ((handle: object) => { pending.delete(handle); }) as unknown as typeof clearTimeout;
  try { await run(pending); } finally {
    globalThis.setTimeout = savedSet;
    globalThis.clearTimeout = savedClear;
  }
}
const fixture = { id: "cl_safety", name: "fixture", provider: "p", protocol: "sse", role: "agent", scopes: ["read"], createdAt: "t", updatedAt: "t", status: "active", tokenHash: "fixture-hash" };
const regressions: Array<[string, () => Promise<void>]> = [
  ["server-capped auth registry pages are read completely", async () => {
    const ranges: string[] = [];
    await withMockFetch(async (input, init) => {
      // বাংলা (2026-12-27): hydration-এর পর role_scopes prime fetch-ও একই mock
      // দিয়ে যায় — ওই অনুরোধ আলাদা উত্তর পায়, pagination ranges-এ গণা হয় না।
      if (String(input).includes("role_scopes")) {
        return new Response(JSON.stringify([{ role: "agent", scopes: ["read"] }]), { status: 200, headers: { "content-type": "application/json" } });
      }
      const range = new Headers(init?.headers).get("range")!;
      ranges.push(range);
      const row = { ...SAMPLE_ROWS[0], id: ranges.length === 1 ? "cl_1" : "cl_2" };
      return new Response(JSON.stringify([row]), { status: 206, headers: { "content-type": "application/json", "content-range": ranges.length === 1 ? "0-0/2" : "1-1/2" } });
    }, async () => {
      const s = new SupabaseClientRegistryStore();
      assert.deepEqual((await s.loadAsync()).map((r) => r.id), ["cl_1", "cl_2"]);
      assert.deepEqual(ranges, ["0-999", "1-1000"]);
    });
  }],
  ["incomplete later page cannot replace the last complete snapshot", async () => {
    const s = new SupabaseClientRegistryStore();
    await withMockFetch(async () => jsonResponse(SAMPLE_ROWS, 200), async () => { await s.loadAsync(); });
    let reads = 0;
    await withMockFetch(async () => {
      reads++;
      if (reads > 1) return new Response("unavailable", { status: 503 });
      return new Response(JSON.stringify([{ ...SAMPLE_ROWS[0], id: "cl_other" }]), { status: 206, headers: { "content-type": "application/json", "content-range": "0-0/2" } });
    }, async () => {
      await assert.rejects(() => s.loadAsync(), /Client registry store unverifiable/);
      assert.deepEqual(s.load().map((r) => r.id), ["cl_1"], "partial hydration must be atomic");
    });
  }],
  ["volatile saves cannot postpone an already due stable flush", async () => {
    await withClock(async (pending) => {
      const s = new SupabaseClientRegistryStore();
      s.save([fixture]);
      s.save([{ ...fixture, lastSeenAt: "later" }]);
      assert.equal(Math.min(...[...pending.values()].map((t) => t.delay)), 5000);
    });
  }],
  ["last queued failure retains retry after an earlier successful flush", async () => {
    await withClock(async (pending) => {
      let firstReply!: (r: Response) => void;
      let posts = 0;
      await withMockFetch(async () => {
        posts++;
        if (posts === 1) return new Promise<Response>((resolve) => { firstReply = resolve; });
        return new Response("unavailable", { status: 503 });
      }, async () => {
        const s = new SupabaseClientRegistryStore();
        s.save([fixture]);
        const first = s.flushNow();
        s.save([{ ...fixture, role: "viewer" }]);
        await s.flushNow();
        firstReply(new Response(null, { status: 204 }));
        await first;
        assert.equal(posts, 2);
        assert.ok([...pending.values()].some((t) => t.delay >= 30000 && t.delay < 300000), "latest failed write must retain a retry");
      });
    });
  }],
  ["deleted active clients stay deleted across fresh store hydration", async () => {
    const rows = new Map(SAMPLE_ROWS.map((r) => [r.id, structuredClone(r)]));
    await withMockFetch(async (input, init) => {
      const url = new URL(String(input));
      assert.equal(url.pathname, "/rest/v1/mcp_clients");
      const method = init?.method || "GET";
      if (method === "POST") for (const r of JSON.parse(String(init?.body))) rows.set(r.id, r);
      if (method === "DELETE") {
        assert.equal(url.searchParams.get("id"), 'in.("cl_1")');
        rows.delete("cl_1");
      }
      return method === "GET" ? jsonResponse([...rows.values()], 200) : new Response(null, { status: 204 });
    }, async () => {
      const s = new SupabaseClientRegistryStore();
      await s.loadAsync();
      s.save([]);
      await s.flushNow();
      assert.deepEqual(await new SupabaseClientRegistryStore().loadAsync(), [], "omitted active credential must not resurrect on restart");
    });
  }],
  ["owner hand-inserted rows (NULL provider/protocol/token_hash) stay USABLE", async () => {
    // Owner directive 2026-12-11: a row containing only name + role must work.
    // Before this guard ONE such row rejected the whole table, so every real
    // name became "unknown" and name-only auth stopped for everybody.
    const handRow = {
      id: "client_hand", tenant_id: null, name: "hand-inserted", role: "agent", status: "active",
      created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-02T00:00:00Z",
    };
    await withMockFetch(async () => jsonResponse([SAMPLE_ROWS[0], handRow], 200), async () => {
      const loaded = await new SupabaseClientRegistryStore().loadAsync();
      assert.deepEqual(loaded.map((record) => record.name), ["ops-agent", "hand-inserted"], "the good row must survive");
      const hand = loaded.find((record) => record.name === "hand-inserted")!;
      assert.equal(hand.role, "agent");
      assert.equal(hand.status, "active", "an owner row is not silently demoted");
      assert.deepEqual(hand.scopes, [], "empty scopes stay empty (role defaults apply at auth time)");
      assert.ok(hand.tokenHash.length > 0, "a per-row placeholder hash is generated");
    });
  }],
  ["an unrecognised role is QUARANTINED (pending), never coerced upward", async () => {
    const typo = { ...SAMPLE_ROWS[0], id: "cl_typo", name: "typo-role", role: "aget" };
    await withMockFetch(async () => jsonResponse([typo], 200), async () => {
      const loaded = await new SupabaseClientRegistryStore().loadAsync();
      assert.equal(loaded[0].status, "pending", "typo'd role => row visible but unusable");
      assert.notEqual(loaded[0].role, "admin");
    });
  }],
  ["rows without an addressable id/name are dropped, the rest still hydrate", async () => {
    const noName = { ...SAMPLE_ROWS[0], id: "cl_noname", name: "   " };
    await withMockFetch(async () => jsonResponse([noName, SAMPLE_ROWS[0]], 200), async () => {
      const loaded = await new SupabaseClientRegistryStore().loadAsync();
      assert.deepEqual(loaded.map((record) => record.id), [SAMPLE_ROWS[0].id]);
    });
  }],
  ["malformed auth rows fail closed rather than silently coerce", async () => {
    // Owner audit 2026-12-11: the boundary moved for the OWNER-INSERTION case
    // (missing/null columns are tolerated now), but malformed TYPES still reject
    // the table: identity must be a string, scopes must be string[], role/status
    // must not be objects. Unknown-but-typed role values are quarantined instead.
    // Only a TYPE that would change authority/scope semantics rejects the table.
    await withMockFetch(async () => jsonResponse([{ ...SAMPLE_ROWS[0], scopes: [42] }], 200), async () => {
      await assert.rejects(() => new SupabaseClientRegistryStore().loadAsync(), /Client registry store unverifiable/);
    });
    // A non-string id/name is unaddressable → dropped (cannot be authenticated).
    await withMockFetch(async () => jsonResponse([{ ...SAMPLE_ROWS[0], id: 42 }], 200), async () => {
      assert.deepEqual(await new SupabaseClientRegistryStore().loadAsync(), []);
    });
    // A non-string / typo'd role or status is QUARANTINED as pending — never
    // coerced into a privileged role (that is the coercion this guard forbids).
    for (const patch of [{ role: { admin: true } }, { role: "aget" }, { status: { active: true } }]) {
      await withMockFetch(async () => jsonResponse([{ ...SAMPLE_ROWS[0], ...patch }], 200), async () => {
        const loaded = await new SupabaseClientRegistryStore().loadAsync();
        assert.equal(loaded[0].status, "pending");
        assert.notEqual(loaded[0].role, "admin");
      });
    }
  }],
];
for (const [name, run] of regressions) {
  try { await run(); check(name, true); } catch (error) { check(name, false, String(error)); }
}

// বাংলা (#1135): fresh CREATE যথেষ্ট নয় — পুরোনো registry-ও নিরাপদে reconcile হবে।
const ddl = readFileSync(new URL("../../apps/core/database/supabase/mcp_clients_registry.sql", import.meta.url), "utf8")
  .replace(/--[^\n]*/g, "");
check("registry migration is atomic", /^\s*BEGIN;/i.test(ddl) && /COMMIT;\s*$/i.test(ddl));
for (const [column, type] of [["tool_profile", "TEXT"], ["suspended_reason", "TEXT"], ["rotated_at", "TIMESTAMPTZ"]]) {
  check(`existing registry adds ${column} idempotently`, new RegExp(`ADD COLUMN IF NOT EXISTS ${column}\\s+${type}`, "i").test(ddl));
}
for (const column of ["role", "status"]) {
  check(`existing registry gets validated ${column} constraint`,
    ddl.includes(`ADD CONSTRAINT mcp_clients_${column}_check`) && ddl.includes(`VALIDATE CONSTRAINT mcp_clients_${column}_check`));
}
check("registry public roles lose table-level privileges including TRUNCATE",
  /REVOKE ALL PRIVILEGES ON TABLE public\.mcp_clients FROM PUBLIC, anon, authenticated/i.test(ddl));
check("only service role receives registry DML", /GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public\.mcp_clients TO service_role/i.test(ddl));
check("reconciliation does not rewrite or delete existing identities", !/\b(?:DELETE FROM|TRUNCATE|UPDATE public\.mcp_clients|DROP TABLE)\b/i.test(ddl));

(globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
console.log(`\n=== #1135 P1 supabase store: ${passed} passed, ${failed} failed ===`);
process.exit(failed === 0 ? 0 : 1);
