/**
 * Simple name-only authentication ("URL + client name") — owner directive
 * 2026-12-11, revised 2026-12-15 (SSOT: email+password for admin):
 *   "authentication database theke e hobe and seta simple client name diye,
 *    authority depend korbe role er upore. ... admin = (email + password)"
 *
 * বাংলা মন্তব্য (2026-12-15 সংশোধন, চূড়ান্ত):
 *   ১. viewer/agent: DB-রেজিস্ট্রিতে name মিললেই authenticated — কিছুই লাগে না।
 *      Authority = রোল-অনুমোদিত tool।
 *   ২. admin/supremeadmin: name **কখনো যথেষ্ত নয়** — `email` + `password`
 *      (user-login-এর একই credential, `POST /auth/login`-এর Supabase auth
 *      store) যাচাই লাগবে (`policy/user_login_auth.ts`)। Login-ই সাধারণ
 *      user/admin ঠিক করে — সেই একই যাচাই-ই এখানে SSOT।
 *   ৩. admin/supremeadmin-এর **privileged কাজে** (viewer/agent যেগুলো পারে না)
 *      task-wise ২য় যাচাইও লাগবে — TOTP বা pre-set WhatsApp/Telegram OTP
 *      (`policy/task_step_up.ts`, `policy/otp_channels.ts`)।
 *   ৪. name DB-তে না থাকলে → 401 (নীরব viewer-এ নামিয়ে দেওয়া নয়);
 *      non-active row → deny; একই নামে একাধিক durable row → ambiguous (401)।
 *
 * SECURITY সীমারেখা: admin authority দুই স্তরে ঘেরা — (ক) credential verify
 * (email+password), (খ) task-wise step-up gate (break-glass
 * `MCP_ADMIN_TOTP_REQUIRED=false` ব্যতীত, যা boot-এ স্পষ্ট লেখা থাকে)।
 *
 * Pure module — কোনো I/O নেই, তাই অফলাইনে টেস্টযোগ্য (credential verify
 * আলাদা `policy/user_login_auth.ts`-এ — I/O-সহ)।
 */
import type { UserRole } from "../policy/auth.context.js";
import { roleRank } from "../policy/auth.context.js";
import { canonicalRole } from "../policy/roles.js";

/** Name-only grant-এ অনুমোদিত সর্বোচ্চ role: 0 = viewer, 1 = agent।
 *  admin/supremeadmin (rank ≥ 2) নাম-মাত্র দিয়ে কখনো grant পায় না —
 *  `credential-required` ফেরত আসে। */
export const SIMPLE_AUTH_MAX_RANK = 1;

/**
 * Name-only auth চালু আছে কি না (ডিফল্ট ON — owner সিদ্ধান্ত 2026-12-11)।
 * নীরব বন্ধ নয়: `MCP_SIMPLE_AUTH=false` দিলে এজেন্টের authority ফিরে যাবে
 * token-ভিত্তিক পথে, আর boot-এ সেটা log হবে (`simpleAuthBootReport`)।
 */
export function isSimpleNameAuthEnabled(): boolean {
  return (process.env.MCP_SIMPLE_AUTH ?? "").trim().toLowerCase() !== "false";
}

export interface NameResolvedClient {
  id: string;
  tenantId: string;
  name: string;
  role: UserRole;
  scopes: string[];
  status: string;
  protocol: string;
}

export type NameAuthDecision =
  /** ACTIVE row + viewer/agent (rank ≤ 1) → name যথেষ্ত, কোনো token নয়। */
  | { kind: "grant"; role: UserRole; scopes: string[]; client: NameResolvedClient }
  /** ACTIVE row + admin/supremeadmin → name যথেষ্ত নয়; email+password
   *  (user-login credential) যাচাই লাগবে (`policy/user_login_auth.ts`)। */
  | { kind: "credential-required"; role: "admin" | "supremeadmin"; client: NameResolvedClient }
  /** DB record exists but pending/suspended/revoked/expired → deny (status echoed). */
  | { kind: "deny"; status: string; client: NameResolvedClient }
  /** No DB record for this name → 401 (owner decision: reject, no silent guest). */
  | { kind: "not-found" }
  /** More than one durable record shares the name → 401 (no safe choice). */
  | { kind: "ambiguous" };

