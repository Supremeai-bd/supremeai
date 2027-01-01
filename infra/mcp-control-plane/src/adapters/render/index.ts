import { buildAccountRegistry } from "../../registry/account.registry.js";
import { httpRequest, bearerAuth } from "../../lib/http.js";
import { redactSecretsInText } from "../../lib/masking.js";
import {
  BUILD_WINDOW_MAX_PAGES,
  BUILD_WINDOW_PAGE_SIZE,
  monthStartUtc,
  nextCursor,
  sumMonthBuildSeconds,
  unwrapDeploy,
  windowSaturated,
} from "../../lib/render_build_window.js";

const BASE_URL = "https://api.render.com/v1";

// ── Logs API defaults (free-plan friendly) ────────────────────────────────
// GET /v1/logs is Render's official REST endpoint for application/build logs.
// Docs: https://api-docs.render.com/reference/logs
// - Default window: last 15 minutes when no explicit startTime/endTime is
//   given (debugging-first default, keeps responses small).
// - Default limit: 50 entries. Render's API hard cap is 100 per request;
//   larger values are clamped (never silently dropped).
// - `type=request` (public HTTP request logs) requires a Pro workspace or
//   higher on Render. We do not default to it; when explicitly requested on
//   a free plan the API error is surfaced verbatim (fail-honest).
const DEFAULT_LOG_WINDOW_MS = 15 * 60 * 1000;
const DEFAULT_LOG_LIMIT = 50;
const MAX_LOG_LIMIT = 100;
const DEPLOY_LOG_WINDOW_MS = 30 * 60 * 1000;

export type RenderLogLevel = "debug" | "info" | "warning" | "error";
export type RenderLogType = "app" | "build" | "request";

export interface RenderLogFilters {
  /** ISO 8601 — window start (default: 15 minutes ago) */
  startTime?: string;
  /** ISO 8601 — window end (default: now) */
  endTime?: string;
  /** Severity filter */
  level?: RenderLogLevel;
  /** Log type filter (app = runtime, build = deploys, request = Pro only) */
  type?: RenderLogType;
  /** Substring search inside log messages */
  text?: string;
  /** Max entries per page (1..100, clamped to API cap) */
  limit?: number;
  /** Pagination cursor from a previous response */
  cursor?: string;
}

export interface RenderLogEntry {
  timestamp: string | null;
  level: string | null;
  type: string | null;
  resource: string | null;
  /** Secret-redacted message (redactSecretsInText) */
  message: string;
}

export interface RenderLogsResult {
  serviceId: string;
  ownerId: string;
  window: { startTime: string; endTime: string };
  filters: { level: string | null; type: string | null; text: string | null };
  count: number;
  /** Cursor for the next page, when the API provides one */
  nextCursor: string | null;
  /** The limit actually sent to the API (after clamping to the 100-entry cap) — #1208 */
  appliedLimit: number;
  /** True when the requested limit exceeded the API cap and was clamped — #1208 */
  limitClamped: boolean;
  /** True when a nextCursor exists — more pages exist beyond this result — #1208 */
  truncated: boolean;
  logs: RenderLogEntry[];
}

/**
 * Resolve the Render API key for an account, following the account's
 * fallback chain (apiKeyRef first, then apiKeyRefs). Throws explicit,
 * actionable errors — never returns an empty string silently:
 * - unknown account id  → "Render account not found: …"
 * - no key configured   → "… is not configured/available (checked: …)"
 */
