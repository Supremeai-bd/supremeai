/**
 * policy-rules.ts — Phase 2 Dynamic Policy Rules (Control-Plane DB SSOT)
 *
 * Generic admin-decidable rule store covering B5–B13 (provider / service_circle /
 * capability / remediation / tier / signal / improvement / autonomy / approval).
 *
 * Layered design (fail-closed):
 *   DB override (priority-ordered)  ←  admin-decidable, runtime switchable
 *   static code defaults            ←  built-in fallback when DB unavailable
 *
 * Guard set (Part-C):
 *   C1 zod-validated inputs · C2 fail-closed (DB down → static) · C3 rule_id
 *   format · C4 UNIQUE (rule_type, rule_id) · C6 audit logging · C11 kill-switch
 *   (MCP_TOOL_POLICY_ENABLED=off) · C13 idempotent writes.
 */
import { z } from "zod";
import {
  getControlPlaneHealth,
  supabaseSelect,
  supabaseInsert,
  supabaseDelete,
  recordControlPlaneAudit,
  auditFingerprint,
} from "./control-plane-db.js";

export type PolicyRuleType =
  | "provider"
  | "service_circle"
  | "capability"
  | "remediation"
  | "tier"
  | "signal"
  | "improvement"
  | "autonomy"
  | "approval";

export interface PolicyRule {
  id: string;
  ruleType: PolicyRuleType;
  ruleId: string;
  config: Record<string, unknown>;
  priority: number;
  enabled: boolean;
  description: string | null;
  updatedBy: string | null;
  createdAt: string;
  updatedAt: string;
}

/** Map a raw Supabase row (snake_case) to the PolicyRule interface (camelCase). */
function mapPolicyRow(row: Record<string, unknown>): PolicyRule {
  return {
    id: String(row.id ?? ""),
    ruleType: String(row.rule_type ?? "") as PolicyRuleType,
    ruleId: String(row.rule_id ?? ""),
    config: (row.config ?? {}) as Record<string, unknown>,
    priority: Number(row.priority ?? 0),
    enabled: Boolean(row.enabled),
    description: (row.description as string | null) ?? null,
    updatedBy: (row.updated_by as string | null) ?? null,
    createdAt: String(row.created_at ?? ""),
    updatedAt: String(row.updated_at ?? ""),
  };
}

/** Map a PolicyRule back to a Supabase row (snake_case). */
function toSupabaseRow(rule: {
  id?: string;
  ruleType: PolicyRuleType;
  ruleId: string;
  config: Record<string, unknown>;
  priority: number;
  enabled: boolean;
  description: string | null;
  updatedBy: string | null;
}): Record<string, unknown> {
  return {
    ...(rule.id ? { id: rule.id } : {}),
    rule_type: rule.ruleType,
    rule_id: rule.ruleId,
    config: rule.config,
    priority: rule.priority,
    enabled: rule.enabled,
    description: rule.description,
    updated_by: rule.updatedBy,
  };
}

// ── Guard C1: schema validation (zod) ───────────────────────────────────────
const RuleSetInputSchema = z.object({
  ruleType: z.enum([
    "provider", "service_circle", "capability", "remediation",
    "tier", "signal", "improvement", "autonomy", "approval",
  ]),
  ruleId: z
    .string()
    .min(1, "rule_id required")
    .max(128)
    .regex(/^[a-zA-Z0-9._:\-\/]+$/, "rule_id: letters, digits, . _ : - / only"),
  config: z.record(z.string(), z.unknown()).default({}),
  priority: z.number().int().min(0).max(100000).default(100),
  enabled: z.boolean().default(true),
  description: z.string().max(512).nullish(),
});
export type RuleSetInput = z.infer<typeof RuleSetInputSchema>;

const ClearInputSchema = z.object({
  ruleType: z.enum([
    "provider", "service_circle", "capability", "remediation",
    "tier", "signal", "improvement", "autonomy", "approval",
  ]),
  ruleId: z.string().min(1).max(128),
});

// ── Env / kill-switch (C11) ─────────────────────────────────────────────────
function policyEnabled(): boolean {
  return process.env.MCP_TOOL_POLICY_ENABLED !== "off";
}

// ── DB reads ─────────────────────────────────────────────────────────────────
/** Load all enabled rules of a type, ordered by priority desc (highest first). */
export async function listPolicyRules(ruleType: PolicyRuleType): Promise<PolicyRule[]> {
  if (!policyEnabled()) return [];
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return []; // C2 fail-closed
  const filter = `rule_type.eq.${ruleType},enabled.eq.true`;
  const rows = (await supabaseSelect<Record<string, unknown>>("policy_rules", "*", filter)) ?? [];
  return rows.map(mapPolicyRow);
}

