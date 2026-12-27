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
 */
import {
  listToolAccessGrants,
  resolveToolAccess,
  getControlPlaneHealth,
  type ControlPlaneHealth,
} from "./control-plane-db.js";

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
 * Single entry point for the layered decision.
 * staticFallback দিয়ে আসে — dynamic layer খালি থাকলে সেটাই ফেরত (fail-closed safe)।
 */
export async function decideToolAccess(req: ToolAccessRequest): Promise<ToolAccessDecision> {
  // বাংলা মন্তব্য: dynamic allow কখনো static hard denial উল্টাবে না।
  if (!req.staticAllows) return "deny";
  const health = await getControlPlaneHealth();
  // denyMode বা SSOT অনুপস্থিত → static fallback (dynamic নেই তাই static নীতি চলবে)
  if (!health.ssotAvailable || health.denyMode) {
    return req.staticAllows ? "allow" : "deny";
  }
  return resolveToolAccess(
    req.role,
    req.clientId,
    req.toolName,
    req.staticAllows ? "allow" : "deny",
    req.profile
  );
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