export function resolveRenderApiKey(accountId: string, serviceId?: string): string {
  const accounts = buildAccountRegistry().filter((a) => a.provider === "render");
  // বাংলা মন্তব্য (#3285): agent-রা প্রায়ই Render-এর raw owner id (tea-…) বা ভুল alias দেয়।
  // আগে error ছিল অস্পষ্ট ("account not found"), আর ভুল account-এর key দিয়ে বাকি সব
  // "service not found/forbidden" জাতীয় misleading ফল দিত। serviceId থাকলে registry-র
  // serviceId → account ম্যাপিং (SSOT defaults) নিজেই সঠিক account বেছে নেয়।
  const byService = serviceId
    ? accounts.find((a) => a.serviceId === serviceId && a.available)
    : undefined;
  const account = byService ?? accounts.find((a) => a.id === accountId);
  if (!account) {
    const known = accounts.map((a) => a.id).join(", ");
    const ownerHint = serviceId
      ? ` (no configured Render account owns service ${serviceId})`
      : "";
    throw new Error(
      `Render account not found: ${accountId}. Known render accounts: ${known}.${ownerHint}`
    );
  }
  if (!account.available) {
    throw new Error(`Render account is not configured/available: ${accountId}`);
  }

  const refs = [account.apiKeyRef, ...(account.apiKeyRefs ?? [])];
  for (const ref of refs) {
    const apiKey = process.env[ref];
    if (apiKey) return apiKey;
  }
  // available=true but key vanished between checks — still fail honestly.
  throw new Error(`Missing Render API Key in env for account: ${accountId}`);
}

function getApiKey(accountId: string, serviceId?: string): string {
  return resolveRenderApiKey(accountId, serviceId);
}

// বাংলা মন্তব্য (#1207): serviceId -> ownerId ম্যাপিং Render-এ অপরিবর্তনীয় (স্থায়ী)।
// আগে listLogs()-এর প্রতিটি কলে এই GET /v1/services/:id রাউন্ড-ট্রিপ আবার চলত — একটি
// অতিরিক্ত নেটওয়ার্ক হপ যা প্রতিটি log-fetch ধীর করত (CLI-less এজেন্ট CLI থেকে পিছিয়ে)।
// প্রসেস-লাইফটাইম ইন-মেমোরি ক্যাশ — একই সার্ভিসের দ্বিতীয় কল আর নেটওয়ার্কে যায় না।
const ownerIdCache = new Map<string, string>();

async function resolveOwnerId(apiKey: string, serviceId: string): Promise<string> {
  const cached = ownerIdCache.get(serviceId);
  if (cached) return cached;

  const res = await httpRequest(`${BASE_URL}/services/${encodeURIComponent(serviceId)}`, {
    headers: bearerAuth(apiKey),
  });
  const body = res.data as Record<string, unknown> | null;

  if (!res.ok) {
    const msg =
      body && typeof body === "object" && "message" in body
        ? String(body.message)
        : `HTTP ${res.status}`;
    throw new Error(`Render API error while resolving owner for ${serviceId}: ${msg}`);
  }

  // GET /v1/services/:id returns the service object directly; be defensive
  // and also accept the wrapped shape used by list endpoints.
  const owner =
    body && typeof body === "object"
      ? body.ownerId ??
        (typeof (body as Record<string, unknown>).service === "object"
          ? ((body as Record<string, unknown>).service as Record<string, unknown>).ownerId
          : undefined)
      : undefined;

  if (!owner || typeof owner !== "string") {
    throw new Error(
      `Render service ${serviceId} did not expose ownerId — cannot query logs (owner mapping missing).`
    );
  }
  ownerIdCache.set(serviceId, owner);
  return owner;
}

/**
 * Build the GET /v1/logs query string. Pure helper (unit-tested): applies
 * the 15-minute default window, clamps limit to the API cap and forwards
 * optional level/type/text/cursor filters.
 */
export function buildRenderLogQuery(
  ownerId: string,
  serviceId: string,
  filters: RenderLogFilters = {},
  now: Date = new Date()
): URLSearchParams {
  const params = new URLSearchParams();
  params.set("ownerId", ownerId);
  params.set("resource", serviceId);

  const endTime = filters.endTime ?? now.toISOString();
  const startTime = filters.startTime ?? new Date(now.getTime() - DEFAULT_LOG_WINDOW_MS).toISOString();
  params.set("startTime", startTime);
  params.set("endTime", endTime);

  if (filters.limit !== undefined) {
    if (!Number.isInteger(filters.limit) || filters.limit < 1) {
      throw new Error(`Invalid log limit: ${filters.limit} (must be an integer >= 1)`);
    }
    params.set("limit", String(Math.min(filters.limit, MAX_LOG_LIMIT)));
  } else {
    params.set("limit", String(DEFAULT_LOG_LIMIT));
  }

  if (filters.level) params.set("level", filters.level);
  if (filters.type) params.set("type", filters.type);
  if (filters.text) params.set("text", filters.text);
  if (filters.cursor) params.set("cursor", filters.cursor);
  return params;
}