/**
 * `?client=` / `/mcp/<name>` URL থেকে পাওয়া name আর রেজিস্ট্রি রেকর্ড থেকে
 * authorization সিদ্ধান্ত — একটাই নিয়ম, তিনটি ট্রান্সপোর্ট (/sse, /mcp,
 * /gemini) একই ফাংশন ডাকে (Rule 16: একক শেয়ার্ড সমাধান)।
 */
export function decideNameOnlyAuth(record: NameResolvedClient | undefined): NameAuthDecision {
  if (!record) return { kind: "not-found" };
  if (record.status !== "active") return { kind: "deny", status: record.status, client: record };
  // বাংলা (owner rule 2026-12-27): DB row-এ role সেট না থাকলে (খালি/null) viewer
  // default; role সেট থাকলে সেই role-ই authority। ভুল বানানের role (canonical
  // নয়) → viewer-এ নামিয়ে না দিয়ে স্পষ্ট deny (invalid_role) — typo চুপচাপ
  // privilege বদলাবে না, audit-এ ধরা পড়বে।
  const rawRole = typeof record.role === "string" ? record.role.trim() : "";
  const role = rawRole ? canonicalRole(rawRole) : "viewer";
  if (!role) return { kind: "deny", status: "invalid_role", client: record };
  // বাংলা (owner directive 2026-12-15, চূড়ান্ত): viewer/agent = name যথেষ্ত;
  // admin/supremeadmin = name + email+password (user-login credential) —
  // name-মাত্র দিয়ে কখনো grant নয়।
  if (roleRank(role) > SIMPLE_AUTH_MAX_RANK) {
    return { kind: "credential-required", role: role as "admin" | "supremeadmin", client: record };
  }
  return { kind: "grant", role, scopes: record.scopes, client: record };
}

/** Boot-time honesty: simple auth ON/OFF কেউ যেন অনুমান না করে। */
export function simpleAuthBootReport(): { enabled: boolean } {
  const enabled = isSimpleNameAuthEnabled();
  console.error(
    enabled
      ? "[simple-auth] name-only authentication ON — active DB name (viewer/agent) is enough, no token. admin/supremeadmin require email+password (user login) and task-wise step-up for privileged tasks. OFF: MCP_SIMPLE_AUTH=false"
      : "[simple-auth] OFF (MCP_SIMPLE_AUTH=false) — every connection requires a verified Bearer token as before.",
  );
  return { enabled };
}

/**
 * Boot-time self-check (owner audit 2026-12-11). The owner will maintain names in
 * Supabase `mcp_clients`; if the Tower is reading a DIFFERENT place (Upstash key,
 * or memory because Upstash env is missing) every name silently answers
 * `simple_auth_unknown_name` and nothing looks broken. Say it loudly at boot.
 */
export function registrySourceReport(backend: string, loaded: number): { backend: string; warn?: string } {
  const file = (process.env.MCP_CLIENT_REGISTRY_FILE ?? "").trim();
  const override = (process.env.MCP_CLIENT_REGISTRY_BACKEND ?? "").trim().toLowerCase();
  const supabase = override !== "upstash"; // SSOT (2026-12-15): default = supabase
  if (file) {
    return { backend: `file:${file}`, warn: `name-only auth reads a LOCAL file, not Supabase — set MCP_CLIENT_REGISTRY_FILE only for local dev` };
  }
  if (supabase) {
    return {
      backend: `supabase:mcp_clients${process.env.SUPABASE_URL ? "" : " (SUPABASE_URL unset — hydration WILL fail)"}`,
      warn: loaded === 0 ? "Supabase mcp_clients hydrates 0 rows — every name will answer 401 simple_auth_unknown_name until a row exists" : undefined,
    };
  }
  return {
    backend: "upstash-chain",
    warn:
      "name-only auth reads the UPSTASH registry, NOT Supabase mcp_clients — rows you insert in the DB are invisible here. " +
      "DB is the authentication SSOT (2026-12-15): unset MCP_CLIENT_REGISTRY_BACKEND (or =supabase) to read mcp_clients.",
  };
}

export function logRegistrySource(backend: string, loaded: number): void {
  const report = registrySourceReport(backend, loaded);
  console.error(`[simple-auth] registry source = ${report.backend} (clients=${loaded})`);
  if (report.warn) console.error(`[simple-auth] ⚠️  ${report.warn}`);
}
