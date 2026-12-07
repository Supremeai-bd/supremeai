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

/** Health passthrough for observability (tooling/dashboards). */
export async function toolAccessPolicyHealth(): Promise<ControlPlaneHealth> {
  return getControlPlaneHealth();
}
