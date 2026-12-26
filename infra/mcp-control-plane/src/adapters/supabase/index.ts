import { buildAccountRegistry } from "../../registry/account.registry.js";
import { httpRequest, bearerAuth, type HttpResponse } from "../../lib/http.js";
import {
  assertReadableSupabaseTable,
  redactSensitiveRowFields,
  resolveTenantScopedFilter,
  sanitizePostgrestFilter,
  validatePostgrestSelect,
  validateSupabaseTableName,
} from "./security.js";

// বাংলা মন্তব্য (#1182): export করা হলো যাতে src/learning/learning_gate.ts একই
// key-chain রেজোলিউশন (rotation-সহনশীল) পুনর্ব্যবহার করতে পারে, নতুন করে
// ডুপ্লিকেট না করে — getHealth-এর মতোই "supabase-primary" অ্যাকাউন্ট থেকে
// service_role কী (keyChain-এর প্রথম এন্ট্রি) পায়।
export function getSupabaseConfig(accountId: string) {
  const accounts = buildAccountRegistry();
  const account = accounts.find((a) => a.id === accountId && a.provider === "supabase");
  if (!account) throw new Error(`Supabase account not found: ${accountId}`);
  if (!account.available) throw new Error(`Supabase account is not configured/available: ${accountId}`);

  const url = account.url;
  if (!url) throw new Error(`Missing Supabase URL in env for: ${accountId}`);

  // বাংলা মন্তব্য (root-fix): আগে শুধু প্রথম পাওয়া একটি key নেওয়া হতো — key rotate
  // হলে (legacy JWT keys disabled → sb_publishable_/sb_secret_) টাওয়ার চিরকাল
  // "degraded" দেখাত, কারণ স্টেল key-ই ব্যবহৃত হতো। এখন পুরো key-chain (priority
  // অনুযায়ী) রিটার্ন করা হয় — getHealth প্রতিটি key প্রোব করবে, প্রথম সফল key-তেই
  // থামবে। এতে key ঘূর্ণন (rotation) স্বয়ংক্রিয়ভাবে সহ্য হয় — কাল্পনিক degraded
  // অ্যালার্ট আর ফিরবে না।
  const refs = [account.apiKeyRef, ...(account.apiKeyRefs ?? [])];
  const keyChain: { ref: string; key: string }[] = [];
  for (const ref of refs) {
    const key = process.env[ref] ?? "";
    if (key) keyChain.push({ ref, key });
  }
  if (keyChain.length === 0) throw new Error(`Missing Supabase Key in env for: ${accountId}`);
  // বাংলা মন্তব্য: পুরনো কলারগুলোর (getAuthUsers, getDatabaseSchema, readTable ইত্যাদি)
  // জন্য backward-compat হিসেবে প্রথম কী সহ রাখা — একই কন্ট্র্যাক্ট, ভাঙা কলার নেই।
  return { url, keyChain, apiKey: keyChain[0].key };
}

export function supabaseHeaders(apiKey: string) {
  return {
    apikey: apiKey,
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
  };
}

