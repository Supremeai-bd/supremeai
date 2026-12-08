/**
 * Control-Plane DB Client — Phase 1 (Dynamic Tool Access System)
 *
 * Supabase (SSOT) + Upstash Redis (fast read cache) কম্বিনেশন।
 *
 * ভার্চুয়ালization:
 *  - CONTROL_PLANE_SUPABASE_URL / CONTROL_PLANE_SUPABASE_KEY দিয়ে Control-Plane DB নির্ধারণ।
 *    এগুলো না থাকলে primary Supabase (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY) ফলback
 *    দেয় — যাতে প্রাইমারি Supabase-এ টেস্ট করে পরে শুধু env বদলেই ২য় অ্যাকাউন্টে নেওয়া যায়।
 *  - Upstash Redis থেকে ১–২ms-এ cache read; admin write → সাথে সাথে cache invalidate (write-through)।
 *  - **Fail-Closed:** Supabase + Redis দুটো unreachable হলে deny mode — নিরাপদ default।
 *
 * Tables: system_configs (compat VIEW over canonical `system_config` — 20261205 migration;
 *         writes are versioned + audited into `config_audit` by trigger), tools_registry,
 *         tool_access_policy, audit_logs
 *
 * বাংলা মন্তব্য: এই client কোনো sensitive value ফেরত দেয় না — শুধু policy/config metadata ও grants।
 */
import { createHash } from "node:crypto";

export type ControlPlaneScopeType = "role" | "client" | "profile";
export type PolicyEffect = "allow" | "deny";

export interface ToolAccessGrant {
  scope_type: ControlPlaneScopeType;
  scope_value: string;
  tool_name: string;
  effect: PolicyEffect;
  priority: number;
}

export interface SystemConfig {
  config_key: string;
  config_value: unknown;
  description: string | null;
  updated_at: string;
  updated_by: string | null;
}

export interface ControlPlaneHealth {
  /** SSOT read ঠিক আছে কি না (fail-closed flag) */
  ssotAvailable: boolean;
  /** cache read ঠিক আছে কি না */
  cacheAvailable: boolean;
  /** deny mode — সব dynamic policy ফেল হয়ে static fallback চলবে */
  denyMode: boolean;
  lastCheckedAt: number;
}

const CACHE_TTL_MS = 30_000; // 30s — 30–60s window-এর নিচে, watchdog সুবিধা
const WRITE_THROUGH_INVALIDATE = true;

// ──────────────────────────────────────────────────────────────────────────────
// Config
// ──────────────────────────────────────────────────────────────────────────────

export interface ControlPlaneConfig {
  supabaseUrl: string | null;
  supabaseKey: string | null;
  redisUrl: string | null;
  redisToken: string | null;
  /** kill-switch: off → স্ট্যাটিক fallback ফেরত */
  policyEnabled: boolean;
}

function envValue(env: NodeJS.ProcessEnv, name: string): string | null {
  const v = (env[name] ?? "").trim();
  return v ? v : null;
}

/**
 * Resolve Control-Plane connection settings (exported for tests).
 *
 * বাংলা মন্তব্য: CONTROL_PLANE_* প্রাইমারি Supabase-এর ওপর উচ্চ প্রায়োরিটি — পরে env
 * বদলেই ২য় অ্যাকাউন্টে নেওয়া যায়, কোড বদলাতে হবে না (Python-এর
 * core/database/control_plane_client.py একই নিয়ম মানে)।
 * Fail-closed: CONTROL_PLANE_SUPABASE_URL সেট কিন্তু CONTROL_PLANE_SUPABASE_KEY নেই →
 * primary service-role key অন্য project-এ কখনো পাঠানো হয় না (key = null → deny mode)।
 * Redis URL+token সবসময় একই উৎস থেকে জোড়ায় আসে (mixed pair = ভুল token)।
 */