/**
 * Normalize one /v1/logs entry and redact credentials from its message.
 * The endpoint wraps entries as { log: { … } } (same convention as
 * /deploys' { deploy: { … } }); the flat shape is accepted defensively.
 */
export function normalizeLogEntry(raw: unknown): RenderLogEntry {
  const entry =
    raw && typeof raw === "object" && "log" in (raw as Record<string, unknown>)
      ? ((raw as Record<string, unknown>).log as Record<string, unknown> | null)
      : (raw as Record<string, unknown> | null);

  const message = entry && typeof entry.message === "string" ? redactSecretsInText(entry.message) : "";
  return {
    timestamp: entry && typeof entry.timestamp === "string" ? entry.timestamp : null,
    level: entry && typeof entry.level === "string" ? entry.level : null,
    type: entry && typeof entry.type === "string" ? entry.type : null,
    resource: entry && typeof entry.resource === "string" ? entry.resource : null,
    message,
  };
}

function apiErrorMessage(data: unknown, fallback: string): string {
  return data && typeof data === "object" && "message" in (data as Record<string, unknown>)
    ? String((data as Record<string, unknown>).message)
    : fallback;
}

/**
 * Query real Render application/build logs (GET /v1/logs).
 *
 * Replaces the old getDeployLogs() stub that returned deploy metadata only.
 * Read-only: no deploy, restart or environment mutation is possible here.
 */
export async function listLogs(
  accountId: string,
  serviceId: string,
  filters: RenderLogFilters = {}
): Promise<RenderLogsResult> {
  const apiKey = getApiKey(accountId, serviceId);
  const ownerId = await resolveOwnerId(apiKey, serviceId);

  const params = buildRenderLogQuery(ownerId, serviceId, filters);
  const res = await httpRequest(`${BASE_URL}/logs?${params.toString()}`, {
    headers: bearerAuth(apiKey),
  });

  if (!res.ok) {
    // Surface the API error verbatim (e.g. Pro-plan requirement for
    // type=request) instead of returning an empty result silently.
    throw new Error(`Render Logs API error: ${apiErrorMessage(res.data, `HTTP ${res.status}`)}`);
  }

  const body = res.data as unknown;
  const entries = Array.isArray(body)
    ? body
    : body && typeof body === "object" && Array.isArray((body as Record<string, unknown>).logs)
      ? ((body as Record<string, unknown>).logs as unknown[])
      : [];

  const nextCursor =
    body && !Array.isArray(body) && typeof body === "object"
      ? ((body as Record<string, unknown>).nextCursor as string | undefined) ?? null
      : null;

  const logs = entries.map(normalizeLogEntry);
  const windowStart = params.get("startTime") as string;
  const windowEnd = params.get("endTime") as string;

  // বাংলা মন্তব্য (#1208): ক্যাপ সম্পর্কে সৎ মেটাডেটা — কলার (CLI-less এজেন্ট) যেন
  // বুঝতে পারে ডেটা অসম্পূর্ণ কি না। limit clamp আগে নীরবে হত; nextCursor থাকলে
  // আরও পেজ আছে — সেটিই truncated সিগন্যাল।
  const requestedLimit = filters.limit;
  const appliedLimit = Math.min(requestedLimit ?? DEFAULT_LOG_LIMIT, MAX_LOG_LIMIT);

  return {
    serviceId,
    ownerId,
    window: { startTime: windowStart, endTime: windowEnd },
    filters: {
      level: params.get("level"),
      type: params.get("type"),
      text: params.get("text"),
    },
    count: logs.length,
    nextCursor,
    appliedLimit,
    limitClamped: requestedLimit !== undefined && requestedLimit > MAX_LOG_LIMIT,
    truncated: nextCursor !== null,
    logs,
  };
}