export async function getHealth(accountId: string): Promise<unknown> {
  const { url, keyChain } = getSupabaseConfig(accountId);

  // বাংলা মন্তব্য (root-fix): key-chain fallback — প্রতিটি env-key ক্রমান্বয়ে প্রোব।
  // আগের কোড একটিমাত্র key চেষ্টা করত; ওই key প্রত্যাখ্যাত (rotate/disabled) হলে
  // res.ok=false → চিরকাল "degraded", অথচ সার্ভিস নিজে সুস্থ (Supabase mgmt API:
  // ACTIVE_HEALTHY, সব সাব-সার্ভিস healthy)। মানে টাওয়ার ভুল অ্যালার্ট দিচ্ছিল।
  let lastStatus = 0;
  let lastLatencyMs = 0;
  let lastKeyRef = "";
  let workingKey = "";
  let workingRes: HttpResponse | null = null;
  let rootMetadataDisabled = false;
  for (const { ref, key } of keyChain) {
    // বাংলা মন্তব্য: PostgREST root endpoint প্রোব — প্রথম সফল key-তেই থামা
    const attempt = await httpRequest(`${url}/rest/v1/`, {
      headers: supabaseHeaders(key),
      retries: 1,
    });
    lastStatus = attempt.status;
    lastLatencyMs = attempt.latencyMs;
    lastKeyRef = ref;
    if (attempt.ok) {
      workingKey = key;
      workingRes = attempt;
      break;
    }
    // বাংলা মন্তব্য (#1032): প্রোডাকশনে রুট OpenAPI মেটাডেটা ডিজেবল (PGRST126) থাকলে
    // `_health_check` টেবিল প্রোব করে প্রকৃত ডাটাবেস ও PostgREST স্বাস্থ্য যাচাই।
    if (isPostgrestMetadataDisabled(attempt)) {
      rootMetadataDisabled = true;
      const hcAttempt = await httpRequest(`${url}/rest/v1/_health_check?select=*&limit=1`, {
        headers: supabaseHeaders(key),
        retries: 0,
        timeoutMs: 6000,
      });
      lastStatus = hcAttempt.status;
      lastLatencyMs = attempt.latencyMs + hcAttempt.latencyMs;
      if (hcAttempt.ok) {
        workingKey = key;
        workingRes = hcAttempt;
        break;
      }
    }
    // বাংলা মন্তব্য: 401/403 → key প্রত্যাখ্যাত, পরের key-তে যাওয়া অর্থবহ;
    // নেটওয়ার্ক/5xx হলে key বদলালে লাভ নেই — সাথে সাথেই থামুন (fail-honest)।
    if (lastStatus >= 500 || lastStatus === 0) break;
  }

  // বাংলা মন্তব্য: সৎ শ্রেণিবিন্যাস — key/config সমস্যা ≠ সার্ভিস-ডাউন।
  //   ok             → healthy
  //   401/403/404    → unknown (সার্ভিস জীবিত; টাওয়ারের credential/config সমস্যা —
  //                    outage নয়; HealthEngine "unknown"-কে failure-streak-এ গোনে
  //                    না, তাই স্টেল key আর কাল্পনিক incident/circuit-open তৈরি
  //                    করবে না) — evidence-এ সুনির্দিষ্ট প্রতিকার থাকে
  //   5xx            → degraded (PostgREST আপ কিন্তু ভুল উত্তর)
  //   নেটওয়ার্ক-থ্রো  → down (HealthEngine catch-path নিজেই হ্যান্ডেল করে)
  let status: "healthy" | "degraded" | "unknown" | "down";
  if (workingRes?.ok) status = "healthy";
  else if (lastStatus >= 500) status = "degraded";
  else if (lastStatus === 0) status = "down";
  else status = "unknown";

  // বাংলা মন্তব্য: key কাজ করলে db_health_diagnostics RPC থাকলে ডায়াগনস্টিকস
  // (largest tables, bloat, RLS, cache hit) যুক্ত করা
  let diagnostics: unknown = undefined;
  if (workingRes) {
    try {
      const rpcRes = await httpRequest(`${url}/rest/v1/rpc/db_health_diagnostics`, {
        method: "POST",
        headers: supabaseHeaders(workingKey),
        body: "{}",
      });
      if (rpcRes.ok) diagnostics = rpcRes.data;
    } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  }

  if (!workingRes) {
    const evidence =
      lastStatus === 401 || lastStatus === 403
        ? `Supabase reachable but API key rejected (HTTP ${lastStatus}) — SUPABASE_* key rotate করুন (legacy JWT keys disabled হলে sb_publishable_/sb_secret_ key ব্যবহার করুন)`
        : lastStatus === 404
          ? "Supabase reachable but REST path 404 — SUPABASE_URL যাচাই করুন"
          : lastStatus === 0
            ? "Supabase unreachable — network/DNS/timeout"
            : `Supabase returned HTTP ${lastStatus}`;
    return {
      status,
      latencyMs: lastLatencyMs,
      httpStatus: lastStatus,
      attemptedKeys: keyChain.map((k) => k.ref),
      lastKeyRef,
      version: "unknown",
      evidence,
    };
  }
  return {
    status: "healthy",
    latencyMs: lastLatencyMs,
    httpStatus: lastStatus,
    keyRef: lastKeyRef,
    version: ((workingRes.data as any) && !Array.isArray(workingRes.data) && (workingRes.data as any).version) || "unknown",
    ...(rootMetadataDisabled ? { rootMetadataDisabled: true, probeSource: "_health_check" } : {}),
    ...(diagnostics !== undefined ? { diagnostics } : {}),
  };
}

export async function getAuthUsers(accountId: string): Promise<unknown> {
  const { url, apiKey } = getSupabaseConfig(accountId);
  // Use the Auth Admin API to fetch users (requires service_role key)
  // Endpoint: GET /auth/v1/admin/users
  try {
    const res = await httpRequest(`${url}/auth/v1/admin/users`, {
      headers: supabaseHeaders(apiKey),
    });
    const users = (res.data as any).users || [];
    return {
      totalUsers: users.length,
      message: "Returned total users (paginated limit applies)",
    };
  } catch (err) {
    throw new Error(`Failed to fetch auth users: ${(err as Error).message}`);
  }
}