export function loadConfig(env: NodeJS.ProcessEnv = process.env): ControlPlaneConfig {
  const policyEnabled = (env.MCP_TOOL_POLICY_ENABLED ?? "on").trim().toLowerCase() !== "off";
  const cpUrl = envValue(env, "CONTROL_PLANE_SUPABASE_URL");
  const cpKey = envValue(env, "CONTROL_PLANE_SUPABASE_KEY");
  const supabaseUrl = cpUrl ?? envValue(env, "SUPABASE_URL");
  const supabaseKey = cpUrl
    ? cpKey
    : cpKey ?? envValue(env, "SUPABASE_SERVICE_ROLE_KEY") ?? envValue(env, "SUPABASE_SERVICE_KEY");
  const cpRedisUrl = envValue(env, "CONTROL_PLANE_REDIS_URL");
  const redisUrl = cpRedisUrl ?? envValue(env, "UPSTASH_REDIS_REST_URL");
  const redisToken = cpRedisUrl
    ? envValue(env, "CONTROL_PLANE_REDIS_TOKEN")
    : envValue(env, "UPSTASH_REDIS_REST_TOKEN");
  return { supabaseUrl, supabaseKey, redisUrl, redisToken, policyEnabled };
}

// ──────────────────────────────────────────────────────────────────────────────
// Supabase REST (raw fetch — কোনো নতুন dependency নেই)
// ──────────────────────────────────────────────────────────────────────────────

export async function supabaseSelect<T>(
  table: string,
  columns = "*",
  extraWhere?: string
): Promise<T[] | null> {
  const cfg = loadConfig();
  if (!cfg.supabaseUrl || !cfg.supabaseKey) return null;
  try {
    let url = `${cfg.supabaseUrl}/rest/v1/${table}?select=${encodeURIComponent(columns)}`;
    if (extraWhere) url += `&${extraWhere}`;
    const res = await fetch(url, {
      headers: {
        apikey: cfg.supabaseKey,
        Authorization: `Bearer ${cfg.supabaseKey}`,
        "Content-Type": "application/json",
      },
      signal: AbortSignal.timeout(8_000),
    });
    if (!res.ok) {
      console.error(`[control-plane-db] Supabase select ${table} failed: ${res.status}`);
      return null;
    }
    return (await res.json()) as T[];
  } catch (err) {
    console.error(`[control-plane-db] Supabase select ${table} error:`, err instanceof Error ? err.message : String(err));
    return null;
  }
}

/**
 * Upsert helper. `onConflict` MUST go in the query string — PostgREST treats every
 * body key as a column, so `{ on_conflict: ... }` in the row 400s (PGRST204) and the
 * write silently fails. বাংলা: conflict target সবসময় URL param, body-তে কখনো নয়।
 */
export function supabaseUpsertUrl(baseUrl: string, table: string, onConflict?: string): string {
  const q = onConflict ? `?on_conflict=${encodeURIComponent(onConflict)}` : "";
  return `${baseUrl}/rest/v1/${table}${q}`;
}

export async function supabaseInsert(
  table: string,
  row: Record<string, unknown>,
  opts: { onConflict?: string } = {}
): Promise<boolean> {
  const cfg = loadConfig();
  if (!cfg.supabaseUrl || !cfg.supabaseKey) return false;
  if (Object.prototype.hasOwnProperty.call(row, "on_conflict")) {
    console.error(`[control-plane-db] ${table}: on_conflict must be passed via opts.onConflict, not the row body`);
    return false;
  }
  try {
    const res = await fetch(supabaseUpsertUrl(cfg.supabaseUrl, table, opts.onConflict), {
      method: "POST",
      headers: {
        apikey: cfg.supabaseKey,
        Authorization: `Bearer ${cfg.supabaseKey}`,
        "Content-Type": "application/json",
        Prefer: "resolution=merge-duplicates,return=minimal",
      },
      body: JSON.stringify(row),
      signal: AbortSignal.timeout(8_000),
    });
    if (!res.ok) {
      console.error(`[control-plane-db] Supabase insert ${table} failed: ${res.status}`);
      return false;
    }
    return true;
  } catch (err) {
    console.error(`[control-plane-db] Supabase insert ${table} error:`, err instanceof Error ? err.message : String(err));
    return false;
  }
}

