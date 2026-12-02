#!/usr/bin/env tsx
/**
 * বাংলা মন্তব্য: #1065 রিগ্রেশন টেস্ট — Supabase read_table ও db.inspect-এ fail-closed RBAC,
 * সংবেদনশীল টেবিল ডিনাইলিস্ট, কলাম রিডাকশন, এবং PostgREST select/filter ইনজেকশন গার্ড যাচাই।
 */
import assert from "node:assert/strict";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";
import {
  assertReadableSupabaseTable,
  assertSupabaseToolAccess,
  redactSensitiveRowFields,
  sanitizePostgrestFilter,
  validatePostgrestSelect,
} from "./src/adapters/supabase/security.js";
import { readTable } from "./src/adapters/supabase/index.js";
import { registerSupabaseTools } from "./src/tools/supabase.tools.js";

type ToolHandler = (args: Record<string, unknown>) => Promise<{
  isError?: boolean;
  content: Array<{ type: string; text: string }>;
}>;

function captureTools(registerFn: (server: any) => Promise<void>): Promise<Map<string, ToolHandler>> {
  const handlers = new Map<string, ToolHandler>();
  const fakeServer = {
    tool(name: string, ...rest: unknown[]) {
      const handler = rest[rest.length - 1] as ToolHandler;
      handlers.set(name, handler);
    },
  };
  return registerFn(fakeServer).then(() => handlers);
}

const agentCtx: RequestContext = {
  role: "agent",
  authenticated: true,
  tenantBound: false,
};

const tenantAgentCtx: RequestContext = {
  role: "agent",
  authenticated: true,
  tenantBound: true,
  tenantId: "t-bd-01",
};

const viewerCtx: RequestContext = {
  role: "viewer",
  authenticated: true,
  tenantBound: false,
};

// ১. কন্টেক্সট অনুপস্থিত ও viewer রোলের জন্য fail-closed RBAC যাচাই
assert.match(assertSupabaseToolAccess("supabase.read_table", "agent") ?? "", /Forbidden/);
RequestContextStore.run(viewerCtx, () => {
  assert.match(assertSupabaseToolAccess("supabase.read_table", "agent") ?? "", /Forbidden/);
  assert.match(assertSupabaseToolAccess("db.inspect:auth_users", "admin") ?? "", /Forbidden/);
});
RequestContextStore.run(agentCtx, () => {
  assert.equal(assertSupabaseToolAccess("supabase.read_table", "agent"), null);
  assert.match(assertSupabaseToolAccess("db.inspect:auth_users", "admin") ?? "", /Forbidden/);
});

// ২. সংবেদনশীল টেবিল ডিনাইলিস্ট যাচাই
RequestContextStore.run(agentCtx, () => {
  for (const blocked of ["users", "api_keys", "user_keys", "sso_sessions", "browser_credentials"]) {
    assert.throws(() => assertReadableSupabaseTable(blocked), /Forbidden: table/);
  }
  assert.equal(assertReadableSupabaseTable("audit_logs"), "audit_logs");
});

// ৩. PostgREST select ও filter ইনজেকশন ব্লক যাচাই
assert.equal(validatePostgrestSelect("*"), "*");
assert.equal(validatePostgrestSelect("id, status, created_at"), "id,status,created_at");
assert.throws(() => validatePostgrestSelect("*,users(*)"), /embedded resource joins/);
assert.throws(() => validatePostgrestSelect("id,password_hash"), /sensitive credential columns/);

assert.equal(sanitizePostgrestFilter("status=eq.active&level=in.(info,warn)"), "status=eq.active&level=in.(info,warn)");
for (const malicious of [
  "limit=100000&select=*",
  "order=created_at.desc",
  "or=(id.eq.1,id.eq.2)",
  "users.email=eq.a@b.co",
  "api_key=like.sai_%",
  "status=eq.active#fragment",
  "status=eq.active\nlimit=999",
]) {
  assert.throws(() => sanitizePostgrestFilter(malicious), undefined, `Must reject malicious filter: ${malicious}`);
}

