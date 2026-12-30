import type { UserRole } from "./auth.context.js";
import { RequestContextStore, roleRank } from "./auth.context.js";
import { hasActiveStepUp, isStepUpEnforced } from "./step_up.js";
import { assertSlotAuthorization } from "./slot-verification.js";
import { recordSlotAudit } from "./slot-audit.js";
import { decideToolAccessSync, primeToolAccessCache, refreshToolAccessCache } from "../dynamic/tool-access-policy.js";
import { getToolCapabilitySync, primeCapabilityCache } from "../dynamic/tool-capabilities.js";

// #110: mode union extended to mirror the 6-tier UserRole ladder.
// বাংলা মন্তব্য: মোড ইউনিয়ন ৬-স্তর রোল ল্যাডারের সাথে সমন্বিত।
export type McpAccessMode =
  | "public_viewer"
  | "viewer"
  | "restricted_viewer"
  | "repo_viewer"
  | "agent"
  | "admin"
  | "supremeadmin";
export type McpCapabilityClass = "safe" | "confirmation" | "restricted";

export interface McpAccessContext {
  mode: McpAccessMode;
  role: UserRole;
  authenticated: boolean;
  tenantBound: boolean;
  clientId?: string;
  scopes: string[];
}

export interface McpCapabilityMetadata {
  name: string;
  kind: "tool" | "resource" | "prompt";
  access: McpCapabilityClass;
  riskLevel: "R0" | "R1" | "R2" | "R3" | "R4" | "R5" | "R6";
  dataClassification: "public" | "internal" | "tenant_private" | "secret";
  approvalRequired: boolean;
}

