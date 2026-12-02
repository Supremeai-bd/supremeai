import assert from "node:assert/strict";
import fs from "node:fs";
import { recordLearning } from "./src/learning/learning_gate.js";
import { savePlan, getPlan, listPlans, updatePlanStatus } from "./src/planning/plan_store.js";
import type { ExecutionPlan } from "./src/planning/planner.js";

// Exercise the real learning-store persistence path with a simulated unwritable
// destination. No fixture is written and no actual store is touched.
const originalRead = fs.readFileSync;
const originalMkdir = fs.mkdirSync;
try {
  fs.readFileSync = (() => { const e = new Error("fixture") as NodeJS.ErrnoException; e.code = "ENOENT"; throw e; }) as typeof fs.readFileSync;
  fs.mkdirSync = (() => { throw new Error("private fixture"); }) as typeof fs.mkdirSync;
  assert.throws(() => recordLearning({ tier: "semantic", fact: "fixture" }), /^Error: Learning store write failed$/);
  fs.readFileSync = (() => "not json") as typeof fs.readFileSync;
  assert.throws(() => recordLearning({ tier: "semantic", fact: "fixture" }), /^Error: Learning store unavailable or invalid$/);
} finally {
  fs.readFileSync = originalRead;
  fs.mkdirSync = originalMkdir;
}

// plan_store.ts (#1256) persists to Supabase over PostgREST, not a local file
// (same architectural fix as #1182/#1255 for the learning store). Prove the
// fail-closed contract offline by stubbing globalThis.fetch — no network,
// no credentials.
const fixturePlan: ExecutionPlan = {
  planId: "fixture-plan",
  goal: "fixture",
  intent: "custom",
  status: "draft",
  createdAt: new Date().toISOString(),
  executionWaves: [],
  steps: [],
};

