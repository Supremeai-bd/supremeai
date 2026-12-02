import { buildAccountRegistry } from "../../registry/account.registry.js";
import { httpRequest } from "../../lib/http.js";
import {
  assertSupabaseToolAccess,
  assertWritableSupabaseTable,
  prepareTenantIsolatedWritePayload,
  redactSensitiveRowFields,
  resolveTenantScopedFilter,
  sanitizePostgrestFilter,
} from "./security.js";

/**
 * বাংলা মন্তব্য (#1082): Supabase জেনেরিক রাইট অ্যাকশন।
 * সার্ভারের `SUPABASE_SERVICE_ROLE_KEY` থাকলে PostgREST RLS কার্যকর সীমানা নয়;
 * তাই এখানে ডিরেক্ট ও গভার্নড উভয় পাথেই fail-closed Admin RBAC, টেবিল allowlist,
 * সংবেদনশীল কলাম ব্লক এবং টেন্যান্ট আইসোলেশন নেটওয়ার্ক কলের আগেই যাচাই করা হয়।
 */

function getSupabaseWriteConfig(accountId: string) {
  const accounts = buildAccountRegistry();
  const account = accounts.find((a) => a.id === accountId && a.provider === "supabase");
  if (!account) throw new Error(`Supabase account not found: ${accountId}`);
  if (!account.available) throw new Error(`Supabase account is not configured/available: ${accountId}`);
  // বাংলা মন্তব্য (#1082): প্রথমে রেজিস্টার্ড কম-অধিকারের কী (যেমন SUPABASE_ANON_KEY / SUPABASE_KEY) থাকলে তা প্রাধান্য পায়;
  // অন্যথায় রেজিস্টার্ড অ্যাকাউন্ট কী ব্যবহৃত হয় (টুল-স্তরে ইতিমধ্যেই Admin RBAC ও টেবিল allowlist যাচাইকৃত)।
  const refs = [...(account.apiKeyRefs ?? []), account.apiKeyRef];
  let apiKey = "";
  for (const ref of refs) {
    const val = process.env[ref]?.trim();
    if (val) {
      apiKey = val;
      break;
    }
  }
  const url = account.url;
  if (!apiKey || !url) throw new Error(`Missing Supabase URL or Key in env for: ${accountId}`);
  return { url, apiKey };
}

function supabaseHeaders(apiKey: string) {
  return {
    apikey: apiKey,
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
    Prefer: "return=representation",
  };
}

export async function insertRow(
  accountId: string,
  table: string,
  data: Record<string, unknown>,
): Promise<unknown> {
  const denial = assertSupabaseToolAccess("supabase.insert", "admin");
  if (denial) throw new Error(denial);

  const safeTable = assertWritableSupabaseTable(table);
  const safePayload = prepareTenantIsolatedWritePayload(data, "insert");
  const { url, apiKey } = getSupabaseWriteConfig(accountId);

  const res = await httpRequest(`${url}/rest/v1/${encodeURIComponent(safeTable)}`, {
    method: "POST",
    headers: supabaseHeaders(apiKey),
    body: safePayload,
    timeoutMs: 12_000,
  });
  if (!res.ok) {
    throw new Error(`Supabase insert failed (${res.status}): ${JSON.stringify(res.data).slice(0, 400)}`);
  }
  const rawRow = Array.isArray(res.data) ? res.data[0] : res.data;
  return { inserted: 1, row: redactSensitiveRowFields(rawRow) };
}

export async function updateRows(
  accountId: string,
  table: string,
  data: Record<string, unknown>,
  filter: string,
): Promise<unknown> {
  const denial = assertSupabaseToolAccess("supabase.update", "admin");
  if (denial) throw new Error(denial);

  const safeTable = assertWritableSupabaseTable(table);
  const safePayload = prepareTenantIsolatedWritePayload(data, "update");
  const safeFilter = resolveTenantScopedFilter(
    sanitizePostgrestFilter(filter, { requireNonEmpty: true }),
  );
  const { url, apiKey } = getSupabaseWriteConfig(accountId);

  const res = await httpRequest(`${url}/rest/v1/${encodeURIComponent(safeTable)}?${safeFilter}`, {
    method: "PATCH",
    headers: supabaseHeaders(apiKey),
    body: safePayload,
    timeoutMs: 12_000,
  });
  if (!res.ok) {
    throw new Error(`Supabase update failed (${res.status}): ${JSON.stringify(res.data).slice(0, 400)}`);
  }
  return {
    updated: Array.isArray(res.data) ? res.data.length : 1,
    rows: redactSensitiveRowFields(res.data),
  };
}
