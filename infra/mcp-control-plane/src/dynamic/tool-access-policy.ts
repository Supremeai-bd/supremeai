/**
 * Tool Access Policy — Layered Decision (Phase 1)
 *
 * Dynamic tool-access এর অনুসন্ধান স্থান: dynamic grants (DB SSOT) → static fallback → deny.
 *
 * Decision chain:
 *   client-scope grant ← role-scope grant ← profile-scope grant ← classifyToolCapability (static) ← deny
 *
 * বাংলা মন্তব্য: উপরের scope অধিক প্রাধিকার পায়; যে কোনো layer থেকে allow/deny পাওয়া গেলে ফেরত,
 * পুরো chain ট্রাভার্স হয় না। fail-closed: DB অনুপস্থিত হলে static fallback, তাও না হলে deny।
 *
 * এটি `mcp-access.ts`-এর `toolAccessErrorAsync` এ সংযুক্ত হয় — Dynamic system অক্ষত থাকে,
 * কিন্তু admin দিয়ে runtime-তে role/client tool grant বদলাতে পারেন।
 *
 * বাংলা (allow-override, ২০২৬-১২-৩০): স্পষ্ট DB `allow` grant এখন static deny-ও
 * override করতে পারে — শর্ত: caller rank >= 1 (agent+)। viewer/public (rank 0)
 * কাঠামোগতভাবে কখনোই override পায় না, admin grant দিয়েও নয়। অর্থাৎ admin
 * Supabase `tool_access_policy` টেবিলে (বা `tool_policy_set` টুলে) সারি বদলালেই
 * পরবর্তী cache window-এ (≤30s) role-wise tool access বদলে যায় — code deploy লাগে না।
 * Slot authorization ও TOTP step-up এই override-এর বাইরে (mcp-access-এ অক্ষত)।
 */
import {
  listToolAccessGrants,
  resolveToolAccess,
  getControlPlaneHealth,
  type ControlPlaneHealth,
  type ToolAccessGrant,
} from "./control-plane-db.js";
import { roleRank, type UserRole } from "../policy/auth.context.js";

export type ToolAccessDecision = "allow" | "deny";

export interface ToolAccessRequest {
  role: string | undefined;
  clientId: string | undefined;
  toolName: string;
  profile?: string;
  /** Static classification fallback (classifyToolCapability থেকে আসে) */
  staticAllows: boolean;
}

/**
 * Pure grant resolution over an already-loaded grant list: client > role >
 * profile scope precedence, highest priority first within a scope (same
 * semantics as resolveToolAccess). Returns null when no grant matches.
 * Exported for unit tests (hermetic, no DB).
 */
export function explicitGrantEffect(
  grants: readonly ToolAccessGrant[],
  req: Pick<ToolAccessRequest, "role" | "clientId" | "toolName" | "profile">,
): ToolAccessDecision | null {
  const sorted = [...grants].sort((a, b) => b.priority - a.priority);
  const scopes = [
    ["client", req.clientId],
    ["role", req.role],
    ["profile", req.profile],
  ] as const;
  for (const [scopeType, scopeValue] of scopes) {
    if (!scopeValue) continue;
    const match = sorted.find(
      (g) => g.scope_type === scopeType && g.scope_value === scopeValue && g.tool_name === req.toolName,
    );
    if (match) return match.effect;
  }
  return null;
}

/** rank >= 1 (agent+) হলেই DB allow static deny override করতে পারে। */
export function canDbAllowOverrideStaticDeny(role: string | undefined): boolean {
  return roleRank(role as UserRole | undefined) >= 1;
}

/**
 * Single entry point for the layered decision.
 * staticFallback দিয়ে আসে — dynamic layer খালি থাকলে সেটাই ফেরত (fail-closed safe)।
 */
export async function decideToolAccess(req: ToolAccessRequest): Promise<ToolAccessDecision> {
  const health = await getControlPlaneHealth();
  // denyMode বা SSOT অনুপস্থিত → static fallback (dynamic নেই তাই static নীতি চলবে;
  // DB ছাড়া allow-override সম্ভব নয় — সেটাই fail-closed)।
  if (!health.ssotAvailable || health.denyMode) {
    return req.staticAllows ? "allow" : "deny";
  }
  const grants = await listToolAccessGrants();
  const grantEffect = explicitGrantEffect(grants, req);
  if (grantEffect === "deny") return "deny";
  if (grantEffect === "allow") {
    // বাংলা: static deny থাকলেও স্পষ্ট DB allow জিতবে — viewer/public (rank 0) ছাড়া।
    if (!req.staticAllows && !canDbAllowOverrideStaticDeny(req.role)) return "deny";
    return "allow";
  }
  // grant নেই → আগের আচরণ হুবহু: static deny = deny; static allow = resolveToolAccess
  // (SSOT উপস্থিত থাকলে grant-required চেক, কোনো grant না মিললে deny)।
  if (!req.staticAllows) return "deny";
  return resolveToolAccess(req.role, req.clientId, req.toolName, "allow", req.profile);
}

