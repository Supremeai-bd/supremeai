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
import { readTable, getDatabaseSchema } from "./src/adapters/supabase/index.js";
import { probeSchemaParity } from "./src/diagnostics/dependency_graph.js";
import { insertRow, updateRows } from "./src/adapters/supabase/actions.js";
import { registerSupabaseTools } from "./src/tools/supabase.tools.js";
import { registerKnowledgeTools } from "./src/tools/knowledge.tools.js";
import { registerRenderTools, assertRenderAccess } from "./src/tools/render.tools.js";
import { classifyToolCapability, toolAccessError } from "./src/policy/mcp-access.js";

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

// ── ৬. #1082: জেনেরিক Supabase রাইট টুলের কেন্দ্রীয় ও ডিরেক্ট RBAC, টেবিল allowlist ও টেন্যান্ট আইসোলেশন ──
assert.equal(classifyToolCapability("supabase_insert").dataClassification, "secret");
assert.equal(classifyToolCapability("supabase_update").dataClassification, "secret");
assert.match(toolAccessError("supabase_insert") ?? "", /denied|context|authentication/i);
RequestContextStore.run(agentCtx, () => {
  assert.match(toolAccessError("supabase_insert") ?? "", /admin|denied|Forbidden/i);
  assert.match(toolAccessError("supabase_update") ?? "", /admin|denied|Forbidden/i);
});

const tenantAdminCtx: RequestContext = {
  role: "admin",
  authenticated: true,
  tenantBound: true,
  tenantId: "t-admin-42",
};

const globalAdminCtx: RequestContext = {
  role: "admin",
  authenticated: true,
  tenantBound: false,
  isGlobalAdmin: true,
};

const knowledgeHandlers = await captureTools(registerKnowledgeTools);
let writeFetchCount = 0;
let lastWriteUrl = "";
let lastWriteBody = "";