export async function listServices(accountId: string): Promise<unknown> {
  const apiKey = getApiKey(accountId);
  const res = await httpRequest(`${BASE_URL}/services?limit=20`, {
    headers: bearerAuth(apiKey),
  });
  return res.data;
}

/**
 * Recent deploys for a service (Render returns newest-first) — used to find a
 * rollback target deploy id. Read-only (policy: render/list_deploys = R0).
 */
export async function listServiceDeploys(
  accountId: string,
  serviceId: string,
  limit: number = 10,
): Promise<unknown> {
  const apiKey = getApiKey(accountId, serviceId);
  const clamped = Math.min(Math.max(Math.trunc(limit) || 10, 1), 100);
  const res = await httpRequest(
    `${BASE_URL}/services/${serviceId}/deploys?limit=${clamped}`,
    { headers: bearerAuth(apiKey) },
  );
  if (!res.ok) {
    throw new Error(
      `Render list deploys failed (HTTP ${res.status}): ${JSON.stringify(res.data)}`,
    );
  }
  return res.data;
}

/**
 * Roll back a service to a specific previous deploy
 * (POST /v1/services/{serviceId}/rollback, body {deployId}).
 * Write operation — callers MUST pass the policy/HITL gate first
 * (render/rollback = R2; see render.rollback tool's gateTargetedWrite).
 * A non-2xx response throws instead of returning an error body as success.
 */
export async function rollbackServiceDeploy(
  accountId: string,
  serviceId: string,
  deployId: string,
): Promise<unknown> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(`${BASE_URL}/services/${serviceId}/rollback`, {
    method: "POST",
    headers: bearerAuth(apiKey),
    body: { deployId },
  });
  if (!res.ok) {
    throw new Error(
      `Render rollback failed (HTTP ${res.status}): ${JSON.stringify(res.data)}`,
    );
  }
  return res.data;
}