export const publicSafeCapabilities: readonly McpCapabilityMetadata[] = [
  { name: "control-tower://server/manifest", kind: "resource", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "control-tower://system/health", kind: "resource", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "system_health", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "system_summary", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  // #123: Bridge onboarding surface — the zero-credential front door for
  // external agents working from `Supremeai-bd/supremeai`.
  // #123 / S0.4: Bridge & Status onboarding surface — zero-credential front door
  { name: "status", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "system_deep_health", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "agent_context_bootstrap", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_work", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_submit", kind: "tool", access: "safe", riskLevel: "R1", dataClassification: "public", approvalRequired: false },
  { name: "bridge_guide", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_work_queue", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_work_order", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_submit_patch", kind: "tool", access: "safe", riskLevel: "R1", dataClassification: "public", approvalRequired: false },
  { name: "work_claim", kind: "tool", access: "safe", riskLevel: "R1", dataClassification: "public", approvalRequired: false },
  // #621: bridge hardening — feedback read-back + claim lease lifecycle.
  // read_feedback stays R0 (pure public read); renew/release are R1 like
  // work_claim (they write claim markers/labels on the public lane only).
  { name: "bridge_read_feedback", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "bridge_work_renew", kind: "tool", access: "safe", riskLevel: "R1", dataClassification: "public", approvalRequired: false },
  { name: "bridge_work_release", kind: "tool", access: "safe", riskLevel: "R1", dataClassification: "public", approvalRequired: false },
  { name: "bridge_preflight_validate", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  // বাংলা মন্তব্য (root-fix): নামগুলো অবশ্যই sanitized wire-name হতে হবে — টাওয়ার
  // tools রেজিস্টার করার সময় dots→underscores করে (index.ts sanitize step)।
  // আগে "system.summary"-স্টাইল ডট-নেম manifest-এ ছিল, ফলে বাইরের agent ঠিক
  // ওই নামে কল করে "Tool not found" পেত — manifest↔wire drift। এখন একই নাম,
  // একই সোর্স অব ট্রুথ।
  // Safe database schema discovery (anti-blindness)
  { name: "supabase_schema_inspect", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "db_schema_inspect", kind: "tool", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
];

export function accessModeFor(role: UserRole | null, authenticated: boolean): McpAccessMode {
  if (!authenticated || role === null) return "public_viewer";
  return role;
}

export function publicAccessManifest() {
  return {
    mode: "public_viewer" as const,
    connection: "instant",
    authentication: "only required for protected capabilities",
    capabilities: publicSafeCapabilities,
    semantics: { safe: "read-only and public", confirmation: "requires approval", restricted: "requires authenticated scope" },
  };
}

export function isPublicSafeResource(uri: string): boolean {
  return publicSafeCapabilities.some((capability) => capability.kind === "resource" && capability.name === uri);
}

/**
 * Central default-deny classification for every registered tool (#695).
 *
 * Works on the sanitized (wire) names — the `server.tool` override in index.ts
 * replaces dots with underscores before registration, so classification runs on
 * names like `action_render_deploy` / `system_health`.
 *
 * Classes:
 *  - access "safe" + dataClassification "public" → callable by every access
 *    mode, including anonymous public_viewer (advertised by
 *    publicAccessManifest()).
 *  - dataClassification "secret" → admin only (tools touching secrets/env-var
 *    values).
 *  - everything else defaults to "restricted" + "internal" → agent/admin only;
 *    anonymous public_viewer and viewer roles are denied. Unknown and dynamic
 *    (database-registered) tools fall into this class — deny by default.
 *
 * AUDIT-FIX (#1787): `agent_status` ও `agent_heartbeat` এখন "safe" + "public"
 * data classification পায় — কারণ #1767-এ no-auth guest clients auto-register
 * হওয়ার পর তাদের agent list দেখতে ও heartbeat পাঠাতে পারা উচিত। এই tools-এ
 * কোনো sensitive data নেই — agent_status শুধু slot name + derived state
 * দেখায়, agent_heartbeat শুধু slot validate করে ও Redis-এ heartbeat লেখে।
 */
/**
 * Rule 12 Hard Cut (Phase 1): capability classification now reads from the
 * DB-driven  SSOT (getToolCapabilitySync). The 199 if/else
 * branches are removed — admin edits capability metadata in the registry.
 * Fail-closed: DB down → embedded seed map (identical data, no logic).
 *
 * Kept as a sync wrapper because call sites (capabilityDenial) are sync;
 * the capability registry is primed at startup (primeCapabilityCache).
 */
export function classifyToolCapability(name: string): McpCapabilityMetadata {
  if (name === "github_list_secrets") {
    return { name, kind: "tool", access: "restricted", riskLevel: "R4", dataClassification: "secret", approvalRequired: true };
  }
  return getToolCapabilitySync(name) ?? { name, kind: "tool", access: "restricted", riskLevel: "R2", dataClassification: "internal", approvalRequired: false };
}

primeCapabilityCache();

/**
 * Central default-deny gate for the tool-call path (#695).
 *
 * বাংলা (single-rule consolidation 2026-12-30): একটাই authorization rule —
 * DB `tool_access_policy` (client > role > profile grant; row নেই = deny;
 * admin/supremeadmin = সব টুল)। Classification/scope স্তর আর gate করে না।
 * Slot live re-authorization (identity) + admin TOTP step-up অক্ষত থাকে —
 * সেগুলো authentication, tool-set নয়।
 */
export function toolAccessError(toolName: string): string | null {
  const context = currentAccessContext();
  if (!context) return missingContextDenial(toolName);
  return singleRuleDenial(toolName, context);
}

/** Fail-closed denial used when no request context exists at all. */
function missingContextDenial(toolName: string): string {
  return `Forbidden: tool '${toolName}' requires an authenticated request context (default-deny).`;
}

/** Builds the McpAccessContext from the ambient RequestContextStore. */
function currentAccessContext(): McpAccessContext | null {
  const store = RequestContextStore.get();
  if (!store) return null;
  return {
    mode: store.accessMode ?? accessModeFor(store.role, store.authenticated === true),
    role: store.role,
    authenticated: store.authenticated === true,
    tenantBound: store.tenantBound === true,
    clientId: store.clientId,
    scopes: store.scopes ?? [],
  };
}

function stepUpDenial(toolName: string, context: McpAccessContext): string | null {
  const rank = roleRank(context.mode as UserRole);
  if (rank >= 2 && isStepUpEnforced() && context.clientId && !hasActiveStepUp(context.clientId)) {
    return `Forbidden: tool '${toolName}' requires a valid TOTP step-up for admin privilege — send a current 6-digit code via the 'x-mcp-step-up' header (#1135).`;
  }
  return null;
}

/** THE rule (sync, grant-cache): explicit grant decides; no row = deny (adminish = allow-all). */
function singleRuleDenial(toolName: string, context: McpAccessContext): string | null {
  const stepUp = stepUpDenial(toolName, context);
  if (stepUp) return stepUp;
  const store = RequestContextStore.get();
  const decision = decideToolAccessSync({
    role: context.role,
    clientId: store?.clientId ?? context.clientId,
    toolName,
    profile: store?.toolProfile,
  });
  if (decision === "allow") return null;
  return `Forbidden: tool '${toolName}' is not granted to role '${context.role}' in the DB tool set (tool_access_policy) — an admin grants it per role in the dashboard/DB.`;
}

/**
 * LIVE gate: slot identity re-check on every privileged call (#48), then the
 * single DB-grant rule. Demotion/promotion applies on this very call because
 * both the slot verdict and the grant cache are re-read.
 */
export async function toolAccessErrorAsync(toolName: string): Promise<string | null> {
  const context = currentAccessContext();
  if (!context) return missingContextDenial(toolName);

  const store = RequestContextStore.get();
  const slotId = store?.slotId;
  const credentialId = store?.credentialId;

  if (slotId) {
    const verdict = await assertSlotAuthorization(slotId, credentialId, { tool: toolName, operation: "tool-call" });
    if (!verdict.allowed) {
      recordSlotAudit({
        slotId,
        credentialId,
        operation: "tool-call",
        tool: toolName,
        outcome: "denied",
        reason: verdict.reason ?? "slot-denied",
      });
      return `Forbidden: slot '${slotId}' authorization failed at the live registry check (${verdict.reason ?? "denied"}) — access denied (fail-closed, #48).`;
    }
    const liveContext: McpAccessContext = {
      ...context,
      role: verdict.role ?? context.role,
      scopes: verdict.scopes ?? context.scopes,
      mode: accessModeFor(verdict.role ?? context.role, context.authenticated),
    };
    const stepUp = stepUpDenial(toolName, liveContext);
    if (stepUp) return stepUp;
    await refreshToolAccessCache();
    const denial = singleRuleDenial(toolName, liveContext);
    if (denial) {
      recordSlotAudit({
        slotId,
        credentialId,
        role: verdict.role,
        operation: "tool-call",
        tool: toolName,
        outcome: "denied",
        reason: "tool-not-in-role-set",
      });
    }
    return denial;
  }

  const stepUp = stepUpDenial(toolName, context);
  if (stepUp) return stepUp;
  await refreshToolAccessCache();
  return singleRuleDenial(toolName, context);
}

// Boot-prime both caches so the first discovery/call sees DB truth.
primeToolAccessCache();