/** Load a single rule by (rule_type, rule_id). */
export async function getPolicyRule(
  ruleType: PolicyRuleType,
  ruleId: string,
): Promise<PolicyRule | null> {
  if (!policyEnabled()) return null;
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return null;
  const filter = `rule_type.eq.${ruleType},rule_id.eq.${encodeURIComponent(ruleId)}`;
  const rows = (await supabaseSelect<Record<string, unknown>>("policy_rules", "*", filter)) ?? [];
  return rows.length > 0 ? mapPolicyRow(rows[0]) : null;
}

// ── DB writes (C6 audit, C13 idempotent) ─────────────────────────────────────
/** Upsert a rule. Idempotent: same (type,id) → updates (no duplicate). */
export async function setPolicyRule(
  input: RuleSetInput,
  actor: string,
): Promise<{ ok: boolean; error?: string; rule?: PolicyRule }> {
  if (!policyEnabled()) return { ok: false, error: "policy disabled (kill-switch)" };
  const parsed = RuleSetInputSchema.safeParse(input);
  if (!parsed.success) return { ok: false, error: `invalid input: ${parsed.error.message}` };
  const v = parsed.data;

  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return { ok: false, error: "SSOT unavailable (fail-closed)" };

  const existing = await getPolicyRule(v.ruleType, v.ruleId);
  const row = toSupabaseRow({
    ruleType: v.ruleType,
    ruleId: v.ruleId,
    config: v.config as Record<string, unknown>,
    priority: v.priority,
    enabled: v.enabled,
    description: v.description ?? null,
    updatedBy: actor,
  });

  let result: { ok: boolean; error?: string; rule?: PolicyRule };
  if (existing) {
    // Upsert: same (rule_type, rule_id) UNIQUE guard → update in place (C13 idempotent)
    const ok = await supabaseInsert("policy_rules", { ...row, id: existing.id });
    result = ok
      ? { ok: true, rule: { ...existing, config: row.config as Record<string, unknown>, priority: row.priority as number, enabled: row.enabled as boolean, description: row.description as string | null, updatedBy: actor } }
      : { ok: false, error: "update failed" };
  } else {
    const ok = await supabaseInsert("policy_rules", row);
    result = ok
      ? { ok: true, rule: { id: "", ruleType: v.ruleType, ruleId: v.ruleId, config: row.config as Record<string, unknown>, priority: row.priority as number, enabled: row.enabled as boolean, description: row.description as string | null, updatedBy: actor, createdAt: "", updatedAt: "" } }
      : { ok: false, error: "create failed" };
  }

  if (result.ok) {
    await recordControlPlaneAudit("policy_rule.set", actor, {
      rule: `${v.ruleType}:${v.ruleId}`,
      fingerprint: auditFingerprint(JSON.stringify(v.config)),
    });
  }
  return result;
}

/** Delete a rule by (type, id). */
export async function clearPolicyRule(
  ruleType: PolicyRuleType,
  ruleId: string,
  actor: string,
): Promise<{ ok: boolean; error?: string }> {
  if (!policyEnabled()) return { ok: false, error: "policy disabled (kill-switch)" };
  const parsed = ClearInputSchema.safeParse({ ruleType, ruleId });
  if (!parsed.success) return { ok: false, error: `invalid input: ${parsed.error.message}` };

  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return { ok: false, error: "SSOT unavailable (fail-closed)" };

  const existing = await getPolicyRule(ruleType, ruleId);
  if (!existing) return { ok: false, error: "rule not found" };

  const ok = await supabaseDelete("policy_rules", `id.eq.${existing.id}`);
  if (ok) {
    await recordControlPlaneAudit("policy_rule.clear", actor, {
      rule: `${ruleType}:${ruleId}`,
      fingerprint: auditFingerprint(existing.id),
    });
  }
  return ok ? { ok: true } : { ok: false, error: "delete failed" };
}

// ── Typed resolvers: merge DB overrides over static code defaults (fail-closed) ──
//
// Each resolver returns the effective rule list. DB rules with higher priority
// override (replace) the static entry with the same rule_id; DB rules with new
// rule_ids are added; static entries remain when DB has no override.

export interface ProviderRuleConfig {
  displayName: string;
  description: string;
  authType: "api_key" | "oauth" | "service_account" | "none";
}

export interface ServiceCircleRuleConfig {
  circle: string;
  requiredEnv: string[];
}

export interface CapabilityRuleConfig {
  capabilities: string[];
}

export interface RemediationRuleConfig {
  description: string;
  confidence: number;
  /** condition expression: provider, type, message_contains */
  condition: { provider?: string; type?: string; messageContains?: string };
  action: { kind: string; params: Record<string, unknown> };
}

export interface TierRuleConfig {
  tier: "TIER1" | "TIER2" | "TIER3";
  /** regex source string (compiled at resolve time) */
  pattern: string;
}

export interface SignalRuleConfig {
  criticality: number;
  weight: number;
  /** regex source string */
  pattern: string;
}

export interface ImprovementRuleConfig {
  minImprovementScore: number;
  improveWeight: number;
  regressWeight: number;
  escalateSeverityAtOrAbove: "none" | "low" | "medium" | "high";
}

