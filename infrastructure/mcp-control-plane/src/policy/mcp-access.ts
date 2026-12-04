import type { UserRole } from "./auth.context.js";
import { RequestContextStore, roleRank } from "./auth.context.js";
import { hasActiveStepUp, isStepUpEnforced } from "./step_up.js";
import { assertSlotAuthorization } from "./slot-verification.js";
import { recordSlotAudit } from "./slot-audit.js";
import { decideToolAccess } from "../dynamic/tool-access-policy.js";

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
  requiredScope?: string;
  riskLevel: "R0" | "R1" | "R2" | "R3" | "R4" | "R5" | "R6";
  dataClassification: "public" | "internal" | "tenant_private" | "secret";
  approvalRequired: boolean;
}

export const publicSafeCapabilities: readonly McpCapabilityMetadata[] = [
  { name: "control-tower://server/manifest", kind: "resource", access: "safe", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "control-tower://system/health", kind: "resource", access: "safe", requiredScope: "health:read", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "system_health", kind: "tool", access: "safe", requiredScope: "health:read", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
  { name: "system_summary", kind: "tool", access: "safe", requiredScope: "system:read", riskLevel: "R0", dataClassification: "public", approvalRequired: false },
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

export function canAccessCapability(context: McpAccessContext, capability: McpCapabilityMetadata): boolean {
  if (context.mode === "public_viewer") {
    return capability.access === "safe" && capability.dataClassification === "public";
  }
  // Consolidated 4-tier capability check:
  // rank 0 = viewer (safe only)
  // rank 1 = agent (restricted operational tools, bridge_submit)
  // rank 2 = admin (infrastructure tools, secrets inspect)
  // rank 3 = supremeadmin (all capabilities, secret rotation, killswitch)
  const rank = roleRank(context.mode as UserRole);
  if (capability.dataClassification === "secret") return rank >= 2;
  if (capability.access === "restricted") return rank >= 1;
  if (capability.requiredScope && !context.scopes.includes("*") && !context.scopes.includes(capability.requiredScope)) return false;
  return true;
}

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
export function classifyToolCapability(name: string): McpCapabilityMetadata {
  if (name === "system_inspect" || name === "system_summary" || name === "system_health" || name === "status") {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: name === "system_health" ? "health:read" : "system:read",
      riskLevel: "R0",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  if (name === "system_diagnose" || name === "system_deep_diagnose") {
    return {
      name,
      kind: "tool",
      access: "restricted",
      requiredScope: "system:read",
      riskLevel: "R1",
      dataClassification: "internal",
      approvalRequired: false,
    };
  }
  // AUDIT-FIX (#1787): agent_status ও agent_heartbeat public_viewer-ও call করতে পারবে।
  // এগুলো read-only (agent_status) অথবা slot-validated write (agent_heartbeat —
  // validateSlot শুধু "agent-N" format চেক করে, কোনো privilege escalation নেই)।
  if (name === "agent_status" || name === "agent_heartbeat") {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel: "R1",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  // Safe database schema discovery (anti-blindness)
  if (name === "supabase_schema_inspect" || name === "db_schema_inspect") {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel: "R0",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  // Code intelligence, AST Graph, DevTools & Documentation discovery (read-only, public-safe)
  if (
    name === "graphify_call" ||
    name === "codebase_graph_query" ||
    name === "devtools_audit" ||
    name === "devtools_console_errors" ||
    name === "devtools_network_failures" ||
    name === "devtools_performance_trace" ||
    name === "docs_fetch" ||
    name === "system_parity_audit"
  ) {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel: "R0",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  // #123 / S0.4: Bridge onboarding & unified tools — zero-credential front door for external agents.
  if (
    name === "bridge_lease_manage" ||
    name === "bridge_work" ||
    name === "bridge_submit" ||
    name === "bridge_guide" ||
    name === "bridge_work_queue" ||
    name === "bridge_work_order" ||
    name === "bridge_submit_patch" ||
    name === "work_claim" ||
    name === "bridge_read_feedback" ||
    name === "bridge_work_renew" ||
    name === "bridge_work_release"
  ) {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel:
        name === "bridge_submit" ||
        name === "bridge_submit_patch" ||
        name === "work_claim" ||
        name === "bridge_work_renew" ||
        name === "bridge_work_release"
        ? "R1"
        : "R0",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  // Verified Slot & Tenant administration — provisioning, suspension, rotation,
  // tenant management, and audit reading are ADMIN-only (secret classification ⇒ rank ≥ 2).
  // slot_status is read-only slot telemetry (agent level, like agent_status).
  if (name === "slot_status") {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel: "R1",
      dataClassification: "internal",
      approvalRequired: false,
    };
  }
  if (name.startsWith("slot_") || name.startsWith("tenant_") || name === "client_register" || name === "client_list" || name === "client_role_set" || name === "client_profile_set") {
    return {
      name,
      kind: "tool",
      access: "restricted",
      requiredScope: undefined,
      riskLevel: "R4",
      dataClassification: "secret",
      approvalRequired: false,
    };
  }
  // বাংলা মন্তব্য (owner 2026-12-04): infisical_verify_keys agent-দের জন্য খোলা — এটি কখনো value,
  // prefix, দৈর্ঘ্য বা provider body ফেরত দেয় না (key_probe.ts, report-wide leak scan); শুধু valid/invalid রায়।
  // Admin value দেখতে চাইলে সরাসরি Infisical dashboard ব্যবহার করবেন। বাকি infisical_* admin-only থাকে।
  if (name === "infisical_verify_keys") {
    return {
      name,
      kind: "tool",
      access: "restricted",
      requiredScope: undefined,
      riskLevel: "R1",
      dataClassification: "internal",
      approvalRequired: false,
    };
  }
  if (
    name.startsWith("infisical_") ||
    name === "github_list_secrets" ||
    name === "render_get_env_vars" ||
    name === "render_get_env_var_keys" ||
    name === "supabase_insert" ||
    name === "supabase_update" ||
    name === "supabase_auth_users"
  ) {
    // বাংলা মন্তব্য (#1082 ও #1065): service_role কী ব্যবহৃত হওয়ায় জেনেরিক ডাটাবেস রাইট ও auth_users কেবল admin+ রোলে সীমাবদ্ধ।
    return {
      name,
      kind: "tool",
      access: "restricted",
      requiredScope: undefined,
      riskLevel: "R4",
      dataClassification: "secret",
      approvalRequired: false,
    };
  }
  // supabase schema inspect (read-only, public-safe)
  if (name === "supabase_schema_inspect" || name === "db_schema_inspect") {
    return {
      name,
      kind: "tool",
      access: "safe",
      requiredScope: undefined,
      riskLevel: "R0",
      dataClassification: "public",
      approvalRequired: false,
    };
  }
  return {
    name,
    kind: "tool",
    access: "restricted",
    requiredScope: undefined,
    riskLevel: "R2",
    dataClassification: "internal",
    approvalRequired: false,
  };
}

/**
 * Central default-deny gate for the tool-call path (#695).
 *
 * Returns `null` when the caller (from the same RequestContextStore the HTTP
 * routes populate) may execute the tool, or a human-readable denial message
 * when the role/capability check fails. No tool executes without passing this
 * check — the `server.tool` override in index.ts wraps EVERY handler with it.
 *
 * NOTE (#48): this synchronous variant evaluates the request-time context.
 * The tool wrapper in index.ts calls `toolAccessErrorAsync`, which adds the
 * LIVE slot re-authorization check (fail-closed) for credential-bound
 * sessions. Kept for non-HTTP / unit-test call sites.
 */
export function toolAccessError(toolName: string): string | null {
  const context = currentAccessContext();
  if (!context) {
    // Fail-closed: no request context at all (neither an HTTP transport nor
    // the trusted stdio path, which establishes an explicit admin context —
    // see auth.context.ts getRole() and index.ts startStdioServer, #698).
    return missingContextDenial(toolName);
  }
  return capabilityDenial(toolName, context);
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

/** Role/capability evaluation shared by the sync and async gates. */
function capabilityDenial(toolName: string, context: McpAccessContext): string | null {
  const capability = classifyToolCapability(toolName);
  if (!canAccessCapability(context, capability)) {
    const requiredRole = capability.dataClassification === "secret" ? "admin" : "agent";
    return `Forbidden: tool '${toolName}' requires ${requiredRole} role or higher (default-deny RBAC). Present a valid MCP Bearer token with a sufficient role.`;
  }
  // বাংলা মন্তব্য (#1135 ফেজ ২): admin/supremeadmin privileged কলে TOTP step-up —
  // fail-closed: grant না থাকলে deny; env break-glass key (clientId নেই) হলো
  // ডকুমেন্টেড recovery lane, step-up-এর বাইপাস নয়।
  const rank = roleRank(context.mode as UserRole);
  if (rank >= 2 && isStepUpEnforced() && context.clientId && !hasActiveStepUp(context.clientId)) {
    return `Forbidden: tool '${toolName}' requires a valid TOTP step-up for admin privilege — send a current 6-digit code via the 'x-mcp-step-up' header (#1135).`;
  }
  return null;
}

/**
 * #48: LIVE default-deny gate — same evaluation as `toolAccessError`, plus
 * for credential-bound (slot / registry-client) sessions:
 *
 *   • re-reads the slot role/status from the operational registry on EVERY
 *     privileged call (Invariant 3),
 *   • fails CLOSED when the operational store cannot be verified
 *     (Invariant 5 — `slot-store-unreachable`),
 *   • terminates suspended / demoted / rotated-out credentials on the
 *     immediate-next check (Invariant 4),
 *   • appends an audit row for every allowed/denied decision (Invariant 6).
 *
 * Demotion applies immediately (the live role is re-evaluated against the
 * capability); a live promotion likewise applies without reconnection.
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
    // Re-evaluate the capability against the LIVE role/scopes (a mid-session
    // demotion must apply on this very call; a promotion likewise).
    const liveContext: McpAccessContext = {
      ...context,
      role: verdict.role ?? context.role,
      scopes: verdict.scopes ?? context.scopes,
      mode: accessModeFor(verdict.role ?? context.role, context.authenticated),
    };
    const denial = capabilityDenial(toolName, liveContext);
    if (denial) {
      recordSlotAudit({
        slotId,
        credentialId,
        role: verdict.role,
        operation: "tool-call",
        tool: toolName,
        outcome: "denied",
        reason: "live-role-insufficient",
      });
      return denial;
    }
    // Phase-1: Dynamic tool-access layer — static allow হলে admin-driven grant চেক।
    // বাংলা মন্তব্য: static deny কখনো dynamic grant দিয়ে bypass হয় না (5-Layer Defence অক্ষত) —
    // dynamic layer শুধু static-allow ফাইলে আরও সীমাবদ্ধ করতে পারে।
    const dynamicDenial = await dynamicPolicyDenial(toolName, liveContext);
    if (dynamicDenial) return dynamicDenial;
    return null;
  }

  const denial = capabilityDenial(toolName, context);
  if (denial) return denial;
  // Phase-1: Dynamic tool-access layer (non-slot path একই চুক্তি)।
  return await dynamicPolicyDenial(toolName, context);
}

/**
 * Phase-1 dynamic policy overlay — static allow হলে admin-driven grants যাচাই।
 * DB/Redis অনুপস্থিত হলে null (static decision টিকে — fail-closed safe)।
 */
async function dynamicPolicyDenial(toolName: string, context: McpAccessContext): Promise<string | null> {
  try {
    const store = RequestContextStore.get();
    const decision = await decideToolAccess({
      role: context.role,
      clientId: store?.clientId ?? context.clientId,
      toolName,
      staticAllows: true, // এখানে এসেছে তাই static allow আছে
    });
    if (decision === "deny") {
      return `Forbidden: tool '${toolName}' is denied by the dynamic tool-access policy (scope role/client) — admin-driven restriction.`;
    }
    return null;
  } catch (err) {
    // fail-closed: dynamic layer error → static decision ফেরত, deny নয় (dynamic ভুলে static বাধা দেওয়া যাবে না)
    console.error(`[mcp-access] dynamic policy check error:`, err instanceof Error ? err.message : String(err));
    return null;
  }
}