export async function getServiceHealth(accountId: string, serviceId: string): Promise<unknown> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(`${BASE_URL}/services/${serviceId}`, {
    headers: bearerAuth(apiKey),
  });

  if (!res.ok) {
    const errorDetails =
      typeof res.data === "object" && res.data !== null && "message" in res.data
        ? (res.data as any).message
        : JSON.stringify(res.data);
    const is404 = res.status === 404;
    throw new Error(
      `Render service lookup failed for ${serviceId} (HTTP ${res.status}): ${is404 ? "configuration_error - " : ""}${errorDetails}`
    );
  }

  // Try to fetch deploys to calculate last deploy status and monthly free build minutes usage
  let deployStatus = "unknown";
  let monthlyBuildMinutes = 0;
  // বাংলা মন্তব্য (#1208): বিল্ড-উইন্ডো পেজ-ক্যাপে (BUILD_WINDOW_MAX_PAGES) কাটা পড়লে
  // মাস-টু-ডেট যোগ অসম্পূর্ণ — #2811 প্রমাণ করেছে কাটা উইন্ডো ভুল "safe posture" দেখায়।
  // সেটি আর নীরবে লুকানো যাবে না — কলার truncated সত্য পাবে।
  let buildWindowTruncated = false;
  const FREE_BUILD_MINUTES_LIMIT = 500; // Render Free Tier limit per account: 500 build minutes/month

  try {
    // #2811 window class: cursor-paginate until the month window is saturated
    // instead of reading a fixed 20-deploy first page. A truncated window
    // under-counts month-to-date burn during retry-fail months and moves the
    // counter DOWN as old builds scroll out — freeLimitRemaining (derived from
    // the same variable) then rises by exactly that amount, the "ledger
    // correction" exact-mirror signature #2811 documented.
    const monthStart = monthStartUtc(new Date());
    let totalSeconds = 0;
    let after: string | undefined;
    let windowComplete = false;
    for (let page = 0; page < BUILD_WINDOW_MAX_PAGES; page++) {
      const cursor = after ? `&after=${encodeURIComponent(after)}` : "";
      const deploysRes = await httpRequest(
        `${BASE_URL}/services/${serviceId}/deploys?limit=${BUILD_WINDOW_PAGE_SIZE}${cursor}`,
        { headers: bearerAuth(apiKey) },
      );
      const items = Array.isArray(deploysRes.data) ? deploysRes.data : [];
      if (page === 0 && items.length > 0) {
        deployStatus = unwrapDeploy(items[0]).status ?? "unknown";
      }
      const summed = sumMonthBuildSeconds(items, monthStart);
      totalSeconds += summed.totalSeconds;
      if (windowSaturated(items, monthStart)) { windowComplete = true; break; }
      after = nextCursor(items);
      if (!after) { windowComplete = true; break; }
    }
    buildWindowTruncated = !windowComplete;
    monthlyBuildMinutes = Math.round((totalSeconds / 60) * 10) / 10;
  } catch (err) {
    console.error(err instanceof Error ? err.name : "error");
    // বাংলা মন্তব্য (#1208): মাঝপথে ব্যর্থ হলে যোগটি অবশ্যই অসম্পূর্ণ — সৎ সিগন্যাল।
    buildWindowTruncated = true;
  }

  const freeLimitRemaining = Math.max(0, FREE_BUILD_MINUTES_LIMIT - monthlyBuildMinutes);
  const freeLimitExhausted = monthlyBuildMinutes >= FREE_BUILD_MINUTES_LIMIT;

  return {
    service: res.data,
    lastDeployStatus: deployStatus,
    monthlyBuildMinutes,
    buildWindowTruncated,
    freeLimitRemaining,
    freeLimitExhausted,
    freeLimitLimit: FREE_BUILD_MINUTES_LIMIT,
  };
}

/**
 * Latest deploy metadata + REAL build logs for that deploy window.
 *
 * Previously this stub returned deploy metadata only, with the (wrong)
 * assumption that Render's v1 REST API has no logs endpoint. It now calls
 * GET /v1/logs (type=build) over the deploy window (deploy createdAt, capped
 * at the last 30 minutes). The output shape is additive/backward compatible:
 * `message` and `latestDeploy` keep their meaning; `buildLogs` is new and
 * `buildLogsError` is set when the log query fails while deploy metadata
 * remains available (deploy status must never be hidden by a log failure).
 */
export async function getDeployLogs(accountId: string, serviceId: string): Promise<unknown> {
  const apiKey = getApiKey(accountId, serviceId);

  // First, get the latest deploy
  const deploysRes = await httpRequest(`${BASE_URL}/services/${serviceId}/deploys?limit=1`, {
    headers: bearerAuth(apiKey),
  });
  const deploys = deploysRes.data;
  if (!Array.isArray(deploys) || deploys.length === 0) {
    throw new Error(apiErrorMessage(deploys, "No deploys found for this service"));
  }

  const deploy = deploys[0].deploy;

  // Real build logs via GET /v1/logs (type=build). Window: from the deploy's
  // createdAt (capped at the last 30 minutes so old deploys stay bounded) to now.
  let buildLogs: RenderLogEntry[] = [];
  let buildLogsError: string | null = null;
  try {
    const createdAt = typeof deploy?.createdAt === "string" ? Date.parse(deploy.createdAt) : NaN;
    const windowStart = Number.isFinite(createdAt)
      ? new Date(Math.max(createdAt, Date.now() - DEPLOY_LOG_WINDOW_MS)).toISOString()
      : new Date(Date.now() - DEPLOY_LOG_WINDOW_MS).toISOString();
    const result = await listLogs(accountId, serviceId, {
      type: "build",
      startTime: windowStart,
      limit: MAX_LOG_LIMIT,
    });
    buildLogs = result.logs;
  } catch (err) {
    buildLogsError = (err as Error).message;
  }

  return {
    message: "Latest deploy metadata + real build logs (GET /v1/logs, type=build).",
    latestDeploy: deploy,
    buildLogs,
    ...(buildLogsError ? { buildLogsError } : {}),
  };
}

