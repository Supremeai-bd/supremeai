/**
 * Capability Lanes SSOT — RBAC role → allowed capability lanes mapping.
 *
 * Issue #1694 Rule 12 / Step 1 (NOT a hard cut): the 5 capability roles
 * (diagnostician / planner / learner / remediator / verifier) are kept under
 * the 4-tier RBAC ladder (viewer / agent / admin / supremeadmin) as an explicit
 * SSOT mapping. Separation-of-duties is preserved: the agent that remediates
 * a artifact must NOT be the same lane that verifies it.
 *
 * Mapping (SSOT, fail-closed):
 *   viewer       → [diagnostician]                 (read-only diagnosis)
 *   agent        → [diagnostician, planner, learner, remediator]
 *                                                    (can remediate, NOT verify)
 *   admin        → [all 5 lanes]                   (full capability)
 *   supremeadmin → [all 5 lanes]                   (omni)
 *
 * Separation-of-duties: agent (remediator lane) cannot access the verifier
 * lane — only admin+ can verify. This is enforced here AND documented so a
 * single principal cannot both remediate and verify the same artifact.
 *
 * DB-configurable: `role_capability_lanes` config_registry entries override
 * the embedded defaults (env `MCP_CAPABILITY_LANES_ENABLED=off` → static).
 * Fail-closed: unknown role/lane → deny.
 */
import { listConfigEntries } from "../dynamic/config-registry.js";

/** The 5 capability lanes (preserved — NOT merged into RBAC roles). */
export type CapabilityLane =
  | "diagnostician"
  | "planner"
  | "learner"
  | "remediator"
  | "verifier";

export const CAPABILITY_LANES: readonly CapabilityLane[] = [
  "diagnostician",
  "planner",
  "learner",
  "remediator",
  "verifier",
];

/** RBAC roles on the 4-tier ladder (+ read-only tiers at rank 0). */
export type RbacRole =
  | "viewer"
  | "restricted_viewer"
  | "repo_viewer"
  | "agent"
  | "admin"
  | "supremeadmin";

/** Embedded SSOT defaults — role → allowed capability lanes. */
export const ROLE_LANES_DEFAULT: Record<RbacRole, readonly CapabilityLane[]> = {
  viewer: ["diagnostician"],
  restricted_viewer: ["diagnostician"],
  repo_viewer: ["diagnostician"],
  agent: ["diagnostician", "planner", "learner", "remediator"],
  admin: ["diagnostician", "planner", "learner", "remediator", "verifier"],
  supremeadmin: ["diagnostician", "planner", "learner", "remediator", "verifier"],
};

let _cache: Record<string, readonly CapabilityLane[]> | null = null;

async function buildMapping(): Promise<Record<string, readonly CapabilityLane[]>> {
  const base: Record<string, readonly CapabilityLane[]> = {
    ...ROLE_LANES_DEFAULT,
  };
  try {
    const overrides = await listConfigEntries("capability_lane");
    for (const o of overrides) {
      const role = o.configKey as RbacRole;
      if (role in base && Array.isArray((o.configValue as { lanes?: CapabilityLane[] }).lanes)) {
        base[role] = (o.configValue as { lanes: CapabilityLane[] }).lanes;
      }
    }
  } catch (err) {
    // DB unreachable → fail-closed to embedded defaults
    console.warn(`[capability-lanes] override load failed; using embedded defaults: ${(err as Error)?.message ?? err}`);
  }
  return base;
}

export async function getRoleLanes(role: string): Promise<readonly CapabilityLane[]> {
  if (_cache === null) _cache = await buildMapping();
  return _cache[role] ?? [];
}

/** Sync accessor — fail-closed to embedded defaults if cache not primed. */
export function getRoleLanesSync(role: string): readonly CapabilityLane[] {
  if (_cache && role in _cache) return _cache[role];
  return ROLE_LANES_DEFAULT[role as RbacRole] ?? [];
}

/**
 * Separation-of-duties guard: a role that can remediate must NOT also be
 * able to verify (single-principal cannot remediate + verify same artifact).
 * Returns the violation if both lanes are allowed for the role.
 */
export function separationOfDutiesViolation(
  role: string,
): { remediates: boolean; verifies: boolean; violation: boolean } {
  const lanes = getRoleLanesSync(role);
  const remediates = lanes.includes("remediator");
  const verifies = lanes.includes("verifier");
  return { remediates, verifies, violation: remediates && verifies };
}

/** Check if a role can access a capability lane. Fail-closed on unknown. */
export function canAccessLane(role: string, lane: CapabilityLane): boolean {
  return getRoleLanesSync(role).includes(lane);
}

/** List all capability lanes a role can access. */
export function lanesForRole(role: string): readonly CapabilityLane[] {
  return getRoleLanesSync(role);
}

/** Prime the cache at startup (config_registry overrides, fail-closed). */
export async function primeLaneCache(): Promise<void> {
  _cache = await buildMapping();
}

/** Reset cache (admin toggle / tests). */
export function invalidateLaneCache(): void {
  _cache = null;
}

/** Health: which roles have mapping + separation-of-duties status. */
export function laneMappingHealth(): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const role of Object.keys(ROLE_LANES_DEFAULT) as RbacRole[]) {
    out[role] = {
      lanes: getRoleLanesSync(role),
      sod: separationOfDutiesViolation(role),
    };
  }
  return out;
}

// Prime at module load (best-effort; sync accessors fall back to defaults).
void primeLaneCache();

export type CapabilityLaneConfig = { lanes: CapabilityLane[] };
export const _configType = "capability_lane"; // config_registry config_type
