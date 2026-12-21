import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { recordLearning, recallLearnings, learningStats, evaluateLearning } from "./src/learning/learning_gate.js";
import { savePlan, getPlan, listPlans, updatePlanStatus } from "./src/planning/plan_store.js";
import type { ExecutionPlan } from "./src/planning/planner.js";
import { createCustomPlan } from "./src/planning/planner.js";

// বাংলা মন্তব্য (#1182): এই স্ট্যাটিক গার্ড নিজেই রিগ্রেশন পিন করে — ফাইলটি আর
// কখনো লোকাল ফাইলসিস্টেমে ফিরে যাবে না এই নিশ্চয়তা কোড-লেভেলে বেঁধে রাখা,
// কোনো রানটাইম বিহেভিয়ার-চেকের উপর নির্ভর না করে।
{
  const __dirname = path.dirname(fileURLToPath(import.meta.url));
  const src = fs.readFileSync(path.join(__dirname, "src/learning/learning_gate.ts"), "utf-8");
  assert.ok(!/writeFileSync|readFileSync|STORE_PATH/.test(src), "learning_gate.ts must not read/write a local file — that was the root cause of #1182 (data wiped on every Render redeploy/scale-to-zero)");
}

// বাংলা মন্তব্য (#1182): learning_gate.ts এখন Supabase REST-এ লেখে (আগের লোকাল
// JSON ফাইল Render free-tier-এ প্রতি redeploy/scale-to-zero-তে মুছে যেত —
// memory_learning_stats চিরকাল শূন্য থাকার আসল কারণ)। এই টেস্ট একটি ছোট
// in-memory টেবিল দিয়ে PostgREST-এর আচরণ অনুকরণ করে (tier/status ফিল্টার,
// order, limit, POST insert) — আসল প্রোডাকশন কোড-পাথ পরীক্ষা করে, বাইপাস নয়।
interface Row {
  id: string;
  tier: string;
  fact: string;
  evidence: Record<string, unknown>;
  status: string;
  verified_by: string | null;
  contradiction_with: string | null;
  created_at: string;
  promoted_at: string | null;
}

const table: Row[] = [];
const plans = new Map<string, ExecutionPlan>();
let nextId = 1;

process.env.SUPABASE_URL = "https://supabase.example.invalid";
process.env.SUPABASE_SERVICE_ROLE_KEY = "test-service-role-key";

const originalFetch = globalThis.fetch;
(globalThis as unknown as { fetch: typeof fetch }).fetch = (async (input: unknown, init?: RequestInit) => {
  const url = new URL(String(input));
  // বাংলা মন্তব্য: async plan store-এর পৃথক table-ও আসল HTTP boundary দিয়ে পরীক্ষা করি।
  if (url.pathname === "/rest/v1/tower_execution_plans") {
    const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    if (init?.method === "POST") {
      const rows = JSON.parse(String(init.body)) as { plan_id: string; plan: ExecutionPlan }[];
      for (const row of rows) plans.set(row.plan_id, structuredClone(row.plan));
      return reply(rows, 201);
    }
    const id = url.searchParams.get("plan_id")?.replace(/^eq\./, "");
    if (init?.method === "PATCH") {
      assert.ok(id && plans.has(id), "update must target an already persisted plan");
      const row = JSON.parse(String(init.body)) as { plan: ExecutionPlan };
      plans.set(id, structuredClone(row.plan));
    }
    const rows = [...plans].filter(([key]) => !id || key === id).map(([plan_id, plan]) => ({ plan_id, plan }));
    return reply(rows.slice(0, Number(url.searchParams.get("limit") || 100)));
  }
  assert.equal(url.pathname, "/rest/v1/tower_agent_learnings", "learning_gate must only touch its own table");

  if (init?.method === "POST") {
    const body = JSON.parse(String(init.body ?? "{}")) as Partial<Row>;
    const row: Row = {
      id: body.id ?? `learn-test-${nextId++}`,
      tier: body.tier as string,
      fact: body.fact as string,
      evidence: body.evidence ?? {},
      status: body.status as string,
      verified_by: body.verified_by ?? null,
      contradiction_with: body.contradiction_with ?? null,
      created_at: new Date().toISOString(),
      promoted_at: body.promoted_at ?? null,
    };
    table.push(row);
    return new Response(JSON.stringify([row]), { status: 201, headers: { "content-type": "application/json" } });
  }

  // GET — apply the same filter grammar learning_gate.ts generates.
  const params = url.searchParams;
  let rows = table.slice();
  const tierEq = params.get("tier");
  if (tierEq?.startsWith("eq.")) rows = rows.filter((r) => r.tier === tierEq.slice(3));
  const statusEq = params.get("status");
  if (statusEq?.startsWith("eq.")) rows = rows.filter((r) => r.status === statusEq.slice(3));
  if (params.get("order") === "created_at.desc") {
    rows = rows.slice().sort((a, b) => b.created_at.localeCompare(a.created_at));
  }
  const limit = params.get("limit");
  if (limit) rows = rows.slice(0, Number(limit));
  return new Response(JSON.stringify(rows), { status: 200, headers: { "content-type": "application/json" } });
}) as typeof fetch;