const CORE_PARITY_PROBE_TABLES = ["_health_check", "audit_logs", "mcp_audit_events", "agent_sessions", "ecosystem_decision_memory", "task_records", "ecosystem_tasks", "operational_tasks", "scheduled_tasks", "system_incidents", "system_alerts", "outbox_events", "run_events", "memories", "conversations", "system_config"] as const;

// বাংলা মন্তব্য (#1166): PostgREST root endpoint (`/rest/v1/`) দুইটি ভিন্ন কারণে
// প্রত্যাখ্যান করতে পারে, কোনোটাই আসল credential-সমস্যা নয়:
//   ১. PGRST126 — root OpenAPI মেটাডেটা এক্সপোজার বন্ধ (৪০৪)
//   ২. "Secret API key required" — এই প্রজেক্টে root endpoint শুধুই secret/
//      service_role কী-তে সীমাবদ্ধ, anon/publishable কী বৈধ হলেও এখানে ৪০১
//      পায় (লাইভ-যাচাই: একই publishable কী দিয়ে বাস্তব টেবিল কোয়েরি HTTP ২০০
//      দেয়) — আগে এই কারণটি শনাক্ত না হওয়ায় key-chain-এর প্রতিটি কী (এমনকি
//      বৈধ সেগুলোও) ৪০১ পেয়ে "unknown" রিপোর্ট করত, একটি মিথ্যা P0 অ্যালার্ম
//      তৈরি করেছিল (#1166)।
// দুটোরই প্রতিকার অভিন্ন: `_health_check` টেবিল প্রোব করে প্রকৃত স্বাস্থ্য যাচাই।
export function isPostgrestMetadataDisabled(res: HttpResponse): boolean {
  const raw = typeof res.data === "string" ? res.data : JSON.stringify(res.data ?? {});
  return /PGRST126|root endpoint metadata is disabled|secret api key required|only secret api keys/i.test(raw);
}

async function probeSchemaTablesWhenMetadataDisabled(
  url: string,
  apiKey: string,
  normalizedTable?: string,
): Promise<unknown> {
  // বাংলা মন্তব্য (#1031): PostgREST রুট OpenAPI মেটাডেটা ডিজেবল (PGRST126) থাকলে
  // সরাসরি হালকা HEAD/GET প্রোবের মাধ্যমে কোর টেবিলগুলোর বাস্তব উপস্থিতি যাচাই করা হয়।
  if (normalizedTable) {
    const singleRes = await httpRequest(
      `${url}/rest/v1/${encodeURIComponent(normalizedTable)}?select=*&limit=1`,
      { headers: supabaseHeaders(apiKey), retries: 0 },
    );
    if (singleRes.status === 401 || singleRes.status === 403) {
      throw new Error(`Unauthorized (HTTP ${singleRes.status}) while probing table '${normalizedTable}'`);
    }
    const bodyText = typeof singleRes.data === "string" ? singleRes.data : JSON.stringify(singleRes.data ?? {});
    if (singleRes.status === 404 || /PGRST205|could not find the table/i.test(bodyText)) {
      throw new Error(`Table not found in schema: ${normalizedTable}`);
    }
    if (!singleRes.ok) {
      throw new Error(`Failed to probe table '${normalizedTable}': HTTP ${singleRes.status}`);
    }
    const sampleRow = Array.isArray(singleRes.data) && singleRes.data.length > 0 && typeof singleRes.data[0] === "object"
      ? (redactSensitiveRowFields(singleRes.data[0]) as Record<string, unknown>)
      : {};
    const columns = Object.keys(sampleRow).map((name) => ({
      name,
      type: sampleRow[name] === null ? "unknown" : typeof sampleRow[name],
      nullable: true,
    }));
    return {
      table: normalizedTable,
      columns,
      source: "postgrest_table_probe",
      rootMetadataDisabled: true,
    };
  }

  const discovered: string[] = [];
  let unauthorizedCount = 0;
  let networkOrServerFailures = 0;
  const batchSize = 4;

  for (let i = 0; i < CORE_PARITY_PROBE_TABLES.length; i += batchSize) {
    const chunk = CORE_PARITY_PROBE_TABLES.slice(i, i + batchSize);
    const batch = await Promise.all(
      chunk.map(async (tbl) => {
        const r = await httpRequest(
          `${url}/rest/v1/${encodeURIComponent(tbl)}?select=*&limit=0`,
          { method: "GET", headers: supabaseHeaders(apiKey), retries: 0, timeoutMs: 5000 },
        );
        return { tbl, r };
      }),
    );
    for (const { tbl, r } of batch) {
      if (r.ok) {
        discovered.push(tbl);
      } else if (r.status === 401 || r.status === 403) {
        unauthorizedCount++;
      } else if (r.status === 0 || r.status >= 500) {
        networkOrServerFailures++;
      }
    }
  }

  if (discovered.length === 0 && unauthorizedCount > 0) {
    throw new Error("Unauthorized (HTTP 401/403): Supabase API key rejected during core-table parity probe");
  }
  if (discovered.length === 0 && networkOrServerFailures === CORE_PARITY_PROBE_TABLES.length) {
    throw new Error("Failed to fetch schema: core-table parity probes unreachable");
  }

  return {
    tables: discovered,
    source: "postgrest_table_probe",
    rootMetadataDisabled: true,
  };
}

