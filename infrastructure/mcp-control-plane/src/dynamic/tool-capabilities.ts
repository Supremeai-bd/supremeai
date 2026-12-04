/**
 * tool-capabilities.ts — Rule 12 Hard Cut (Phase 1)
 *
 * DB-driven tool-capability registry that replaces the 199 if/else
 * classifyToolCapability(). Capability metadata now lives in the
 * `tool_capabilities` SSOT table (pattern-based: exact | prefix).
 *
 * Layered design (fail-closed):
 *   DB registry (priority-ordered)  ←  admin-decidable
 *   embedded seed map               ←  static fallback when DB unavailable
 *
 * The embedded seed map holds the SAME data as the migration seed — no
 * branching logic, just data — so fail-closed fallback never changes behavior.
 */
import {
  getControlPlaneHealth,
  supabaseSelect,
} from "./control-plane-db.js";
import type { McpCapabilityMetadata } from "../policy/mcp-access.js";

// ── Capability metadata shape (mirrors mcp-access.ts McpCapabilityMetadata) ──
export interface ToolCapabilityRule {
  patternType: "exact" | "prefix";
  pattern: string;
  access: "safe" | "restricted";
  riskLevel: "R0" | "R1" | "R2" | "R3" | "R4" | "R5" | "R6";
  dataClass: "public" | "internal" | "secret";
  requiredScope: string | null;
  approvalRequired: boolean;
  priority: number;
}

/** Embedded seed — identical to migration seed (fail-closed fallback, no logic). */
const SEED_RULES: ToolCapabilityRule[] = [
  // exact safe R0 public
  { patternType:"exact", pattern:"system_inspect", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"system_summary", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"system_health", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:"health:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"status", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_schema_inspect", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"db_schema_inspect", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"graphify_call", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"codebase_graph_query", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"devtools_audit", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"devtools_console_errors", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"devtools_network_failures", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"devtools_performance_trace", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"docs_fetch", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R1 internal
  { patternType:"exact", pattern:"system_diagnose", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"system_deep_diagnose", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"slot_status", access:"safe", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"infisical_verify_keys", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  // exact safe R1 public (agent + bridge)
  { patternType:"exact", pattern:"agent_status", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"agent_heartbeat", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_lease_manage", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_work", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_guide", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_work_queue", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_work_order", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_read_feedback", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_submit", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_submit_patch", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"work_claim", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_work_renew", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"bridge_work_release", access:"safe", riskLevel:"R1", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R4 secret
  { patternType:"exact", pattern:"client_register", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_list", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_role_set", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_profile_set", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_list_secrets", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"render_get_env_vars", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"render_get_env_var_keys", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_insert", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_update", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_auth_users", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // prefix
  { patternType:"prefix", pattern:"slot_", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:150 },
  { patternType:"prefix", pattern:"tenant_", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:150 },
  { patternType:"prefix", pattern:"infisical_", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:150 },
  // default
  { patternType:"exact", pattern:"__default__", access:"restricted", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:1 },
];

// ── DB row mapping (snake_case ↔ camelCase) ───────────────────────────────────
function mapCapRow(row: Record<string, unknown>): ToolCapabilityRule {
  return {
    patternType: String(row.pattern_type) as "exact" | "prefix",
    pattern: String(row.pattern),
    access: String(row.access) as "safe" | "restricted",
    riskLevel: String(row.risk_level) as ToolCapabilityRule["riskLevel"],
    dataClass: String(row.data_class) as "public" | "internal" | "secret",
    requiredScope: (row.required_scope as string | null) ?? null,
    approvalRequired: Boolean(row.approval_required),
    priority: Number(row.priority ?? 0),
  };
}

// ── Load rules from DB (fail-closed: DB down → seed) ─────────────────────────
let _cache: ToolCapabilityRule[] | null = null;

export async function loadCapabilityRules(): Promise<ToolCapabilityRule[]> {
  if (_cache) return _cache;
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) {
    _cache = SEED_RULES; // C2 fail-closed
    return _cache;
  }
  const rows = (await supabaseSelect<Record<string, unknown>>("tool_capabilities", "*")) ?? [];
  if (rows.length === 0) {
    _cache = SEED_RULES;
    return _cache;
  }
  _cache = rows.map(mapCapRow).sort((a, b) => b.priority - a.priority);
  return _cache;
}

export function invalidateCapabilityCache(): void {
  _cache = null;
}

// ── Pattern matching: highest-priority match wins ───────────────────────────
function matchRule(name: string, rules: ToolCapabilityRule[]): ToolCapabilityRule {
  for (const rule of rules) {
    if (rule.patternType === "exact" && rule.pattern === name) return rule;
  }
  for (const rule of rules) {
    if (rule.patternType === "prefix" && name.startsWith(rule.pattern)) return rule;
  }
  // default (guaranteed present in seed)
  return rules.find((r) => r.pattern === "__default__") ?? rules[rules.length - 1];
}

/**
 * Async capability resolver — replaces classifyToolCapability().
 * Reads from DB registry (fail-closed: DB down → seed map).
 */
export async function getToolCapability(name: string): Promise<McpCapabilityMetadata> {
  const rules = await loadCapabilityRules();
  const rule = matchRule(name, rules);
  return {
    name,
    kind: "tool",
    access: rule.access,
    requiredScope: rule.requiredScope ?? undefined,
    riskLevel: rule.riskLevel,
    dataClassification: rule.dataClass,
    approvalRequired: rule.approvalRequired,
  };
}

/**
 * Sync capability resolver — for call sites that can't await.
 * Uses cached rules (seed after first load, or seed immediately if never loaded).
 */
export function getToolCapabilitySync(name: string): McpCapabilityMetadata {
  const rules = _cache ?? SEED_RULES;
  const rule = matchRule(name, rules);
  return {
    name,
    kind: "tool",
    access: rule.access,
    requiredScope: rule.requiredScope ?? undefined,
    riskLevel: rule.riskLevel,
    dataClassification: rule.dataClass,
    approvalRequired: rule.approvalRequired,
  };
}

/** Seed the cache from embedded rules (called at startup). */
export function primeCapabilityCache(): void {
  _cache = SEED_RULES;
}

export async function getCapabilityRegistryHealth() {
  const health = await getControlPlaneHealth();
  return {
    ssotAvailable: health.ssotAvailable,
    cacheAvailable: health.cacheAvailable,
    denyMode: health.denyMode,
    ruleCount: (_cache ?? SEED_RULES).length,
    source: health.ssotAvailable ? "db" : "seed",
  };
}