async function runTests() {
  console.log("Running Phase 4 & Phase 6 Learning Gate, Plan Store, & Safe Remediation tests...");

  // 1. Learning Gate Quality Progression
  // a) No verifier -> candidate
  const candidate = await recordLearning({
    tier: "semantic",
    fact: "Supabase primary database holds system audit logs and tasks",
    evidence: { probe: "openapi" },
  });
  assert.equal(candidate.status, "candidate");
  assert.equal(candidate.verifiedBy, null);

  // b) Supplied verifier -> trusted
  const trusted = await recordLearning({
    tier: "procedural",
    fact: "To remediate commit mismatch, trigger render deployment and verify runtime release endpoint",
    evidence: { planId: "plan-123" },
    verifiedBy: "system.verify",
  });
  assert.equal(trusted.status, "trusted");
  assert.equal(trusted.verifiedBy, "system.verify");
  assert.ok(trusted.promotedAt);

  // c) Direct Contradiction -> quarantined
  // Existing trusted fact: "To remediate commit mismatch, trigger render deployment and verify runtime release endpoint"
  // Contradicting candidate: "never trigger render deployment to remediate commit mismatch"
  const contradictionEval = await evaluateLearning({
    tier: "procedural",
    fact: "never trigger render deployment to remediate commit mismatch and verify",
    evidence: {},
    verifiedBy: "human-admin",
  });
  assert.equal(contradictionEval.status, "quarantined");
  assert.ok(contradictionEval.contradictionWith);

  // d) 3-Tier Recall
  const semanticRecall = await recallLearnings({ tier: "semantic" });
  assert.ok(semanticRecall.length > 0);

  const stats = await learningStats();
  assert.ok(stats.total >= 2);
  assert.ok(stats.byTier.semantic >= 1);
  assert.ok(stats.byTier.procedural >= 1);

  // e) #1182: the store must be the REST table, not process memory — a second
  // "process" (a fresh require of the module with a cold cache, here simulated
  // by recalling straight from the mocked table rather than any local var)
  // must still see what the first write produced. The mock's `table` array
  // stands in for Postgres; recall/stats above already round-tripped through
  // HTTP, not an in-memory shortcut, which is the property this guards.
  assert.equal(table.length, stats.total, "every record observed by the API must exist in the backing table, not a local cache");

  // 2. Durable Plan Store State
  const plan = createCustomPlan("Test plan store persistence", "api", [
    { id: "s1", title: "Step 1", tool: "system.diagnose" },
  ]);
  await savePlan(plan);

  const fetched = await getPlan(plan.planId);
  assert.ok(fetched);
  assert.equal(fetched?.planId, plan.planId);
  assert.equal(fetched?.status, "draft");

  await updatePlanStatus(plan.planId, "completed");
  const updated = await getPlan(plan.planId);
  assert.equal(updated?.status, "completed");
  assert.equal(plans.get(plan.planId)?.status, "completed", "completed state must be written to the backing table");

  const recentPlans = await listPlans(5);
  assert.ok(recentPlans.length > 0);
  assert.ok(recentPlans.some((p) => p.planId === plan.planId));

  console.log("Phase 4 & Phase 6 contract tests passed successfully!");
}

runTests()
  .catch((err) => {
    console.error("Test failed:", err);
    process.exit(1);
  })
  .finally(() => {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  });
