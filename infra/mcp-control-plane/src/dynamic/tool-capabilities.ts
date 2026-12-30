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
  { patternType:"exact", pattern:"hf_model_status", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:"system:read", approvalRequired:false, priority:200 },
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
  // P1 auditor diagnostics (2026-12-27): system_parity_audit is a read-only
  // audit (readOnlyHint) already in the readonly tool profile, but fell to
  // the restricted default — classify internal + audit:read so authenticated
  // viewer/auditor clients (Code Smell / Coverage auditors) can call it while
  // anonymous public_viewer stays excluded by the internal data class.
  { patternType:"exact", pattern:"system_parity_audit", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:"audit:read", approvalRequired:false, priority:200 },
  // P1 auditor diagnostics follow-up (2026-12-27 audit): DB-registered
  // read-only auditor tools (backing impls in apps/core tools/). Wire
  // names carry spaces. safe/internal + audit:read: viewer-tier auditors
  // in, anonymous public_viewer out (internal class). decideToolAccess
  // never lets a DB grant override a static denial, so the seed rule is
  // the enabling layer; per-client DB grants can still narrow further.
  { patternType:"exact", pattern:"Code Smell Detector", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:"audit:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"Coverage Auditor", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:"audit:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"Cost Auditor", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:"audit:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"docs_fetch", access:"safe", riskLevel:"R0", dataClass:"public", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R1 internal
  { patternType:"exact", pattern:"system_diagnose", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"system_deep_diagnose", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:"system:read", approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"slot_status", access:"safe", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"infisical_verify_keys", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  // বাংলা (২০২৬-১২-৩০): rotation *request* (metadata-only) — exact rule prefix-এর
  // (infisical_ R4 secret) উপরে জিতে; আসল মান-লেখা admin-ই করে dashboard-এ।
  { patternType:"exact", pattern:"infisical_request_rotation", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  // বাংলা (২০২৬-১২-৩০): inventory/status — নাম ও sync অবস্থা মাত্র, কোনো মান নয়।
  { patternType:"exact", pattern:"infisical_audit_secrets", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"infisical_sync_status", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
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
  // বাংলা (২০২৬-১২-৩০): ফাইল লেখা/মোছা — schema R1-এর সাথে মিল; আসল branch-governance
  // ও secret-scan টুল-ভিতরে (foreign branch → HITL)। delete-এ approvalRequired সত্য
  // (টুল foreign branch-এ HITL তৈরি করে; agent-namespace branch-এ স্বায়ত্ত)।
  { patternType:"exact", pattern:"github_push_file", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_delete_file", access:"restricted", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:true, priority:200 },
  // বাংলা (২০২৬-১২-৩০): দুটো টুলই নাম/উপস্থিতি-মাত্র (মান কখনো ফেরত নয় — টুল-contract) —
  // secret-class হলে agent (rank>=1) canAccessCapability-তে ব্লক হতো; এখন internal
  // restricted = agent+ অ্যাক্সেস, admin DB reclassification দিয়ে বদলাতে পারে।
  { patternType:"exact", pattern:"render_get_env_vars", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"render_get_env_var_keys", access:"restricted", riskLevel:"R1", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_insert", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_update", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_auth_users", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R4 secret — #2295 Tier-1 (no handler guard / owner-only)
  { patternType:"exact", pattern:"autonomy_enable", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"autonomy_kill_switch", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"supabase_update_auth_config", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_approve_workflow_run", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_rerun_workflow", access:"safe", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  // বাংলা (২০২৬-১২-৩০): branch-claim visibility read-only (R0) — handler-এও agent+ gate।
  { patternType:"exact", pattern:"github_branch_claims", access:"safe", riskLevel:"R0", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  // #2295 follow-up: workflow cancel — rerun/approve-এর সমপর্যায়ের mutator
  // (handler-এ assertWorkflowRunMutatorও আছে; secret default মানেই agent-deny)।
  { patternType:"exact", pattern:"github_cancel_workflow_run", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"orchestrator_dispatch", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"memory_wipe_memory", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R4 secret — #2295 Tier-2 (destructive / external infra)
  { patternType:"exact", pattern:"client_set_role", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_set_profile", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_approve", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_revoke", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_rotate_token", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // বাংলা (২০২৬-১২-৩০): agent redeploy *initiate* করতে পারে — executor policy
  // (render/deploy = R2) HITL approval ছাড়া execute করে না, approvalRequired:true তাই।
  { patternType:"exact", pattern:"action_render_deploy", access:"restricted", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:true, priority:200 },
  // বাংলা (২০২৬-১২-৩০): env SET — executor R2 HITL (deploy-এর একই স্তর); মান কখনো
  // ফেরত নয়, approval value-hash-এ বাঁধা (action.render_set_env_var)।
  { patternType:"exact", pattern:"action_render_set_env_var", access:"restricted", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:true, priority:200 },
  // বাংলা (২০২৬-১২-৩০): approval mining report — read-only, handler-এ admin-scope gate।
  { patternType:"exact", pattern:"tool_policy_mining_report", access:"restricted", riskLevel:"R2", dataClass:"internal", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"policy_approve", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"remote_call", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"system_execute", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"marketplace_register_plugin", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"marketplace_connect_plugin", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_register_mcp_server", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"client_discover_mcp_server", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_delete_stale_branches", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"action_redis_flush", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"action_cloudflare_purge", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"misc_kaggle_push_kernel", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // exact restricted R4 secret — integrations addendum (destructive / governance, #2295)
  { patternType:"exact", pattern:"supabase_delete_rows", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"redis_set_key", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"redis_delete_key", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"neon_create_branch", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"neon_delete_branch", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"launchdarkly_toggle_flag", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"launchdarkly_create_flag", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"uptimerobot_create_monitor", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"uptimerobot_set_monitor_status", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"trigger_run_task", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"pr_queue_re_rank", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_edit_issue", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  { patternType:"exact", pattern:"github_close_issue", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:200 },
  // prefix
  { patternType:"prefix", pattern:"slot_", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:150 },
  { patternType:"prefix", pattern:"tenant_", access:"restricted", riskLevel:"R4", dataClass:"secret", requiredScope:null, approvalRequired:false, priority:150 },
  // বাংলা (২০২৬-১২-৩০): prefix secret-ই থাকে (get/set_secret জাতীয় মান-ঘেঁষা টুল
  // admin-only) — শুধু metadata-inventory টুলদুটো নিচে exact internal rule পায়
  // (priority 200 > 150, exact জিতে): কোন secret আছে/সমন্বয় অবস্থা agent দেখতে পারে,
  // মান পড়া/লেখা নয়। নতুন মান-প্রকাশকারী infisical_* টুল এলে prefix-ই তাকে admin-এ রাখবে।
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
// বাংলা মন্তব্য: admin UI অন্য process থেকে লেখে; bounded TTL ছাড়া seed চিরস্থায়ী হয়ে যায়।
const CAPABILITY_CACHE_TTL_MS = 30_000;
let _loadedAt = 0;
let _source: "db" | "seed" = "seed";
let _loading: Promise<ToolCapabilityRule[]> | null = null;
let _generation = 0;

export async function loadCapabilityRules(): Promise<ToolCapabilityRule[]> {
  if (_cache && Date.now() - _loadedAt < CAPABILITY_CACHE_TTL_MS) return _cache;
  if (_loading) return _loading;
  const generation = _generation;
  const pending = (async () => {
    const health = await getControlPlaneHealth();
    const rows = health.ssotAvailable
      ? await supabaseSelect<Record<string, unknown>>("tool_capabilities", "*")
      : null;
    const rules = rows?.length ? rows.map(mapCapRow).sort((a, b) => b.priority - a.priority) : SEED_RULES;
    // বাংলা মন্তব্য: write-এর আগের in-flight read নতুন invalidation মুছে দিতে পারবে না।
    if (generation === _generation) {
      _cache = rules;
      _loadedAt = Date.now();
      _source = rows?.length ? "db" : "seed";
    }
    return rules;
  })();
  _loading = pending;
  try { return await pending; }
  finally { if (_loading === pending) _loading = null; }
}

export function invalidateCapabilityCache(): void {
  _generation += 1;
  _cache = null;
  _loadedAt = 0;
  _loading = null;
  _source = "seed";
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
  return rules.find((r) => r.pattern === "__default__") ?? SEED_RULES.find((r) => r.pattern === "__default__")!;
}

/**
 * Async capability resolver — replaces classifyToolCapability().
 * Reads from DB registry (fail-closed: DB down → seed map).
 */
function resolveFromRules(name: string, rules: ToolCapabilityRule[]): McpCapabilityMetadata {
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

export async function getToolCapability(name: string): Promise<McpCapabilityMetadata> {
  return resolveFromRules(name, await loadCapabilityRules());
}

/**
 * Sync capability resolver — for call sites that can't await.
 * Uses cached rules (seed after first load, or seed immediately if never loaded).
 */
export function getToolCapabilitySync(name: string): McpCapabilityMetadata {
  return resolveFromRules(name, _cache ?? SEED_RULES);
}

/** Seed the cache from embedded rules (called at startup). */
export function primeCapabilityCache(): void {
  invalidateCapabilityCache();
  _cache = SEED_RULES;
}

export async function getCapabilityRegistryHealth() {
  const health = await getControlPlaneHealth();
  return {
    ssotAvailable: health.ssotAvailable,
    cacheAvailable: health.cacheAvailable,
    denyMode: health.denyMode,
    ruleCount: (_cache ?? SEED_RULES).length,
    source: _source,
    refreshIntervalMs: CAPABILITY_CACHE_TTL_MS,
  };
}
