import assert from "node:assert/strict";
import { pingRedis, getRedisStats, readRedisKey } from "./src/adapters/redis/index.js";
import { clearAccountCooldown, isAccountQuotaExhausted, resetRedisUsageTracking } from "./src/lib/redis_chain.js";

// বাংলা মন্তব্য: আসল Upstash SDK-র HTTP boundary stub করি; live Redis/credential বা write নেই।
const savedEnv = { ...process.env };
const savedFetch = globalThis.fetch;
const calls: { host: string; command: string }[] = [];
let mode = "healthy";
const quotaMessage = "ERR max requests limit exceeded. Limit: 500000, Usage: 500002.";
for (const name of ["REDIS_URL", "REDIS_ACCOUNT_LABEL", "REDIS_COOLDOWN_LEDGER_PATH", "UPSTASH_REDIS_TERTIARY_REST_URL", "UPSTASH_REDIS_TERTIARY_REST_TOKEN", "UPSTASH_REDIS_QUATERNARY_REST_URL", "UPSTASH_REDIS_QUATERNARY_REST_TOKEN", "UPSTASH_REDIS_QUINARY_REST_URL", "UPSTASH_REDIS_QUINARY_REST_TOKEN"]) delete process.env[name];
function configure(): void {
  process.env.UPSTASH_REDIS_REST_URL = "https://primary.redis-test.invalid";
  process.env.UPSTASH_REDIS_REST_TOKEN = "test-primary-token";
  process.env.UPSTASH_REDIS_SECONDARY_REST_URL = "https://secondary.redis-test.invalid";
  process.env.UPSTASH_REDIS_SECONDARY_REST_TOKEN = "test-secondary-token";
}
configure();
globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
  const host = new URL(String(input)).host;
  assert.ok(["primary.redis-test.invalid", "secondary.redis-test.invalid"].includes(host), "no real provider request allowed");
  const payload = JSON.parse(String(init?.body));
  const pipelined = Array.isArray(payload[0]);
  const commands = pipelined ? payload : [payload];
  const responses = commands.map((command: unknown[]) => {
    const name = String(command[0]).toUpperCase();
    assert.ok(["PING", "INFO", "GET"].includes(name), "health/debug adapter must only issue reads");
    calls.push({ host, command: name });
    if (mode === "all-quota" || (mode === "primary-quota" && host.startsWith("primary."))) return { error: quotaMessage };
    if (mode === "unsupported-info" && name === "INFO") return { error: "ERR unknown command 'INFO'" };
    const value = name === "PING" ? "PONG" : name === "INFO" ? `redis_version:7.0\nsource:${host}` : "test-value";
    // বাংলা মন্তব্য: SDK-র negotiated base64 encoding-ও provider-এর মতোই মানতে হবে।
    return { result: new Headers(init?.headers).get("Upstash-Encoding") === "base64" ? Buffer.from(value).toString("base64") : value };
  });
  const failed = responses.find((response: { error?: string }) => response.error);
  return new Response(JSON.stringify(failed || (pipelined ? responses : responses[0])), {
    status: failed ? 400 : 200,
    headers: { "Content-Type": "application/json" },
  });
}) as typeof fetch;

let failures = 0;
async function scenario(name: string, run: () => Promise<void>): Promise<void> {
  for (const label of ["primary", "secondary"]) clearAccountCooldown(label);
  resetRedisUsageTracking();
  calls.length = 0;
  mode = "healthy";
  configure();
  try {
    await run();
    console.log(`PASS ${name}`);
  } catch (error) {
    failures += 1;
    console.error(`FAIL ${name}`, error);
  }
}