export async function getDatabaseSchema(accountId: string, table?: string): Promise<unknown> {
  // বাংলা মন্তব্য (#1065 ও #1031): keyChain ফলব্যাক ও PGRST126 টেবিল-প্রোব ফলব্যাক সহ নিরাপদ স্কিমা পরিদর্শন।
  const normalizedTable = table ? assertReadableSupabaseTable(table) : undefined;
  const { url, keyChain } = getSupabaseConfig(accountId);
  let lastErr: unknown = null;

  for (const { key } of keyChain) {
    const headers = {
      ...supabaseHeaders(key),
      Accept: "application/openapi+json, application/json",
    };
    const res = await httpRequest(`${url}/rest/v1/`, {
      headers,
      retries: 1,
    });
    if (res.ok) {
      let spec: any = res.data ?? {};
      if (typeof spec === "string") {
        try {
          spec = JSON.parse(spec);
        } catch {
          spec = {};
        }
      }
      const definitions = spec.definitions ?? spec.components?.schemas ?? {};
      let tableNames = Object.keys(definitions).filter((k) => !k.startsWith("_"));
      if (tableNames.length === 0 && spec.paths && typeof spec.paths === "object") {
        tableNames = Object.keys(spec.paths)
          .filter((p) => p.startsWith("/") && p !== "/" && !p.startsWith("/rpc/"))
          .map((p) => p.slice(1));
      }
      if (!normalizedTable) {
        return { tables: tableNames, source: "openapi_root" };
      }
      const def = definitions[validateSupabaseTableName(normalizedTable)];
      if (!def) {
        throw new Error(`Table not found in schema: ${normalizedTable}`);
      }
      const props = def.properties ?? {};
      const columns = Object.keys(props).map((name) => ({
        name,
        type: props[name]?.type ?? "unknown",
        format: props[name]?.format,
        nullable: !(Array.isArray(def.required) && def.required.includes(name)),
      }));
      return { table: normalizedTable, columns, source: "openapi_root" };
    }

    if (isPostgrestMetadataDisabled(res)) {
      try {
        return await probeSchemaTablesWhenMetadataDisabled(url, key, normalizedTable);
      } catch (probeErr) {
        lastErr = probeErr;
        if (/Unauthorized/i.test((probeErr as Error).message)) {
          continue;
        }
        throw probeErr;
      }
    }

    lastErr = new Error(`Failed to fetch schema (HTTP ${res.status}): ${JSON.stringify(res.data)}`);
    if (res.status === 401 || res.status === 403) {
      continue;
    }
    break;
  }

  throw (lastErr instanceof Error ? lastErr : new Error("Failed to fetch schema"));
}
export async function readTable(
  accountId: string,
  table: string,
  select: string = "*",
  limit: number = 20,
  filter?: string
): Promise<unknown> {
  // বাংলা মন্তব্য (#1065): নেটওয়ার্ক কলের আগেই টেবিল ডিনাইলিস্ট, select ও filter ইনজেকশন যাচাই।
  const safeTable = assertReadableSupabaseTable(table);
  const safeSelect = validatePostgrestSelect(select);
  const safeFilter = resolveTenantScopedFilter(sanitizePostgrestFilter(filter), safeTable);
  const { url, apiKey } = getSupabaseConfig(accountId);
  const numericLimit = Number.isFinite(limit) ? Math.trunc(limit) : 20;
  const safeLimit = Math.min(Math.max(1, numericLimit), 100);
  let queryUrl = `${url}/rest/v1/${encodeURIComponent(safeTable)}?select=${encodeURIComponent(safeSelect)}&limit=${safeLimit}`;
  if (safeFilter) {
    queryUrl += `&${safeFilter}`;
  }

  const res = await httpRequest(queryUrl, {
    headers: supabaseHeaders(apiKey),
  });

  if (!res.ok) {
    throw new Error(`Supabase query failed: ${JSON.stringify(res.data)}`);
  }
  return redactSensitiveRowFields(res.data);
}


