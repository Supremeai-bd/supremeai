import assert from "node:assert/strict";
import { probeSupabaseRest, evaluateDeepHealthRollup } from "./src/tools/deep.health.tools.js";
import { getHealth as getSupabaseAdapterHealth } from "./src/adapters/supabase/index.js";
import { upstashRestUrl, mapConcurrentSettled } from "./src/tools/system.tools.js";
import { getAccountsForRole, getHealthCheckAccountsForRole } from "./src/registry/account.registry.js";

// ── 1. upstashRestUrl password token extraction test ──
const tcpUrlWithPassword = "rediss://default:superSecretToken99@us1-test-redis.upstash.io:6379";
const parsedTcp = upstashRestUrl(tcpUrlWithPassword);
assert.ok(parsedTcp, "parsedTcp must not be null");
assert.equal(parsedTcp.url, "https://us1-test-redis.upstash.io/ping");
assert.equal(parsedTcp.token, "superSecretToken99", "Token must be extracted from password, not username 'default'");

// ── 2. upstashRestUrl https REST URL test (auto-rotated accounts) ──
const restUrl = "https://us1-test-redis.upstash.io";
const parsedRest = upstashRestUrl(restUrl);
assert.ok(parsedRest, "parsedRest must not be null");
assert.equal(parsedRest.url, "https://us1-test-redis.upstash.io/ping");
assert.equal(parsedRest.token, undefined, "REST URL has no embedded token — caller falls back to apiKeyRef");

// ── 3. Retired Render CI Runner is absent from operational & health registries ──
const operationalAccounts = getAccountsForRole("admin");
const healthAccounts = getHealthCheckAccountsForRole("admin");
assert.ok(!operationalAccounts.some((account) => account.id === "render-ci-runner"), "retired CI runner must be removed from operational tools");
assert.ok(!healthAccounts.some((account) => account.id === "render-ci-runner"), "retired CI runner must be absent from system.health");
// বাংলা মন্তব্য (#3147): 1:1 দৈর্ঘ্যের বদলে প্রকৃত invariant — health ⊆ operational +
// নির্দিষ্ট ৪টি known health-excluded অ্যাকাউন্ট (uptimerobot/hf/qdrant/db-backup
// healthCheck:false)। নতুন divergence বা ভুল exclusion দুটোই ধরা পড়বে।
{
  const opIds = new Set(operationalAccounts.map((a) => a.id));
  const healthIds = new Set(healthAccounts.map((a) => a.id));
  assert.ok([...healthIds].every((id) => opIds.has(id)), "health accounts ⊆ operational accounts");
  const excluded = [...opIds].filter((id) => !healthIds.has(id)).sort();
  assert.deepEqual(excluded, ["encrypted-db-backup", "huggingface-primary", "qdrant-primary", "uptimerobot-primary"]);
}

// ── 4. mapConcurrentSettled concurrency bound test ──
let activeConcurrent = 0;
let peakConcurrent = 0;
const totalTasks = 20;
const concurrencyLimit = 5;

const tasks = Array.from({ length: totalTasks }, (_, i) => i);
const results = await mapConcurrentSettled(tasks, concurrencyLimit, async (id) => {
  activeConcurrent++;
  if (activeConcurrent > peakConcurrent) {
    peakConcurrent = activeConcurrent;
  }
  // Simulate network latency
  await new Promise((resolve) => setTimeout(resolve, 20));
  activeConcurrent--;
  if (id === 13) throw new Error("task 13 simulated error");
  return `result-${id}`;
});

assert.equal(results.length, totalTasks, "Must return results for all tasks");
assert.ok(peakConcurrent <= concurrencyLimit, `Peak concurrency (${peakConcurrent}) must not exceed limit (${concurrencyLimit})`);

const fulfilled = results.filter((r) => r.status === "fulfilled");
const rejected = results.filter((r) => r.status === "rejected");
assert.equal(fulfilled.length, totalTasks - 1);
assert.equal(rejected.length, 1);

