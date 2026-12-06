/**
 * #1694 ধাপ ২ — refreshRegistryFromStore() staleness window + mcp_ clients.
 *
 * Verifies:
 *  - first refresh does a real store read (source "store", mcpClients counted)
 *  - within the 15s staleness window the last verified snapshot is served
 *    (stale: true) WITHOUT re-hitting the store
 *  - past the window a fresh store read happens again
 *  - a failed store read is NOT cached (next call retries)
 *  - local (non-network) stores bypass the window entirely
 *
 * Run: tsx test_registry_refresh_staleness.ts
 */
import assert from "node:assert/strict";
import type { ClientRegistryStore, PersistedClientRecord } from "./src/policy/client-registry.store.js";

const {
  refreshRegistryFromStore,
  REGISTRY_REFRESH_STALENESS_MS,
  __setRegistryStoreForTests,
} = await import("./src/policy/client-registry.js");

let passed = 0;
let failed = 0;
function check(name: string, cond: boolean, detail?: unknown): void {
  if (cond) { passed++; console.log(`  ✅ ${name}`); }
  else { failed++; console.error(`  ❌ ${name}${detail !== undefined ? ` — ${JSON.stringify(detail)}` : ""}`); }
}

// ── controllable clock (advance time without real waiting) ──────────────────
const RealDate = Date;
const realNow = Date.now;
let fakeNow = realNow.call(Date);
const fakeDate = {
  now: () => fakeNow,
  parse: Date.parse,
  toISOString: (d: Date) => d.toISOString(),
};
// @ts-expect-error test-only clock override
globalThis.Date = fakeDate;

// ── fake network-backed store ────────────────────────────────────────────────
let storeCalls = 0;
let storeFail = false;
let storeRecords: PersistedClientRecord[] = [
  { id: "cl_mcp_1", name: "mcp-a", provider: "mcp-tower", protocol: "mcp", role: "agent", scopes: ["tools:execute"], createdAt: "2026-12-05T00:00:00.000Z", updatedAt: "2026-12-05T00:00:00.000Z", status: "active", tokenHash: "h1" },
  { id: "cl_mcp_2", name: "mcp-b", provider: "mcp-tower", protocol: "mcp", role: "viewer", scopes: ["health:read"], createdAt: "2026-12-05T00:00:00.000Z", updatedAt: "2026-12-05T00:00:00.000Z", status: "active", tokenHash: "h2" },
  { id: "cl_other", name: "web", provider: "web", protocol: "http", role: "viewer", scopes: ["health:read"], createdAt: "2026-12-05T00:00:00.000Z", updatedAt: "2026-12-05T00:00:00.000Z", status: "active", tokenHash: "h3" },
];
const fakeStore: ClientRegistryStore = {
  backend: "fake-network",
  load: () => storeRecords,
  save: () => { /* no-op for read tests */ },
  loadAsync: async () => {
    storeCalls += 1;
    if (storeFail) throw new Error("store unreachable");
    return storeRecords;
  },
};
__setRegistryStoreForTests(fakeStore);

// ── tests ──────────────────────────────────────────────────────────────────
console.log("#1694 ধাপ ২ — refresh staleness window + mcp_ clients");

fakeNow = realNow.call(Date);
storeCalls = 0;
const r1 = await refreshRegistryFromStore();
check("first refresh reads the store (source store)", r1.source === "store", r1);
check("first refresh succeeds", r1.ok === true, r1);
check("first refresh counts all records", r1.clients === 3, r1);
check("first refresh counts mcp_ clients only", r1.mcpClients === 2, r1);
check("first refresh is not stale", r1.stale === undefined, r1);
check("store was hit exactly once", storeCalls === 1, storeCalls);

// within the 15s window — serve cached, no store hit
storeCalls = 0;
const r2 = await refreshRegistryFromStore();
check("within-window refresh is stale", r2.stale === true, r2);
check("within-window refresh does not hit store", storeCalls === 0, storeCalls);
check("within-window refresh still ok", r2.ok === true, r2);
check("within-window refresh keeps mcpClients count", r2.mcpClients === 2, r2);

// advance past the window — fresh read happens again
fakeNow += REGISTRY_REFRESH_STALENESS_MS + 1;
storeCalls = 0;
const r3 = await refreshRegistryFromStore();
check("past-window refresh re-reads store", storeCalls === 1, storeCalls);
check("past-window refresh is not stale", r3.stale === undefined, r3);
check("past-window refresh succeeds", r3.ok === true, r3);

// failed read must NOT be cached — next call retries
fakeNow += REGISTRY_REFRESH_STALENESS_MS + 1;
storeFail = true;
storeCalls = 0;
const r4 = await refreshRegistryFromStore();
check("failed store read returns ok=false", r4.ok === false, r4);
check("failed read error surfaced", typeof r4.error === "string" && r4.error.length > 0, r4);
check("failed read hit the store", storeCalls === 1, storeCalls);

// clear failure, advance past window — must retry (not served from a cached success)
storeFail = false;
fakeNow += REGISTRY_REFRESH_STALENESS_MS + 1;
storeCalls = 0;
const r5 = await refreshRegistryFromStore();
check("retry after failure succeeds", r5.ok === true, r5);
check("retry actually hit the store", storeCalls === 1, storeCalls);

// ── local (non-network) store bypasses the window ────────────────────────────
const localStore: ClientRegistryStore = { backend: "memory", load: () => [], save: () => {} };
__setRegistryStoreForTests(localStore);
storeCalls = 0;
const r6 = await refreshRegistryFromStore();
check("local store returns source local", r6.source === "local", r6);
check("local store succeeds", r6.ok === true, r6);

// ── restore real clock + exit code ──────────────────────────────────────────
globalThis.Date = RealDate;
console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
console.log("refresh staleness contract tests passed");