export async function supabaseDelete(
  table: string,
  filter: string
): Promise<boolean> {
  const cfg = loadConfig();
  if (!cfg.supabaseUrl || !cfg.supabaseKey) return false;
  try {
    const res = await fetch(`${cfg.supabaseUrl}/rest/v1/${table}?${filter}`, {
      method: "DELETE",
      headers: {
        apikey: cfg.supabaseKey,
        Authorization: `Bearer ${cfg.supabaseKey}`,
        Prefer: "return=minimal",
      },
      signal: AbortSignal.timeout(8_000),
    });
    if (!res.ok) {
      console.error(`[control-plane-db] Supabase delete ${table} failed: ${res.status}`);
      return false;
    }
    return true;
  } catch (err) {
    console.error(`[control-plane-db] Supabase delete ${table} error:`, err instanceof Error ? err.message : String(err));
    return false;
  }
}

// ──────────────────────────────────────────────────────────────────────────────
// Upstash Redis cache (write-through invalidate)
// ──────────────────────────────────────────────────────────────────────────────

async function redisGet(key: string): Promise<string | null> {
  const cfg = loadConfig();
  if (!cfg.redisUrl || !cfg.redisToken) return null;
  try {
    const res = await fetch(`${cfg.redisUrl}/get/${key}`, {
      headers: { Authorization: `Bearer ${cfg.redisToken}` },
      signal: AbortSignal.timeout(3_000),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { result: string | null };
    return data.result;
  } catch (err) {
    console.warn(`[control-plane-db] redis GET failed: ${(err as Error)?.message ?? err}`);
    return null;
  }
}

async function redisSet(key: string, value: string, ttlSec: number): Promise<boolean> {
  const cfg = loadConfig();
  if (!cfg.redisUrl || !cfg.redisToken) return false;
  try {
    const res = await fetch(`${cfg.redisUrl}/set/${key}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${cfg.redisToken}`, "Content-Type": "application/json" },
      body: JSON.stringify({ value, ex: ttlSec }),
      signal: AbortSignal.timeout(3_000),
    });
    return res.ok;
  } catch (err) {
    console.warn(`[control-plane-db] redis SET failed: ${(err as Error)?.message ?? err}`);
    return false;
  }
}

async function redisDel(key: string): Promise<boolean> {
  const cfg = loadConfig();
  if (!cfg.redisUrl || !cfg.redisToken) return false;
  try {
    const res = await fetch(`${cfg.redisUrl}/del/${key}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${cfg.redisToken}`, "Content-Type": "application/json" },
      body: JSON.stringify([key]),
      signal: AbortSignal.timeout(3_000),
    });
    return res.ok;
  } catch (err) {
    console.warn(`[control-plane-db] redis DEL failed: ${(err as Error)?.message ?? err}`);
    return false;
  }
}

// ──────────────────────────────────────────────────────────────────────────────
// Health / Fail-Closed
// ──────────────────────────────────────────────────────────────────────────────

let healthCache: ControlPlaneHealth | null = null;
let healthCacheAt = 0;

