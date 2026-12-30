/**
 * Tool Access Policy — THE single authorization rule (2026-12-30 consolidation).
 *
 * বাংলা: একটাই নিয়ম — DB `tool_access_policy` grant-ই সিদ্ধান্ত:
 *   client grant > role grant > profile grant (priority বেশি আগে)
 *   explicit deny → deny · explicit allow → allow · কোনো row নেই → deny
 *   (admin/supremeadmin role-এর tool-set = সব টুল; explicit deny row থাকলে সেটা জিতবে)
 *
 * আগের স্তরগুলো (static classification RBAC, requiredScope/role_scopes,
 * capability-lanes, DB allow-override অর্ডার) সব hard-remove — conflict-এর
 * জায়গাই নেই। DB না পড়া গেলে fail-closed: adminish role ছাড়া সব deny।
 * Tool *classification* (risk/dataClass, DB `tool_capabilities`) এখন শুধু
 * catalog metadata — execution gate নয়। Executor R-level HITL আলাদা safety
 * স্তর (plan doctrine), authorization নয়।
 *
 * Cache: grants 30s TTL memory cache (async read refresh করে, sync read
 * cache থেকে — discovery filter একই সিদ্ধান্ত দেখে)।
 */
import {
  listToolAccessGrants,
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
}

/** Canonical wire form: dots → underscores (DB rows may carry either form). */
export function normalizeToolName(name: string): string {
  return name.replace(/\./g, "_");
}

/** admin/supremeadmin role-এর tool-set = সব (explicit deny জিতবে)। */
export function isAdminishRole(role: string | undefined): boolean {
  return roleRank(role as UserRole | undefined) >= 2;
}

/**
 * Pure grant resolution over an already-loaded grant list: client > role >
 * profile scope precedence, highest priority first within a scope.
 * Returns null when no grant matches. Exported for unit tests.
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
  const wanted = normalizeToolName(req.toolName);
  for (const [scopeType, scopeValue] of scopes) {
    if (!scopeValue) continue;
    const match = sorted.find(
      (g) => g.scope_type === scopeType && g.scope_value === scopeValue && normalizeToolName(g.tool_name) === wanted,
    );
    if (match) return match.effect;
  }
  return null;
}

// ── Grant cache (30s TTL) ────────────────────────────────────────────────────
const GRANT_CACHE_TTL_MS = 30_000;
let _cache: { grants: ToolAccessGrant[]; at: number } | null = null;
let _loading: Promise<ToolAccessGrant[]> | null = null;

export async function refreshToolAccessCache(force = false): Promise<ToolAccessGrant[]> {
  if (!force && _cache && Date.now() - _cache.at < GRANT_CACHE_TTL_MS) return _cache.grants;
  if (_loading) return _loading;
  _loading = (async () => {
    try {
      const health = await getControlPlaneHealth();
      const grants = !health.ssotAvailable || health.denyMode ? [] : await listToolAccessGrants();
      _cache = { grants, at: Date.now() };
      return grants;
    } catch (err) {
      console.error("[tool-access] grant load failed — fail-closed (empty grants):", err instanceof Error ? err.message : String(err));
      _cache = { grants: [], at: Date.now() };
      return [];
    } finally {
      _loading = null;
    }
  })();
  return _loading;
}

/** Boot prime (fire-and-forget) so sync discovery works from the first call. */
export function primeToolAccessCache(): void {
  void refreshToolAccessCache(true).catch(() => undefined);
}

/** Drop the cache (admin write path / tests) — next read reloads from DB. */
export function invalidateToolAccessCache(): void {
  _cache = null;
}

/** Sync decision over the current cache (discovery filter). Cache cold → fail-closed. */
export function decideToolAccessSync(req: ToolAccessRequest): ToolAccessDecision {
  const effect = explicitGrantEffect(_cache?.grants ?? [], req);
  if (effect) return effect;
  return isAdminishRole(req.role) ? "allow" : "deny";
}

/** THE single entry point: refresh grants, then the one rule decides. */
export async function decideToolAccess(req: ToolAccessRequest): Promise<ToolAccessDecision> {
  await refreshToolAccessCache();
  return decideToolAccessSync(req);
}

/**
 * Per-request denied set for catalog/discovery (one grant read, cache-backed):
 * denied = every tool the single rule would deny for this caller.
 */
export async function resolveDynamicDeniedTools(
  role: string | undefined,
  clientId: string | undefined,
  profile: string | undefined,
  toolNames: readonly string[],
): Promise<Set<string>> {
  const denied = new Set<string>();
  if (toolNames.length === 0) return denied;
  await refreshToolAccessCache();
  for (const toolName of toolNames) {
    if (decideToolAccessSync({ role, clientId, toolName, profile }) === "deny") {
      denied.add(toolName);
    }
  }
  return denied;
}

/** Health passthrough for observability (tooling/dashboards). */
export async function toolAccessPolicyHealth(): Promise<ControlPlaneHealth> {
  return getControlPlaneHealth();
}