async function main(): Promise<void> {
  await scenario("configured chain is not the number of attempted accounts", async () => {
    const health = await pingRedis();
    assert.equal(health.status, "healthy", JSON.stringify(health));
    assert.equal(health.chainSize, 2);
    assert.equal((health as { attemptedAccountCount?: number }).attemptedAccountCount, 1);
    assert.deepEqual(calls, [{ host: "primary.redis-test.invalid", command: "PING" }]);
    assert.equal(health.attemptedAccounts.length, 1, "unprobed fallback is not reported as tested");
  });
  await scenario("HTTP 400 quota PING switches to secondary and skips primary next time", async () => {
    mode = "primary-quota";
    const health = await pingRedis();
    assert.equal(health.account, "secondary");
    assert.equal(health.activePrimary, "secondary");
    assert.equal(health.chainSize, 2);
    assert.equal((health as { attemptedAccountCount?: number }).attemptedAccountCount, 2);
    assert.ok(isAccountQuotaExhausted("primary"));
    assert.deepEqual(calls.map((call) => call.host), ["primary.redis-test.invalid", "secondary.redis-test.invalid"]);
    calls.length = 0;
    const next = await pingRedis();
    assert.equal(next.chainSize, 2);
    assert.equal((next as { attemptedAccountCount?: number }).attemptedAccountCount, 1);
    assert.deepEqual(calls.map((call) => call.host), ["secondary.redis-test.invalid"]);
  });
  await scenario("INFO actually reaches the SDK HTTP boundary", async () => {
    const stats = await getRedisStats() as { account: string; statsRaw: string };
    assert.equal(stats.account, "primary");
    assert.match(stats.statsRaw, /redis_version:7\.0/);
    assert.deepEqual(calls, [{ host: "primary.redis-test.invalid", command: "INFO" }]);
  });
  await scenario("HTTP 400 quota INFO is not swallowed as unsupported", async () => {
    mode = "primary-quota";
    const stats = await getRedisStats() as { account: string; activePrimary: string; statsRaw: string };
    assert.equal(stats.account, "secondary");
    assert.equal(stats.activePrimary, "secondary");
    assert.match(stats.statsRaw, /source:secondary\.redis-test\.invalid/);
    assert.ok(isAccountQuotaExhausted("primary"));
    assert.deepEqual(calls.map((call) => call.host), ["primary.redis-test.invalid", "secondary.redis-test.invalid"]);
  });
  await scenario("unsupported INFO keeps existing compatibility without false quota", async () => {
    mode = "unsupported-info";
    const stats = await getRedisStats() as { account: string; statsRaw: string };
    assert.equal(stats.account, "primary");
    assert.match(stats.statsRaw, /INFO command not fully supported/);
    assert.equal(isAccountQuotaExhausted("primary"), false);
    assert.equal(calls.length, 1, "unsupported is a real provider reply, not a missing SDK method");
  });
  await scenario("all accounts quota exhausted still rejects", async () => {
    mode = "all-quota";
    await assert.rejects(pingRedis, /All 2 Redis account\(s\) failed/);
    assert.ok(isAccountQuotaExhausted("primary"));
    assert.ok(isAccountQuotaExhausted("secondary"));
  });
  await scenario("GET debug path still follows quota cooldown", async () => {
    mode = "primary-quota";
    const result = await readRedisKey("test-key") as { account: string; value: string };
    assert.equal(result.account, "secondary");
    assert.equal(result.value, "test-value");
    assert.ok(isAccountQuotaExhausted("primary"));
  });
  await scenario("partial credentials are not counted as a configured account", async () => {
    delete process.env.UPSTASH_REDIS_SECONDARY_REST_TOKEN;
    assert.equal((await pingRedis()).chainSize, 1);
  });
  await scenario("no credentials remains an explicit failure", async () => {
    for (const name of ["UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "UPSTASH_REDIS_SECONDARY_REST_URL", "UPSTASH_REDIS_SECONDARY_REST_TOKEN"]) delete process.env[name];
    await assert.rejects(pingRedis, /No Redis configuration found/);
    assert.equal(calls.length, 0);
  });
  assert.equal(failures, 0, `${failures} Redis health/debug contract scenario(s) failed`);
  console.log("Redis health/debug adapter: 9 offline real-SDK scenarios PASS (not live failover acceptance)");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => {
  for (const label of ["primary", "secondary"]) clearAccountCooldown(label);
  resetRedisUsageTracking();
  globalThis.fetch = savedFetch;
  for (const name of Object.keys(process.env)) if (!(name in savedEnv)) delete process.env[name];
  Object.assign(process.env, savedEnv);
});