export async function getControlPlaneHealth(): Promise<ControlPlaneHealth> {
  const now = Date.now();
  if (healthCache && now - healthCacheAt < 10_000) return healthCache;

  const cfg = loadConfig();
  const ssotAvailable = Boolean(cfg.supabaseUrl && cfg.supabaseKey);
  const cacheAvailable = Boolean(cfg.redisUrl && cfg.redisToken);

  // fail-closed: policy enabled হলে SSOT পাওয়া যাচ্ছে কি না চেক
  let ssotOk = false;
  if (ssotAvailable) {
    const probe = await supabaseSelect<{ count: number }[]>("system_configs", "count");
    ssotOk = probe !== null;
  }
  const health: ControlPlaneHealth = {
    ssotAvailable: ssotOk,
    cacheAvailable,
    denyMode: !ssotOk && cfg.policyEnabled, // SSOT না থাকলে deny mode → static fallback
    lastCheckedAt: now,
  };
  healthCache = health;
  healthCacheAt = now;
  return health;
}

/** Invalidate health cache after admin writes. */
export function invalidateControlPlaneHealth(): void {
  healthCache = null;
}

// ──────────────────────────────────────────────────────────────────────────────
// system_configs — key-value SSOT (general config store)
// ──────────────────────────────────────────────────────────────────────────────

const configCache = new Map<string, { value: SystemConfig; at: number }>();

export async function getSystemConfig(key: string): Promise<SystemConfig | null> {
  const cached = configCache.get(key);
  if (cached && Date.now() - cached.at < CACHE_TTL_MS) return cached.value;

  const rows = await supabaseSelect<SystemConfig>("system_configs", "*", `config_key=eq.${encodeURIComponent(key)}`);
  if (!rows || rows.length === 0) return null;
  const config = rows[0];
  configCache.set(key, { value: config, at: Date.now() });
  return config;
}

export async function listSystemConfigs(): Promise<SystemConfig[]> {
  return (await supabaseSelect<SystemConfig>("system_configs", "*")) ?? [];
}

export async function setSystemConfig(
  key: string,
  value: unknown,
  description: string | null,
  updatedBy: string | null
): Promise<{ ok: boolean; error?: string }> {
  const cfg = loadConfig();
  if (!cfg.supabaseUrl || !cfg.supabaseKey) return { ok: false, error: "Control-Plane Supabase not configured" };
  if (!key || !/^[a-z0-9_.-]{1,128}$/i.test(key)) {
    return { ok: false, error: "Invalid config_key (alphanumeric/dot/dash, ≤128 chars)" };
  }
  // upsert (PostgREST: INSERT ... ON CONFLICT)
  const ok = await supabaseInsert("system_configs", {
    config_key: key,
    config_value: value,
    description,
    updated_by: updatedBy,
  }, { onConflict: "config_key" });
  if (!ok) return { ok: false, error: "Supabase write failed" };
  configCache.delete(key);
  await redisDel(`cp:config:${key}`);
  invalidateControlPlaneHealth();
  return { ok: true };
}

// ──────────────────────────────────────────────────────────────────────────────
// tool_access_policy — admin-driven grants (SSOT)
// ──────────────────────────────────────────────────────────────────────────────

const POLICY_CACHE_PREFIX = "cp:policy";

export async function listToolAccessGrants(
  scopeType?: ControlPlaneScopeType,
  scopeValue?: string
): Promise<ToolAccessGrant[]> {
  const filter = scopeType && scopeValue
    ? `scope_type=eq.${scopeType}&scope_value=eq.${encodeURIComponent(scopeValue)}`
    : undefined;
  return (await supabaseSelect<ToolAccessGrant>("tool_access_policy", "*", filter)) ?? [];
}

/**
 * Layered decision — the heart of the dynamic system.
 *
 * উপরের scope override করে নিচের — client ← role ← profile, তারপর static fallback (caller দিয়ে)।
 * fail-closed: denyMode হলে সব grants ফেল হয়ে null ফেরত (static fallback চলবে)।
 */
