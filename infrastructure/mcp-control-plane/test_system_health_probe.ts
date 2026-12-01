import assert from "node:assert/strict";
import { probeSupabaseRest } from "./src/tools/deep.health.tools.js";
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

// ── 3. Suspended Render CI Runner is excluded from health output only ──
const operationalAccounts = getAccountsForRole("admin");
const healthAccounts = getHealthCheckAccountsForRole("admin");
assert.ok(operationalAccounts.some((account) => account.id === "render-ci-runner"), "keep CI runner available to operational tools");
assert.ok(!healthAccounts.some((account) => account.id === "render-ci-runner"), "exclude suspended runner from system.health");
assert.equal(healthAccounts.length, operationalAccounts.length - 1);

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
} finally {
  globalThis.fetch = originalFetch;
}

console.log("✅ test_system_health_probe: all assertions passed! Peak concurrency:", peakConcurrent);