export interface AutonomyRuleConfig {
  /** auto-execute confidence threshold */
  autoExecuteThreshold: number;
}

export interface ApprovalRuleConfig {
  /** risk level requiring HITL approval */
  approvalRequiredRisk: string;
}

// ── Provider resolver (B5) ───────────────────────────────────────────────────
export async function resolveProviders<T extends { name: string }>(
  staticProviders: T[],
): Promise<T[]> {
  const overrides = await listPolicyRules("provider");
  if (overrides.length === 0) return staticProviders;
  const byId = new Map(overrides.map((o) => [o.ruleId, o]));
  return staticProviders.map((p) => {
    const o = byId.get(p.name);
    return o ? ({ ...p, ...o.config } as T) : p;
  });
}

// ── Service circle resolver (B6) ─────────────────────────────────────────────
export async function resolveServiceCircles<T extends { provider: string }>(
  staticDescriptors: T[],
): Promise<T[]> {
  const overrides = await listPolicyRules("service_circle");
  if (overrides.length === 0) return staticDescriptors;
  const byId = new Map(overrides.map((o) => [o.ruleId, o]));
  return staticDescriptors.map((d) => {
    const o = byId.get(d.provider);
    return o ? ({ ...d, ...o.config } as T) : d;
  });
}

// ── Capability resolver (B7) ────────────────────────────────────────────────
export async function resolveCapabilityRequirements(
  staticRequirements: Record<string, string[]>,
): Promise<Record<string, string[]>> {
  const overrides = await listPolicyRules("capability");
  if (overrides.length === 0) return staticRequirements;
  const merged: Record<string, string[]> = { ...staticRequirements };
  for (const o of overrides) {
    const cfg = o.config as unknown as CapabilityRuleConfig;
    if (cfg?.capabilities) merged[o.ruleId] = cfg.capabilities;
  }
  return merged;
}

// ── Remediation resolver (B8) ───────────────────────────────────────────────
export async function resolveRemediationOverrides(): Promise<Record<string, RemediationRuleConfig>> {
  const overrides = await listPolicyRules("remediation");
  const out: Record<string, RemediationRuleConfig> = {};
  for (const o of overrides) {
    out[o.ruleId] = o.config as unknown as RemediationRuleConfig;
  }
  return out;
}

// ── Tier resolver (B9) ──────────────────────────────────────────────────────
export async function resolveTierOverrides(): Promise<Record<string, TierRuleConfig>> {
  const overrides = await listPolicyRules("tier");
  const out: Record<string, TierRuleConfig> = {};
  for (const o of overrides) {
    out[o.ruleId] = o.config as unknown as TierRuleConfig;
  }
  return out;
}

// ── Signal resolver (B10) ───────────────────────────────────────────────────
export async function resolveSignalOverrides(): Promise<Record<string, SignalRuleConfig>> {
  const overrides = await listPolicyRules("signal");
  const out: Record<string, SignalRuleConfig> = {};
  for (const o of overrides) {
    out[o.ruleId] = o.config as unknown as SignalRuleConfig;
  }
  return out;
}

// ── Improvement resolver (B11) ─────────────────────────────────────────────
export async function resolveImprovementPolicy(
  staticPolicy: ImprovementRuleConfig,
): Promise<ImprovementRuleConfig> {
  const overrides = await listPolicyRules("improvement");
  const first = overrides.find((o) => o.ruleId === "default");
  return first ? (first.config as unknown as ImprovementRuleConfig) : staticPolicy;
}

// ── Autonomy resolver (B12) ─────────────────────────────────────────────────
export async function resolveAutonomyThreshold(staticThreshold: number): Promise<number> {
  const overrides = await listPolicyRules("autonomy");
  const first = overrides.find((o) => o.ruleId === "auto_execute_threshold");
  if (first) {
    const v = (first.config as unknown as AutonomyRuleConfig)?.autoExecuteThreshold;
    if (typeof v === "number" && v >= 0 && v <= 1) return v;
  }
  return staticThreshold;
}

// ── Approval resolver (B13) ──────────────────────────────────────────────────
export async function resolveApprovalRules(
  staticRules: Record<string, ApprovalRuleConfig>,
): Promise<Record<string, ApprovalRuleConfig>> {
  const overrides = await listPolicyRules("approval");
  if (overrides.length === 0) return staticRules;
  const merged: Record<string, ApprovalRuleConfig> = { ...staticRules };
  for (const o of overrides) {
    merged[o.ruleId] = o.config as unknown as ApprovalRuleConfig;
  }
  return merged;
}

// ── Health ───────────────────────────────────────────────────────────────────
export async function getPolicyRulesHealth() {
  const health = await getControlPlaneHealth();
  return {
    ssotAvailable: health.ssotAvailable,
    cacheAvailable: health.cacheAvailable,
    denyMode: health.denyMode,
    enabled: policyEnabled(),
  };
}
