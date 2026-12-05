/**
 * Test — Control-Plane DB env resolution + PostgREST upsert target (hermetic).
 *
 * বাংলা: regression pin —
 *  1. on_conflict সবসময় URL query param; body-তে গেলে PostgREST 400 (PGRST204) দিত আর
 *     setSystemConfig / setToolAccessGrant নীরবে fail করত।
 *  2. CONTROL_PLANE_SUPABASE_URL সেট কিন্তু CONTROL_PLANE_SUPABASE_KEY নেই → primary
 *     service-role key অন্য project-এ কখনো যায় না (key = null → fail-closed)।
 *  3. Redis URL + token একই উৎস থেকে জোড়ায় আসে।
 *
 * Run: tsx test_control_plane_db_env.ts
 */
import assert from "node:assert/strict";

async function main() {
  const db = await import("./src/dynamic/control-plane-db.js");

  // ── 1. upsert URL ──────────────────────────────────────────────────────────
  assert.equal(
    db.supabaseUpsertUrl("https://p.supabase.co", "system_configs", "config_key"),
    "https://p.supabase.co/rest/v1/system_configs?on_conflict=config_key",
  );
  assert.equal(
    db.supabaseUpsertUrl("https://p.supabase.co", "tool_access_policy", "scope_type,scope_value,tool_name"),
    "https://p.supabase.co/rest/v1/tool_access_policy?on_conflict=scope_type%2Cscope_value%2Ctool_name",
  );
  assert.equal(db.supabaseUpsertUrl("https://p.supabase.co", "audit_logs"), "https://p.supabase.co/rest/v1/audit_logs");

  // ── 2. Supabase target resolution ──────────────────────────────────────────
  const primaryOnly = db.loadConfig({
    SUPABASE_URL: "https://primary.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "primary-key",
  });
  assert.equal(primaryOnly.supabaseUrl, "https://primary.supabase.co");
  assert.equal(primaryOnly.supabaseKey, "primary-key");

  const dedicated = db.loadConfig({
    SUPABASE_URL: "https://primary.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "primary-key",
    CONTROL_PLANE_SUPABASE_URL: "https://cp.supabase.co",
    CONTROL_PLANE_SUPABASE_KEY: "cp-key",
  });
  assert.equal(dedicated.supabaseUrl, "https://cp.supabase.co");
  assert.equal(dedicated.supabaseKey, "cp-key");

  const urlWithoutKey = db.loadConfig({
    SUPABASE_URL: "https://primary.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "primary-key",
    CONTROL_PLANE_SUPABASE_URL: "https://cp.supabase.co",
  });
  assert.equal(urlWithoutKey.supabaseUrl, "https://cp.supabase.co");
  assert.equal(urlWithoutKey.supabaseKey, null, "primary key must never be sent to the Control-Plane project");

  const keyOnly = db.loadConfig({
    SUPABASE_URL: "https://primary.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "primary-key",
    CONTROL_PLANE_SUPABASE_KEY: "cp-key",
  });
  assert.equal(keyOnly.supabaseUrl, "https://primary.supabase.co");
  assert.equal(keyOnly.supabaseKey, "cp-key");

  const blank = db.loadConfig({ CONTROL_PLANE_SUPABASE_URL: "   ", SUPABASE_URL: "https://primary.supabase.co" });
  assert.equal(blank.supabaseUrl, "https://primary.supabase.co", "blank CONTROL_PLANE_* is treated as unset");

  // ── 3. Redis pairs never mix ───────────────────────────────────────────────
  const redisCp = db.loadConfig({
    UPSTASH_REDIS_REST_URL: "https://upstash",
    UPSTASH_REDIS_REST_TOKEN: "upstash-token",
    CONTROL_PLANE_REDIS_URL: "https://cp-redis",
    CONTROL_PLANE_REDIS_TOKEN: "cp-token",
  });
  assert.deepEqual([redisCp.redisUrl, redisCp.redisToken], ["https://cp-redis", "cp-token"]);
  const redisCpNoToken = db.loadConfig({
    UPSTASH_REDIS_REST_URL: "https://upstash",
    UPSTASH_REDIS_REST_TOKEN: "upstash-token",
    CONTROL_PLANE_REDIS_URL: "https://cp-redis",
  });
  assert.deepEqual([redisCpNoToken.redisUrl, redisCpNoToken.redisToken], ["https://cp-redis", null]);
  const redisUpstash = db.loadConfig({ UPSTASH_REDIS_REST_URL: "https://upstash", UPSTASH_REDIS_REST_TOKEN: "t" });
  assert.deepEqual([redisUpstash.redisUrl, redisUpstash.redisToken], ["https://upstash", "t"]);

  // ── 4. setSystemConfig sends on_conflict as query param, never in the body ─
  process.env.CONTROL_PLANE_SUPABASE_URL = "https://cp.supabase.co";
  process.env.CONTROL_PLANE_SUPABASE_KEY = "cp-key";
  delete process.env.UPSTASH_REDIS_REST_URL;
  delete process.env.CONTROL_PLANE_REDIS_URL;
  const calls: { url: string; body: Record<string, unknown> }[] = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(input), body: JSON.parse(String(init?.body ?? "{}")) });
    return new Response(null, { status: 201 });
  }) as typeof fetch;
  try {
    const cfg = await db.setSystemConfig("runtime.retry_count", 3, "d", "tester");
    assert.equal(cfg.ok, true);
    const grant = await db.setToolAccessGrant("role", "agent", "github_read_file", "allow", "tester");
    assert.equal(grant.ok, true);
    const rejected = await db.supabaseInsert("system_configs", { config_key: "k", on_conflict: "config_key" });
    assert.equal(rejected, false, "on_conflict in the row body is refused before any request");
  } finally {
    globalThis.fetch = realFetch;
  }
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, "https://cp.supabase.co/rest/v1/system_configs?on_conflict=config_key");
  assert.equal("on_conflict" in calls[0].body, false);
  assert.equal(calls[0].body.config_key, "runtime.retry_count");
  assert.ok(calls[1].url.endsWith("/rest/v1/tool_access_policy?on_conflict=scope_type%2Cscope_value%2Ctool_name"));
  assert.equal("on_conflict" in calls[1].body, false);

  console.log("✅ test_control_plane_db_env: all assertions passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