// বাংলা মন্তব্য: বাস্তব প্রোবটি mocked HTTP response পায়; কোনো লাইভ credential লাগে না।
const originalFetch = globalThis.fetch;
try {
  for (const [code, expected] of [
    [200, "healthy"], [204, "healthy"], [401, "unauthenticated"],
    [403, "unauthenticated"], [404, "misconfigured"], [429, "unknown"],
    [500, "unhealthy"], [503, "unhealthy"],
  ] as const) {
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "https://supabase.example.invalid/rest/v1/");
      assert.equal((init?.headers as Record<string, string>).apikey, "test-key");
      return new Response(code === 204 ? null : "{}", { status: code });
    };
    const probe = await probeSupabaseRest("https://supabase.example.invalid/", "test-key");
    assert.equal(probe.status, expected, `HTTP ${code} must be ${expected}`);
    assert.equal(probe.httpStatus, code);
    if (code !== 200 && code !== 204) assert.notEqual(probe.status, "healthy");
  }
  const unconfigured = await probeSupabaseRest("", "");
  assert.equal(unconfigured.status, "unconfigured");
  globalThis.fetch = async () => { throw new Error("offline"); };
  const unreachable = await probeSupabaseRest("https://supabase.example.invalid", "test-key");
  assert.equal(unreachable.status, "unreachable");

  // ── 6. #1032: PGRST126 রুট মেটাডেটা ডিজেবল থাকলে `_health_check` ফলব্যাক দিয়ে healthy সনাক্তকরণ ──
  const prevUrl = process.env.SUPABASE_URL;
  const prevKey = process.env.SUPABASE_ANON_KEY;
  process.env.SUPABASE_URL = "https://supabase.example.invalid";
  process.env.SUPABASE_ANON_KEY = "k-1";
  try {
    globalThis.fetch = async (input) => {
      const urlStr = String(input);
      if (urlStr.endsWith("/rest/v1/")) {
        return new Response(
          JSON.stringify({ code: "PGRST126", message: "Root endpoint metadata is disabled" }),
          { status: 404, headers: { "content-type": "application/json" } },
        );
      }
      if (urlStr.includes("/rest/v1/_health_check")) {
        return new Response(JSON.stringify([{ id: 1 }]), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    };

    const pgrstProbe = await probeSupabaseRest("https://supabase.example.invalid", "k-1");
    assert.equal(pgrstProbe.status, "healthy");
    assert.equal(pgrstProbe.rootMetadataDisabled, true);

    const dbHealth = (await getSupabaseAdapterHealth("supabase-primary")) as {
      status: string;
      probeSource?: string;
    };
    assert.equal(dbHealth.status, "healthy");
    assert.equal(dbHealth.probeSource, "_health_check");
  } finally {
    if (prevUrl === undefined) delete process.env.SUPABASE_URL;
    else process.env.SUPABASE_URL = prevUrl;
    if (prevKey === undefined) delete process.env.SUPABASE_ANON_KEY;
    else process.env.SUPABASE_ANON_KEY = prevKey;
  }
} finally {
  globalThis.fetch = originalFetch;
}

// ── 7. #1032: যেকোনো সাব-প্রোব misconfigured/degraded হলে টপ-লেভেল healthy=false বাধ্যতামূলক ──
const brokenFreeTier = { healthy: true, warnings: [] as string[], breaches: [] as string[] };
const brokenRollup = evaluateDeepHealthRollup(
  {
    supabase: { status: "misconfigured" },
    redis: { status: "healthy" },
    render: { status: "healthy" },
  },
  brokenFreeTier,
);
assert.equal(brokenRollup.healthy, false, "misconfigured supabase must set top-level healthy=false");
assert.equal(brokenRollup.status, "degraded");
assert.equal(brokenFreeTier.healthy, false, "freeTierStatus.healthy must also flip to false on broken probe");
assert.deepEqual(brokenRollup.degradedProbes, ["supabase:misconfigured"]);

const cleanFreeTier = { healthy: true, warnings: [] as string[], breaches: [] as string[] };
const cleanRollup = evaluateDeepHealthRollup(
  {
    supabase: { status: "healthy" },
    redis: { status: "healthy" },
    render: { status: "healthy" },
  },
  cleanFreeTier,
);
assert.equal(cleanRollup.healthy, true);
assert.equal(cleanRollup.status, "healthy");
assert.equal(cleanFreeTier.healthy, true);

console.log("✅ test_system_health_probe: all assertions passed! Peak concurrency:", peakConcurrent);