// ৪. রো-লেভেল সংবেদনশীল কলাম রিডাকশন যাচাই
const redacted = redactSensitiveRowFields([
  { id: 1, event: "login", password_hash: "h1", nested: { access_token: "t1", ok: true } },
]);
assert.equal(redacted[0].password_hash, "[REDACTED]");
assert.equal(redacted[0].nested.access_token, "[REDACTED]");
assert.equal(redacted[0].nested.ok, true);

// ৫. হ্যান্ডলার ও অ্যাডাপ্টার এন্ড-টু-এন্ড যাচাই (ডিনাইড কলে কোনো নেটওয়ার্ক কল হবে না)
const handlers = await captureTools(registerSupabaseTools);
const originalFetch = globalThis.fetch;
const prevUrl = process.env.SUPABASE_URL;
const prevKey = process.env.SUPABASE_SERVICE_ROLE_KEY;
let fetchCount = 0;
let lastRequestedUrl = "";

try {
  process.env.SUPABASE_URL = "https://supabase.example.invalid";
  process.env.SUPABASE_SERVICE_ROLE_KEY = "k-1";
  globalThis.fetch = async (input) => {
    fetchCount++;
    lastRequestedUrl = String(input);
    return new Response(
      JSON.stringify([{ id: "row-1", status: "active", secret_note: "top", tenant_id: "t-bd-01" }]),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  };

  // কন্টেক্সট ছাড়া কল ব্লক + ০ নেটওয়ার্ক রিকোয়েস্ট
  const noCtxRes = await handlers.get("supabase.read_table")!({
    accountId: "supabase-primary",
    table: "audit_logs",
  });
  assert.equal(noCtxRes.isError, true);
  assert.equal(fetchCount, 0, "Denied call must not issue upstream HTTP request");

  // এজেন্ট রোলে সংবেদনশীল users টেবিল ব্লক + ০ নেটওয়ার্ক রিকোয়েস্ট
  await RequestContextStore.run(agentCtx, async () => {
    const blockedTableRes = await handlers.get("db.inspect")!({
      action: "read_table",
      accountId: "supabase-primary",
      table: "users",
    });
    assert.equal(blockedTableRes.isError, true);
    assert.equal(fetchCount, 0);

    // এজেন্ট রোলে auth_users ব্লক + ০ নেটওয়ার্ক রিকোয়েস্ট
    const blockedAuthRes = await handlers.get("db.inspect")!({
      action: "auth_users",
      accountId: "supabase-primary",
    });
    assert.equal(blockedAuthRes.isError, true);
    assert.equal(fetchCount, 0);
  });

  // টেন্যান্ট-বাউন্ড এজেন্টের নিরাপদ রিড: tenant_id অটো-স্কোপ + কলাম রিডাকশন
  await RequestContextStore.run(tenantAgentCtx, async () => {
    const rows = (await readTable("supabase-primary", "audit_logs", "*", 25, "status=eq.active")) as Array<Record<string, unknown>>;
    assert.equal(fetchCount, 1);
    assert.match(lastRequestedUrl, /tenant_id=eq\.t-bd-01/);
    assert.equal(rows[0].secret_note, "[REDACTED]");

    // ক্রস-টেন্যান্ট ফিল্টার ওভাররাইড ব্লক
    await assert.rejects(
      () => readTable("supabase-primary", "audit_logs", "*", 10, "tenant_id=eq.other-tenant"),
      /cross-tenant/,
    );
  });
} finally {
  globalThis.fetch = originalFetch;
  if (prevUrl === undefined) delete process.env.SUPABASE_URL;
  else process.env.SUPABASE_URL = prevUrl;
  if (prevKey === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
  else process.env.SUPABASE_SERVICE_ROLE_KEY = prevKey;
}

console.log("✅ test_supabase_security (#1065): all RBAC, denylist, redaction & filter-injection checks passed!");