export async function resolveToolAccess(
  role: string | undefined,
  clientId: string | undefined,
  toolName: string,
  staticFallback: "allow" | "deny",
  profile?: string
): Promise<"allow" | "deny"> {
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable || health.denyMode) {
    return staticFallback;
  }

  const grants = await listToolAccessGrants();
  // বাংলা মন্তব্য: scope precedence আগে; role priority দিয়ে client deny চাপা দেওয়া নিষিদ্ধ।
  const sorted = [...grants].sort((a, b) => b.priority - a.priority);
  const scopes = [["client", clientId], ["role", role], ["profile", profile]] as const;
  for (const [scopeType, scopeValue] of scopes) {
    if (!scopeValue) continue;
    const grant = sorted.find((g) => g.tool_name === toolName &&
      g.scope_type === scopeType && g.scope_value === scopeValue);
    if (grant) return grant.effect;
  }
  // ডেটা না থাকা → fail-closed deny
  return "deny";
}

/**
 * Admin write — grant set/clear. Guards:
 *  - শূন্য বা invalid scope/tool → ব্লক
 *  - write সফল হলে cache invalidate (write-through)
 */
export async function setToolAccessGrant(
  scopeType: ControlPlaneScopeType,
  scopeValue: string,
  toolName: string,
  effect: PolicyEffect,
  updatedBy: string | null
): Promise<{ ok: boolean; error?: string }> {
  const cfg = loadConfig();
  if (!cfg.supabaseUrl || !cfg.supabaseKey) return { ok: false, error: "Control-Plane Supabase not configured" };
  if (!/^[a-z0-9_.-]{1,128}$/i.test(toolName)) {
    return { ok: false, error: "Invalid tool_name" };
  }
  if (!scopeValue || scopeValue.length > 128) {
    return { ok: false, error: "Invalid scope_value" };
  }
  const ok = await supabaseInsert("tool_access_policy", {
    scope_type: scopeType,
    scope_value: scopeValue,
    tool_name: toolName,
    effect,
    priority: 100,
    updated_by: updatedBy,
  }, { onConflict: "scope_type,scope_value,tool_name" });
  if (!ok) return { ok: false, error: "Supabase write failed" };
  await invalidatePolicyCache();
  invalidateControlPlaneHealth();
  return { ok: true };
}

export async function clearToolAccessGrant(
  scopeType: ControlPlaneScopeType,
  scopeValue: string,
  toolName: string
): Promise<{ ok: boolean; error?: string }> {
  const filter = `scope_type=eq.${scopeType}&scope_value=eq.${encodeURIComponent(scopeValue)}&tool_name=eq.${encodeURIComponent(toolName)}`;
  const ok = await supabaseDelete("tool_access_policy", filter);
  if (!ok) return { ok: false, error: "Supabase delete failed" };
  await invalidatePolicyCache();
  invalidateControlPlaneHealth();
  return { ok: true };
}

async function invalidatePolicyCache(): Promise<void> {
  // cache keys: cp:policy:<scope>:<value> — সব scope মুছে দিন
  const cfg = loadConfig();
  if (cfg.redisUrl && cfg.redisToken) {
    for (const scopeType of ["role", "client", "profile"]) {
      await redisDel(`${POLICY_CACHE_PREFIX}:${scopeType}`);
    }
  }
}

// ──────────────────────────────────────────────────────────────────────────────
// Audit log (audit_logs টেবিল — partition-ভিত্তিক, আগে থেকে আছে)
// ──────────────────────────────────────────────────────────────────────────────

export async function recordControlPlaneAudit(
  action: string,
  actor: string,
  metadata: Record<string, unknown>
): Promise<void> {
  await supabaseInsert("audit_logs", {
    action,
    user_id: actor,
    metadata,
    status: "success",
  });
}

/** Cache-key helper for external callers. */
export function policyCacheKey(scopeType: ControlPlaneScopeType, scopeValue: string): string {
  return `${POLICY_CACHE_PREFIX}:${scopeType}:${scopeValue}`;
}

/** SHA-256 helper (audit fingerprint — raw values নয়)। */
export function auditFingerprint(value: string): string {
  return createHash("sha256").update(value).digest("hex").slice(0, 16);
}