export async function getEnvVarKeys(accountId: string, serviceId: string): Promise<string[]> {
  return (await getServiceEnvVars(accountId, serviceId, true)) as string[];
}

/**
 * Fetch and normalize the latest Render deploy. Provider health alone is not
 * release evidence; callers need the deployed commit and deploy timestamps.
 */
export async function getLatestDeploy(
  accountId: string,
  serviceId: string,
): Promise<{
  serviceId: string;
  id: string | null;
  status: string | null;
  commitSha: string | null;
  createdAt: string | null;
  finishedAt: string | null;
}> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(`${BASE_URL}/services/${encodeURIComponent(serviceId)}/deploys?limit=1`, {
    headers: bearerAuth(apiKey),
  });
  if (!res.ok || !Array.isArray(res.data) || res.data.length === 0) {
    const is404 = res.status === 404;
    throw new Error(
      `Render deploy lookup failed for ${serviceId} (HTTP ${res.status}): ${is404 ? "configuration_error" : "no deployments found"}`
    );
  }
  const raw = res.data[0] && typeof res.data[0] === "object" ? res.data[0] as Record<string, unknown> : {};
  const deploy = raw.deploy && typeof raw.deploy === "object" ? raw.deploy as Record<string, unknown> : raw;
  const commit = deploy.commit && typeof deploy.commit === "object" ? deploy.commit as Record<string, unknown> : {};
  return {
    serviceId,
    id: typeof deploy.id === "string" ? deploy.id : null,
    status: typeof deploy.status === "string" ? deploy.status : null,
    commitSha: typeof commit.id === "string"
      ? commit.id
      : typeof commit.sha === "string"
        ? commit.sha
        : typeof deploy.commitId === "string"
          ? deploy.commitId
          : null,
    createdAt: typeof deploy.createdAt === "string" ? deploy.createdAt : null,
    finishedAt: typeof deploy.finishedAt === "string" ? deploy.finishedAt : null,
  };
}

/** Name-only view of one Render env var. The value never leaves this adapter. */
export interface RenderEnvVarName {
  key: string;
  /** True when Render holds a non-empty value for the key (the value itself is not returned). */
  hasValue: boolean;
}

/**
 * Lists a service's env var NAMES (never values).
 *
 * Owner policy (2026-12-04): Tower tools must not expose vault/env values. The
 * earlier version returned values through maskSecretValue(), a key-name +
 * value-shape heuristic; real secret shapes passed it unmasked (e.g. *_PASS,
 * *_PWD, BASIC_AUTH, Slack/Discord webhook URLs, Telegram bot tokens, Google
 * "AIza" keys, session cookies). Agents that need a credential must use a
 * server-side tool that uses it on their behalf, not read it.
 */
export async function getServiceEnvVars(
  accountId: string,
  serviceId: string,
  keysOnly: boolean = false,
): Promise<RenderEnvVarName[] | string[]> {
  const apiKey = getApiKey(accountId, serviceId);
  // Render caps `limit` at 100; 50 silently truncated larger services.
  const res = await httpRequest(`${BASE_URL}/services/${encodeURIComponent(serviceId)}/env-vars?limit=100`, {
    headers: bearerAuth(apiKey),
  });
  if (!res.ok || !Array.isArray(res.data)) {
    const errorMsg =
      res.data && typeof res.data === "object" && "message" in (res.data as Record<string, unknown>)
        ? String((res.data as Record<string, unknown>).message)
        : `Failed to fetch env vars (HTTP ${res.status})`;
    throw new Error(`Render API error: ${redactSecretsInText(errorMsg)}`);
  }
  const names: RenderEnvVarName[] = [];
  for (const item of res.data as any[]) {
    const key = item?.envVar?.key;
    if (typeof key !== "string" || key === "") continue;
    names.push({ key, hasValue: typeof item.envVar.value === "string" && item.envVar.value !== "" });
  }
  return keysOnly ? names.map((n) => n.key) : names;
}