async function withMockSupabaseFetch(
  mockFetch: typeof fetch,
  run: () => Promise<void>,
): Promise<void> {
  const originalFetch = globalThis.fetch;
  const savedUrl = process.env.SUPABASE_URL;
  const savedKey = process.env.SUPABASE_SERVICE_ROLE_KEY;
  process.env.SUPABASE_URL = "https://supabase.example.invalid";
  process.env.SUPABASE_SERVICE_ROLE_KEY = "k-fixture";
  globalThis.fetch = mockFetch;
  try {
    await run();
  } finally {
    globalThis.fetch = originalFetch;
    if (savedUrl === undefined) delete process.env.SUPABASE_URL;
    else process.env.SUPABASE_URL = savedUrl;
    if (savedKey === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
    else process.env.SUPABASE_SERVICE_ROLE_KEY = savedKey;
  }
}

async function assertRejects(fn: () => Promise<unknown>, pattern: RegExp): Promise<void> {
  let threw = false;
  try {
    await fn();
  } catch (err) {
    threw = true;
    assert.match((err as Error).message, pattern);
  }
  assert.ok(threw, `expected rejection matching ${pattern}`);
}

async function runPlanStoreFailClosedTests(): Promise<void> {
  // Network failure -> fetchRows/httpRequest reports not-ok -> fail closed.
  await withMockSupabaseFetch(
    async () => { throw new Error("network down"); },
    async () => {
      await assertRejects(() => getPlan("fixture-plan"), /Plan store unavailable or invalid/);
      await assertRejects(() => listPlans(10), /Plan store unavailable or invalid/);
      await assertRejects(() => savePlan(fixturePlan), /Plan store write failed/);
      await assertRejects(() => updatePlanStatus("fixture-plan", "approved"), /Plan store unavailable or invalid/);
    },
  );

  // Non-2xx HTTP response -> fail closed, never an empty success.
  await withMockSupabaseFetch(
    async () => new Response(JSON.stringify({ message: "relation does not exist" }), { status: 404, headers: { "content-type": "application/json" } }),
    async () => {
      await assertRejects(() => getPlan("fixture-plan"), /Plan store unavailable or invalid/);
      await assertRejects(() => listPlans(10), /Plan store unavailable or invalid/);
    },
  );

  // Malformed (non-array) body on a 200 -> must not be treated as an empty success.
  await withMockSupabaseFetch(
    async () => new Response(JSON.stringify({ not: "an array" }), { status: 200, headers: { "content-type": "application/json" } }),
    async () => {
      await assertRejects(() => getPlan("fixture-plan"), /Plan store unavailable or invalid/);
    },
  );

  // Upsert returns ok but an empty representation -> write must be reported as failed
  // (an empty array is only a legitimate "not found" for a GET, never for a write
  // that asked for `return=representation`).
  await withMockSupabaseFetch(
    async () => new Response(JSON.stringify([]), { status: 201, headers: { "content-type": "application/json" } }),
    async () => {
      await assertRejects(() => savePlan(fixturePlan), /Plan store write failed/);
      // The read inside updatePlanStatus sees a legitimate empty result set
      // (not found), so it resolves null rather than throwing.
      assert.equal(await updatePlanStatus("fixture-plan", "approved"), null);
    },
  );

  // Happy path sanity check: a real round trip through the mocked PostgREST
  // table must actually return the plan, proving the store is read/write
  // wired end to end (not just fail-closed on errors).
  const table = new Map<string, ExecutionPlan>();
  await withMockSupabaseFetch(
    async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "POST") {
        const body = JSON.parse(String(init?.body)) as Array<{ plan_id: string; plan: ExecutionPlan }>;
        for (const row of body) table.set(row.plan_id, row.plan);
        return new Response(JSON.stringify(body.map((r) => ({ plan_id: r.plan_id, plan: table.get(r.plan_id) }))), { status: 201, headers: { "content-type": "application/json" } });
      }
      if (method === "PATCH") {
        const body = JSON.parse(String(init?.body)) as { status: ExecutionPlan["status"]; plan: ExecutionPlan };
        const idMatch = /plan_id=eq\.([^&]+)/.exec(url);
        const id = idMatch ? decodeURIComponent(idMatch[1]) : "";
        table.set(id, body.plan);
        return new Response(JSON.stringify([{ plan_id: id, plan: table.get(id) }]), { status: 200, headers: { "content-type": "application/json" } });
      }
      const idMatch = /plan_id=eq\.([^&]+)/.exec(url);
      if (idMatch) {
        const id = decodeURIComponent(idMatch[1]);
        const plan = table.get(id);
        return new Response(JSON.stringify(plan ? [{ plan_id: id, plan }] : []), { status: 200, headers: { "content-type": "application/json" } });
      }
      const all = [...table.entries()].map(([plan_id, plan]) => ({ plan_id, plan }));
      return new Response(JSON.stringify(all), { status: 200, headers: { "content-type": "application/json" } });
    },
    async () => {
      await savePlan(fixturePlan);
      const fetched = await getPlan("fixture-plan");
      assert.equal(fetched?.planId, "fixture-plan");
      const listed = await listPlans(10);
      assert.equal(listed.length, 1);
      const updated = await updatePlanStatus("fixture-plan", "approved");
      assert.equal(updated?.status, "approved");
      const refetched = await getPlan("fixture-plan");
      assert.equal(refetched?.status, "approved", "a status update must survive a fresh read, not just the in-memory return value");
    },
  );
}

await runPlanStoreFailClosedTests();

// Static guard: plan_store.ts must never read/write a local file again.
{
  const src = fs.readFileSync(new URL("./src/planning/plan_store.ts", import.meta.url), "utf-8");
  assert.ok(
    !/writeFileSync|readFileSync|STORE_PATH/.test(src),
    "plan_store.ts must not read/write a local file (ephemeral Render filesystem, #1256)",
  );
}

console.log("Plan store fail-closed checks passed");
