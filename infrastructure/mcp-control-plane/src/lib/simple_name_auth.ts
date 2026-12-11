/**
 * Simple name-only authentication ("URL + client name") — owner directive
 * 2026-12-11: "https://…/ + client name; if the same client name + role is
 * available in the database that is enough for authentication — no other
 * complication."
 *
 * বাংলা মন্তব্য: আগে কোনো ক্লায়েন্ট সংযোগ করতে হলে one-time Bearer token + DB
 * রেকর্ড + approve + (admin হলে) TOTP step-up — এই ৪ ধাপ লাগত। এখন owner-এর
 * অনুমোদিত সরল পথ:
 *   ১. URL-এ `?client=<name>` (অথবা `/mcp/<name>`, `/agents/<name>/sse|mcp`)।
 *   ২. রেজিস্ট্রি DB-তে ওই name-এর একটি `active` রেকর্ড থাকলেই সেই রেকর্ডের
 *      role/scopes প্রযোজ্য — কোনো টোকেন লাগে না।
 *   ৩. name DB-তে না থাকলে → 401 (নীরব viewer-এ নামিয়ে দেওয়া নয়)।
 *
 * SECURITY বাউন্ডারি (owner decision, এই ফাইলেই ঘেরা):
 *   • শুধু `viewer` / `agent` role টোকেনহীন name-এ পাওয়া যায়। `admin` /
 *     `supremeadmin` কখনো নয় — ওদের জন্য আগের মতোই verified credential বা
 *     admin TOTP লাগবে (`policy/slot-verification.ts` viewerFallback-এর TOTP
 *     পথ, অপরিবর্তিত)।
 *   • অর্থাৎ admin-এর authority কখনো "নাম জেনে ফেলার" উপর নির্ভর করে না।
 *
 * Pure module — কোনো I/O নেই, তাই অফলাইনে টেস্টযোগ্য।
 */
import type { UserRole } from "../policy/auth.context.js";
import { roleRank } from "../policy/auth.context.js";

/** Token-free name-only authentication-এ অনুমোদিত সর্বোচ্চ role। */
export const SIMPLE_AUTH_MAX_RANK = 1; // 0 = viewer, 1 = agent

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
  /** DB record active + role viewer/agent → this role applies, no token needed. */
  | { kind: "grant"; role: UserRole; scopes: string[]; client: NameResolvedClient }
  /** DB record active but privileged (admin/supremeadmin) → credential gate. */
  | { kind: "credential-required"; role: UserRole; client: NameResolvedClient }
  /** DB record exists but pending/suspended/revoked/expired → deny. */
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
  if (roleRank(record.role) > SIMPLE_AUTH_MAX_RANK) {
    return { kind: "credential-required", role: record.role, client: record };
  }
  return { kind: "grant", role: record.role, scopes: record.scopes, client: record };
}

/** Boot-time honesty: simple auth ON/OFF কেউ যেন অনুমান না করে। */
export function simpleAuthBootReport(): { enabled: boolean } {
  const enabled = isSimpleNameAuthEnabled();
  console.error(
    enabled
      ? "[simple-auth] name-only authentication ON — active DB name + role (viewer/agent) is enough, no token. admin/supremeadmin still require a credential or TOTP. OFF: MCP_SIMPLE_AUTH=false"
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
  const supabase = (process.env.MCP_CLIENT_REGISTRY_BACKEND ?? "").trim().toLowerCase() === "supabase";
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
      "Set MCP_CLIENT_REGISTRY_BACKEND=supabase to read mcp_clients.",
  };
}

export function logRegistrySource(backend: string, loaded: number): void {
  const report = registrySourceReport(backend, loaded);
  console.error(`[simple-auth] registry source = ${report.backend} (clients=${loaded})`);
  if (report.warn) console.error(`[simple-auth] ⚠️  ${report.warn}`);
}
