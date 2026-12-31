import { RequestContextStore, roleRank, type UserRole } from "../../policy/auth.context.js";
import { taskStepUpDenial } from "../../policy/task_step_up.js";
// বাংলা মন্তব্য (#1065 ও #1082): Supabase service_role কী ব্যবহার করলে PostgREST RLS বাইপাস হয়।
// তাই MCP Tower স্তরে fail-closed RBAC, সংবেদনশীল টেবিল/কলাম ডিনাইলিস্ট, টেন্যান্ট আইসোলেশন
// এবং PostgREST select/filter ইনজেকশন গার্ড একক কেন্দ্রে বলবৎ করা হলো।
const IDENTIFIER_RE = /^[a-z_][a-z0-9_]{0,62}$/;
const SENSITIVE_COLUMN_RE =
  /(password|passkey|secret|token|api_?key|private_?key|encrypted|credential|totp|recovery_code|jwt|cookie|session_key|auth_code|key_hash)/i;
const RESERVED_FILTER_KEYS = new Set([
  "select", "limit", "offset", "order", "columns", "on_conflict", "and", "or", "not.and", "not.or",
]);
const ALLOWED_FILTER_OPS = new Set([
  "eq", "neq", "gt", "gte", "lt", "lte", "like", "ilike", "is", "in",
]);
export const SENSITIVE_SUPABASE_TABLES: ReadonlySet<string> = new Set([
  "users", "api_keys", "api_key_events", "api_key_usage", "user_keys", "user_contributed_api_keys",
  "user_passkeys", "refresh_tokens", "sso_configs", "sso_sessions", "browser_credentials",
  "target_platform_credentials", "secret_rotations", "supremeai_connections", "mcp_clients",
  "mcp_tenants", "customers", "credit_wallets", "credit_ledger", "user_wallets",
  "transaction_ledger", "trading_portfolio", "hitl_approvals",
]);
export const WRITABLE_KNOWLEDGE_TABLES: ReadonlySet<string> = new Set([
  "best_practices", "ai_decision_candidates", "prompt_candidates",
  "knowledge_base", "learned_facts", "ecosystem_learning_opportunities",
]);
export function assertSupabaseToolAccess(toolName: string, minRole: UserRole): string | null {
  const store = RequestContextStore.get();
  if (!store || store.authenticated === false) return `Forbidden: tool '${toolName}' requires an authenticated '${minRole}' session context (fail-closed).`;
  if (roleRank(store.role) < roleRank(minRole)) return `Forbidden: tool '${toolName}' requires '${minRole}' role or higher (current role: '${store.role}').`;
  if (store.tenantBound && !store.isGlobalAdmin && !store.tenantId?.trim()) return `Forbidden: tenant-bound caller invoking '${toolName}' is missing a verified tenantId.`;
  // বাংলা (owner directive 2026-12-15): admin-tier কাজে task-wise ২য় যাচাই।
  return taskStepUpDenial({ toolName, minRole, role: store.role, clientId: store.clientId });
}
export function isSensitiveColumnName(column: string): boolean {
  return SENSITIVE_COLUMN_RE.test(column);
}
export function validateSupabaseTableName(table: string): string {
  const normalized = typeof table === "string" ? table.trim() : "";
  if (!IDENTIFIER_RE.test(normalized)) throw new Error(`Invalid Supabase table identifier '${table}': only lowercase alphanumeric and underscore identifiers are permitted.`);
  return normalized;
}
export function assertReadableSupabaseTable(table: string): string {
  const normalized = validateSupabaseTableName(table);
  if (SENSITIVE_SUPABASE_TABLES.has(normalized)) {
    const store = RequestContextStore.get();
    const isPrivilegedGlobalOwner =
      Boolean(store?.authenticated) &&
      store?.role === "supremeadmin" &&
      store?.isGlobalAdmin === true;
    if (!isPrivilegedGlobalOwner) throw new Error(`Forbidden: table '${normalized}' contains protected credentials/identity records and cannot be read via generic MCP table tools.`);
  }
  return normalized;
}
export function assertWritableSupabaseTable(table: string): string {
  const normalized = validateSupabaseTableName(table);
  if (!WRITABLE_KNOWLEDGE_TABLES.has(normalized)) throw new Error(`Forbidden: table '${normalized}' is not in the approved MCP knowledge-staging write allowlist.`);
  return normalized;
}
export function prepareTenantIsolatedWritePayload(
  data: Record<string, unknown>,
  mode: "insert" | "update",
): Record<string, unknown> {
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("Write payload must be a non-empty plain JSON object.");
  const entries = Object.entries(data);
  if (entries.length === 0 || entries.length > 64) throw new Error("Write payload must contain between 1 and 64 column fields.");
  const sanitized: Record<string, unknown> = {};
  for (const [col, val] of entries) {
    if (!IDENTIFIER_RE.test(col)) throw new Error(`Invalid write payload column identifier '${col}'.`);
    if (isSensitiveColumnName(col)) throw new Error(`Forbidden write payload column '${col}': credential fields cannot be written via generic MCP tools.`);
    sanitized[col] = val;
  }
  const store = RequestContextStore.get();
  if (store?.tenantBound && !store.isGlobalAdmin) {
    const tenantId = store.tenantId?.trim();
    if (!tenantId) throw new Error("Forbidden: tenant-bound admin context is missing a verified tenantId.");
    if ("tenant_id" in sanitized && sanitized.tenant_id !== tenantId) throw new Error("Forbidden: cross-tenant payload mutation is not permitted.");
    if (mode === "insert") {
      sanitized.tenant_id = tenantId;
    } else {
      delete sanitized.tenant_id;
    }
  }
  if (Object.keys(sanitized).length === 0) throw new Error("Write payload has no modifiable fields after tenant-isolation enforcement.");
  return sanitized;
}
export function validatePostgrestSelect(select?: string): string {
  const raw = typeof select === "string" && select.trim().length > 0 ? select.trim() : "*";
  if (raw === "*") return "*";
  const cols = raw.split(",").map((part) => part.trim());
  if (cols.length === 0 || cols.length > 64) throw new Error("Invalid select clause: must request between 1 and 64 explicit columns or '*'.");
  for (const col of cols) {
    if (!IDENTIFIER_RE.test(col)) throw new Error(`Invalid select column '${col}': embedded resource joins, casts, aliases, and JSON operators are prohibited.`);
    if (isSensitiveColumnName(col)) throw new Error(`Forbidden select column '${col}': sensitive credential columns are redacted.`);
  }
  return cols.join(",");
}
function encodeInListValue(operand: string): string {
  if (!operand.startsWith("(") || !operand.endsWith(")")) throw new Error("Invalid PostgREST 'in' filter: value must be parenthesized, e.g. in.(a,b).");
  const inner = operand.slice(1, -1).trim();
  if (!inner) throw new Error("Invalid PostgREST 'in' filter: list cannot be empty.");
  const items = inner.split(",").map((item) => item.trim());
  if (items.length > 50) throw new Error("Invalid PostgREST 'in' filter: maximum 50 items allowed.");
  const encoded = items.map((item) => {
    const unquoted = item.replace(/^"(.*)"$/, "$1");
    if (!unquoted || /[(),&#?\r\n\0]/.test(unquoted)) throw new Error(`Unsafe item '${item}' in PostgREST 'in' filter.`);
    return encodeURIComponent(unquoted);
  });
  return `(${encoded.join(",")})`;
}
export function sanitizePostgrestFilter(
  filter?: string,
  options?: { requireNonEmpty?: boolean },
): string {
  const raw = typeof filter === "string" ? filter.trim() : "";
  if (!raw) {
    if (options?.requireNonEmpty) throw new Error("A valid non-empty PostgREST row filter (e.g. 'id=eq.123') is required.");
    return "";
  }
  if (/[\x00-\x1f\x7f#?]/.test(raw)) throw new Error("Invalid PostgREST filter: control characters, '?' and '#' are prohibited.");
  const parts = raw.split("&");
  if (parts.length > 12) throw new Error("Invalid PostgREST filter: maximum 12 filter predicates allowed.");
  const normalizedClauses: string[] = [];
  for (const part of parts) {
    const clause = part.trim();
    if (!clause) throw new Error("Invalid PostgREST filter: empty query segment detected.");
    const eqIdx = clause.indexOf("=");
    if (eqIdx <= 0 || eqIdx === clause.length - 1) throw new Error(`Invalid PostgREST filter clause '${clause}': expected 'column=op.value'.`);
    const rawKey = clause.slice(0, eqIdx).trim();
    const rawRhs = clause.slice(eqIdx + 1).trim();
    if (RESERVED_FILTER_KEYS.has(rawKey.toLowerCase())) throw new Error(`Forbidden PostgREST query directive '${rawKey}' inside filter parameter.`);
    if (!IDENTIFIER_RE.test(rawKey)) throw new Error(`Invalid PostgREST filter column '${rawKey}': relation hops and special characters are prohibited.`);
    if (isSensitiveColumnName(rawKey)) throw new Error(`Forbidden PostgREST filter on sensitive column '${rawKey}'.`);
    let negated = false;
    let opRest = rawRhs;
    if (opRest.startsWith("not.")) {
      negated = true;
      opRest = opRest.slice(4);
    }
    const dotIdx = opRest.indexOf(".");
    if (dotIdx <= 0 || dotIdx === opRest.length - 1) throw new Error(`Invalid PostgREST operator expression '${rawRhs}': expected '<op>.<value>'.`);
    const op = opRest.slice(0, dotIdx);
    const val = opRest.slice(dotIdx + 1);
    if (!ALLOWED_FILTER_OPS.has(op)) throw new Error(`Unsupported or unsafe PostgREST operator '${op}'.`);
    if (op === "is") {
      const lowVal = val.toLowerCase();
      if (lowVal !== "null" && lowVal !== "true" && lowVal !== "false") throw new Error("PostgREST 'is' operator only accepts null, true, or false.");
      normalizedClauses.push(`${rawKey}=${negated ? "not." : ""}is.${lowVal}`);
    } else if (op === "in") {
      normalizedClauses.push(`${rawKey}=${negated ? "not." : ""}in.${encodeInListValue(val)}`);
    } else {
      let decoded = val;
      try {
        decoded = decodeURIComponent(val);
      } catch {
        decoded = val;
      }
      if (/[\x00-\x1f\x7f]/.test(decoded) || decoded.length > 512) throw new Error(`Invalid PostgREST filter value for column '${rawKey}'.`);
      normalizedClauses.push(`${rawKey}=${negated ? "not." : ""}${op}.${encodeURIComponent(decoded)}`);
    }
  }
  return normalizedClauses.join("&");
}
// বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 10): tenant_id কলাম শুধু এই টেবিলগুলোতেই আছে —
// information_schema-প্রোবে যাচাই (2026-12-31, PostgREST select=tenant_id probe):
// mcp_audit_events, task_records, ecosystem_tasks। বাকি সব রিডেবল টেবিল
// (agent_sessions, audit_logs, memories, conversations, ai_decision_candidates,
// evolution_logs ইত্যাদি) গ্লোবাল — আগে সব টেবিলে অন্ধভাবে `tenant_id=eq...` ইনজেক্ট
// হতো, ফলে tenant-bound agent-এর রিড কলাম-নেই-এ 400 (42703) খেতো। এখন positive
// allowlist: ইনজেকশন শুধু যাচাইকৃত tenant-scoped টেবিলে। নতুন কোনো টেবিলে tenant_id
// কলাম যোগ হলে এই সেটেও যোগ করতে হবে (test_supabase_security.ts গার্ড করে)।
export const TENANT_SCOPED_READ_TABLES: ReadonlySet<string> = new Set([
  "mcp_audit_events",
  "task_records",
  "ecosystem_tasks",
]);

export function resolveTenantScopedFilter(sanitizedFilter: string, table?: string): string {
  const store = RequestContextStore.get();
  if (!store?.tenantBound || store.isGlobalAdmin) return sanitizedFilter;
  const tenantId = store.tenantId?.trim();
  if (!tenantId) throw new Error("Forbidden: tenant-bound context is missing tenantId.");
  const expectedClause = `tenant_id=eq.${encodeURIComponent(tenantId)}`;
  const clauses = sanitizedFilter ? sanitizedFilter.split("&") : [];
  for (const clause of clauses) {
    if (clause.startsWith("tenant_id=")) {
      if (clause !== expectedClause) throw new Error("Forbidden: cross-tenant filter override is not permitted.");
      return sanitizedFilter;
    }
  }
  // বাংলা মন্তব্য (#3147): তিন-দিকি চুক্তি —
  //  (১) table অজানা (write-path ও legacy কলার): আগের মতোই সর্বদা ইনজেক্ট (fail-closed);
  //  (২) table যাচাইকৃত tenant-scoped: ইনজেক্ট;
  //  (৩) table যাচাইকৃত গ্লোবাল (tenant_id কলাম নেই): ইনজেকশন নয় + caller-নিজস্ব
  //      tenant_id ফিল্টারও বাতিল — কলামটাই নেই, রাখলে PostgREST 400 হতো।
  if (table && !TENANT_SCOPED_READ_TABLES.has(table.trim().toLowerCase())) {
    return clauses.filter((clause) => !clause.startsWith("tenant_id=")).join("&");
  }
  return [...clauses, expectedClause].join("&");
}
export function redactSensitiveRowFields<T>(payload: T): T {
  if (Array.isArray(payload)) return payload.map((item) => redactSensitiveRowFields(item)) as unknown as T;
  if (payload && typeof payload === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(payload as Record<string, unknown>)) {
      if (isSensitiveColumnName(key)) {
        out[key] = "[REDACTED]";
      } else {
        out[key] = redactSensitiveRowFields(value);
      }
    }
    return out as T;
  }
  return payload;
}