/**
 * বাংলা (২০২৬-১২-৩০, env-set HITL): একটি env var-এর RAW মান — শুধু adapter-এর
 * ভিতরে rollback capture-এর জন্য (actions.ts-এর executeFn closure)। কোনো tool
 * এই ফাংশন সরাসরি ডাকে না / মান ফেরত দেয় না — owner policy (মান কখনো Tower-এর
 * বাইরে নয়) অক্ষত। undefined = key সেট নেই।
 */
export async function getServiceEnvVarValue(
  accountId: string,
  serviceId: string,
  key: string,
): Promise<string | undefined> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(`${BASE_URL}/services/${encodeURIComponent(serviceId)}/env-vars?limit=100`, {
    headers: bearerAuth(apiKey),
  });
  if (!res.ok || !Array.isArray(res.data)) {
    throw new Error(`Render API error fetching env vars (HTTP ${res.status})`);
  }
  for (const item of res.data as any[]) {
    if (item?.envVar?.key === key) {
      return typeof item.envVar.value === "string" ? item.envVar.value : undefined;
    }
  }
  return undefined;
}

/** Set (create-or-update) one env var. Value goes to Render only — never logged/returned here. */
export async function setServiceEnvVar(
  accountId: string,
  serviceId: string,
  key: string,
  value: string,
): Promise<void> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(
    `${BASE_URL}/services/${encodeURIComponent(serviceId)}/env-vars/${encodeURIComponent(key)}`,
    { method: "PUT", headers: bearerAuth(apiKey), body: { value } },
  );
  if (!res.ok) {
    const errorMsg =
      res.data && typeof res.data === "object" && "message" in (res.data as Record<string, unknown>)
        ? String((res.data as Record<string, unknown>).message)
        : `Failed to set env var (HTTP ${res.status})`;
    throw new Error(redactSecretsInText(errorMsg));
  }
}

/** Delete one env var (rollback path). 404 = already absent — idempotent success. */
export async function deleteServiceEnvVar(
  accountId: string,
  serviceId: string,
  key: string,
): Promise<void> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(
    `${BASE_URL}/services/${encodeURIComponent(serviceId)}/env-vars/${encodeURIComponent(key)}`,
    { method: "DELETE", headers: bearerAuth(apiKey) },
  );
  if (!res.ok && res.status !== 404) {
    throw new Error(`Failed to delete env var (HTTP ${res.status})`);
  }
}

/**
 * বাংলা (deploy-preview, ২০২৬-১২-৩০): dry_run preview-এর জন্য হালকা service সারসংক্ষেপ —
 * নাম/type/branch/repo/raw ফিল্ড থেকে defensively বাছাই (Render-এর shape account অনুযায়ী
 * বদলায়)। কোনো secret/env ফিল্ড কখনো অন্তর্ভুক্ত নয়।
 */
export async function getServiceSummary(
  accountId: string,
  serviceId: string,
): Promise<{ id: string; name: string | null; type: string | null; branch: string | null; repo: string | null; autoDeploy: string | null }> {
  const apiKey = getApiKey(accountId, serviceId);
  const res = await httpRequest(`${BASE_URL}/services/${encodeURIComponent(serviceId)}`, {
    headers: bearerAuth(apiKey),
  });
  if (!res.ok || !res.data || typeof res.data !== "object") {
    throw new Error(`Render service lookup failed (HTTP ${res.status})`);
  }
  const svc = res.data as Record<string, unknown>;
  const str = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);
  return {
    id: serviceId,
    name: str(svc.name),
    type: str(svc.type),
    branch: str(svc.branch),
    repo: str(svc.repo),
    autoDeploy: str(svc.autoDeploy),
  };
}