try {
  process.env.SUPABASE_URL = "https://supabase.example.invalid";
  process.env.SUPABASE_SERVICE_ROLE_KEY = "k-1";
  globalThis.fetch = async (input, init) => {
    writeFetchCount++;
    lastWriteUrl = String(input);
    lastWriteBody = String(init?.body ?? "");
    return new Response(
      JSON.stringify([{ id: "bp-1", title: "safe", tenant_id: "t-admin-42", secret_col: "hide" }]),
      { status: 201, headers: { "content-type": "application/json" } },
    );
  };

  // কন্টেক্সট অনুপস্থিত ও এজেন্ট রোলে রাইট ব্লক — ০ আপস্ট্রিম রিকোয়েস্ট
  const noCtxInsert = await knowledgeHandlers.get("supabase.insert")!({
    accountId: "supabase-primary",
    table: "best_practices",
    data: { title: "x" },
  });
  assert.equal(noCtxInsert.isError, true);
  assert.equal(writeFetchCount, 0);

  await assert.rejects(() => insertRow("supabase-primary", "best_practices", { title: "x" }), /Forbidden/);
  assert.equal(writeFetchCount, 0);

  await RequestContextStore.run(agentCtx, async () => {
    const agentInsert = await knowledgeHandlers.get("supabase.insert")!({
      accountId: "supabase-primary",
      table: "best_practices",
      data: { title: "x" },
    });
    assert.equal(agentInsert.isError, true);
    const agentUpdate = await knowledgeHandlers.get("supabase.update")!({
      accountId: "supabase-primary",
      table: "best_practices",
      data: { title: "y" },
      filter: "id=eq.1",
    });
    assert.equal(agentUpdate.isError, true);
    assert.equal(writeFetchCount, 0, "Agent-role writes must be blocked before upstream call");
  });

  // অ্যাডমিন রোলেও allowlist-বহির্ভূত টেবিল (users/api_keys) এবং সংবেদনশীল কলাম ব্লক — ০ রিকোয়েস্ট
  await RequestContextStore.run(globalAdminCtx, async () => {
    await assert.rejects(() => insertRow("supabase-primary", "users", { email: "a@b.co" }), /allowlist/);
    await assert.rejects(() => insertRow("supabase-primary", "best_practices", { api_key: "x" }), /credential fields/);
    await assert.rejects(() => updateRows("supabase-primary", "best_practices", { title: "y" }, ""), /non-empty/);
    assert.equal(writeFetchCount, 0);
  });

  // টেন্যান্ট-বাউন্ড অ্যাডমিন: ক্রস-টেন্যান্ট মিউটেশন ব্লক, বৈধ রাইটে নিজস্ব tenant_id বাধ্যতামূলক
  await RequestContextStore.run(tenantAdminCtx, async () => {
    await assert.rejects(
      () => insertRow("supabase-primary", "best_practices", { title: "x", tenant_id: "other-tenant" }),
      /cross-tenant/,
    );
    assert.equal(writeFetchCount, 0);

    const ins = (await insertRow("supabase-primary", "best_practices", { title: "clean" })) as {
      inserted: number;
      row: Record<string, unknown>;
    };
    assert.equal(writeFetchCount, 1);
    assert.equal(JSON.parse(lastWriteBody).tenant_id, "t-admin-42");
    assert.equal(ins.row.secret_col, "[REDACTED]");

    await updateRows("supabase-primary", "best_practices", { title: "updated" }, "id=eq.bp-1");
    assert.equal(writeFetchCount, 2);
    assert.match(lastWriteUrl, /id=eq\.bp-1&tenant_id=eq\.t-admin-42/);
  });
} finally {
  globalThis.fetch = originalFetch;
  if (prevUrl === undefined) delete process.env.SUPABASE_URL;
  else process.env.SUPABASE_URL = prevUrl;
  if (prevKey === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
  else process.env.SUPABASE_SERVICE_ROLE_KEY = prevKey;
}

console.log("✅ test_supabase_security (#1082): all generic write RBAC, allowlist & tenant-isolation checks passed!");

// ── ৭. #1031: PostgREST PGRST126 (Root endpoint metadata disabled) হলে কোর টেবিল প্রোব ফলব্যাক যাচাই ──
try {
  process.env.SUPABASE_URL = "https://xtvkltzmberxekoamala.supabase.invalid";
  process.env.SUPABASE_SERVICE_ROLE_KEY = "k-1";
  const presentTables = new Set([
    "_health_check",
    "audit_logs",
    "agent_sessions",
    "task_records",
    "system_incidents",
    "memories",
  ]);
  globalThis.fetch = async (input, init) => {
    const urlStr = String(input);
    if (urlStr.endsWith("/rest/v1/")) {
      return new Response(
        JSON.stringify({ code: "PGRST126", details: null, hint: null, message: "Root endpoint metadata is disabled" }),
        { status: 404, headers: { "content-type": "application/json" } },
      );
    }
    const m = urlStr.match(/\/rest\/v1\/([a-z0-9_]+)\?/);
    const tbl = m ? m[1] : "";
    if (urlStr.includes("limit=0")) {
      return new Response("[]", {
        status: presentTables.has(tbl) ? 200 : 404,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(JSON.stringify([{ id: "1", event: "ok" }]), {
      status: presentTables.has(tbl) ? 200 : 404,
      headers: { "content-type": "application/json" },
    });
  };

  const parityCheck = await probeSchemaParity("api", getDatabaseSchema);
  assert.equal(parityCheck.status, "pass", "PGRST126 must fall back to core table probes and PASS when core domains exist");
  assert.equal(parityCheck.details?.probeSource, "postgrest_table_probe");
  assert.equal(parityCheck.details?.rootMetadataDisabled, true);

  // কোনো কোর ডোমেইন আসলেই অনুপস্থিত থাকলে সৎভাবে fail করতে হবে
  presentTables.delete("audit_logs");
  const missingCoreParity = await probeSchemaParity("api", getDatabaseSchema);
  assert.equal(missingCoreParity.status, "fail");
  assert.deepEqual(missingCoreParity.details?.missingCoreTables, ["audit_logs"]);
} finally {
  globalThis.fetch = originalFetch;
  if (prevUrl === undefined) delete process.env.SUPABASE_URL;
  else process.env.SUPABASE_URL = prevUrl;
  if (prevKey === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
  else process.env.SUPABASE_SERVICE_ROLE_KEY = prevKey;
}

console.log("✅ test_supabase_security (#1031): PGRST126 schema-parity fallback verified!");

// ── ৮. #1067: Render MCP টুলগুলোতে কন্টেক্সট অনুপস্থিত বা আনঅথেন্টিকেটেড থাকলে fail-closed যাচাই ──
const renderHandlers = await captureTools(registerRenderTools);
assert.match(assertRenderAccess("render.get_env_vars", "admin") ?? "", /Forbidden/);
assert.match(assertRenderAccess("render.list_services", "agent") ?? "", /Forbidden/);

let renderFetchCount = 0;
try {
  globalThis.fetch = async () => {
    renderFetchCount++;
    return new Response("[]", { status: 200, headers: { "content-type": "application/json" } });
  };

  for (const [toolName, args] of [
    ["render.manage", { action: "list_services", accountId: "render-primary" }],
    ["render.list_services", { accountId: "render-primary" }],
    ["render.service_health", { accountId: "render-primary", serviceId: "srv-1" }],
    ["render.get_logs", { accountId: "render-primary", serviceId: "srv-1" }],
    ["render.get_env_vars", { accountId: "render-primary", serviceId: "srv-1" }],
    ["render.get_env_var_keys", { accountId: "render-primary", serviceId: "srv-1" }],
  ] as const) {
    const noCtxRes = await renderHandlers.get(toolName)!(args as Record<string, unknown>);
    assert.equal(noCtxRes.isError, true, `${toolName} must fail closed when RequestContextStore is absent`);
    assert.match(noCtxRes.content[0].text, /Forbidden/);

    await RequestContextStore.run(
      { role: "admin", authenticated: false, tenantBound: false },
      async () => {
        const unauthRes = await renderHandlers.get(toolName)!(args as Record<string, unknown>);
        assert.equal(unauthRes.isError, true, `${toolName} must fail closed when authenticated=false`);
      },
    );
  }

  // এজেন্ট রোলে `render.get_env_vars` এবং `render.get_env_var_keys` ব্লক থাকতে হবে
  await RequestContextStore.run(agentCtx, async () => {
    const envRes = await renderHandlers.get("render.get_env_vars")!({
      accountId: "render-primary",
      serviceId: "srv-1",
    });
    assert.equal(envRes.isError, true);
    const keysRes = await renderHandlers.get("render.get_env_var_keys")!({
      accountId: "render-primary",
      serviceId: "srv-1",
    });
    assert.equal(keysRes.isError, true);
  });

  assert.equal(renderFetchCount, 0, "Denied Render tool invocations must perform zero upstream requests");

  // অ্যাডমিন রোলে `assertRenderAccess` পাস করে
  RequestContextStore.run(globalAdminCtx, () => {
    assert.equal(assertRenderAccess("render.get_env_vars", "admin"), null);
    assert.equal(assertRenderAccess("render.list_services", "agent"), null);
  });
} finally {
  globalThis.fetch = originalFetch;
}

console.log("✅ test_supabase_security (#1067): Render MCP fail-closed RBAC checks passed!");