/**
 * Per-request batch dynamic deny resolver (TASK 12b B1 + D1).
 *
 * বাংলা মন্তব্য: tower_catalog-এ ~১৭৮টি টুলের প্রতিটির জন্য আলাদা করে
 * DB/Redis কল না করে একবারেই `listToolAccessGrants()` পড়ে per-request
 * denied সেট তৈরি করে (client > role > profile precedence অক্ষত)।
 */
export async function resolveDynamicDeniedTools(
  role: string | undefined,
  clientId: string | undefined,
  profile: string | undefined,
  toolNames: readonly string[],
  staticAllows?: (toolName: string) => boolean,
): Promise<Set<string>> {
  const denied = new Set<string>();
  if (toolNames.length === 0) return denied;
  // বাংলা (fail-mode একীকরণ, 2026-12-27): DB policy পড়া না গেলে execution path-এর
  // মতো static classification-ই সিদ্ধান্ত নেবে (fail-open catalog নয়)। staticAllows
  // না দিলে আগের খালি-set আচরণ শুধু legacy caller-দের জন্য।
  const staticDenied = (): Set<string> =>
    staticAllows ? new Set(toolNames.filter((n) => !staticAllows(n))) : denied;
  try {
    const health = await getControlPlaneHealth();
    if (!health.ssotAvailable || health.denyMode) return staticDenied();
    const grants = await listToolAccessGrants();
    if (grants.length === 0) return staticDenied();
    // বাংলা (২০২৬-১২-৩০): SSOT-উপস্থিত পথেও static baseline থেকে শুরু — আগের কোড
    // শুধু DB-deny যোগ করত, ফলে static-denied টুল catalog-এ দেখাত অথচ invoke-এ
    // capabilityDenial ব্লক করত (catalog/execution অমিল)। এখন: static baseline
    // − DB-allow (rank>=1) + DB-deny = execution-এর আসল সিদ্ধান্ত।
    if (staticAllows) {
      for (const n of staticDenied()) denied.add(n);
    }
    const sorted = [...grants].sort((a, b) => b.priority - a.priority);
    const scopes = [
      ["client", clientId],
      ["role", role],
      ["profile", profile],
    ] as const;

    for (const toolName of toolNames) {
      let decided: ToolAccessDecision | null = null;
      for (const [scopeType, scopeValue] of scopes) {
        if (!scopeValue) continue;
        const match = sorted.find(
          (g) => g.scope_type === scopeType && g.scope_value === scopeValue && g.tool_name === toolName,
        );
        if (match) {
          decided = match.effect;
          break;
        }
      }
      if (decided === "deny") {
        denied.add(toolName);
      }
    }
    // বাংলা (allow-override, ২০২৬-১২-৩০): catalog-ও execution-এর সাথে একই সিদ্ধান্ত
    // দেখাবে — static deny কিন্তু DB-allow (rank>=1) থাকা টুল denied set থেকে সরবে,
    // যাতে agent-এর catalog-এ সেই টুল দৃশ্যমান থাকে (tower_describe/invoke সত্যিই কাজ করবে)।
    if (canDbAllowOverrideStaticDeny(role)) {
      for (const toolName of [...denied]) {
        if (explicitGrantEffect(grants, { role, clientId, toolName, profile }) === "allow") {
          denied.delete(toolName);
        }
      }
    }
  } catch (err) {
    // বাংলা: আগে fail-open (খালি denied) — এখন static fallback-এ একই নীতি যা
    // execution path (decideToolAccess) ব্যবহার করে; ত্রুটি চাপা নয়, error লগ।
    console.error('[tool-access] policy read failed — static fallback applies:', err);
    return staticDenied();
  }
  return denied;
}

/** Health passthrough for observability (tooling/dashboards). */
export async function toolAccessPolicyHealth(): Promise<ControlPlaneHealth> {
  return getControlPlaneHealth();
}
