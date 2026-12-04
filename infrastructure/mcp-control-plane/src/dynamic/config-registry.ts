/**
 * config-registry.ts — Phase 3 Dynamic Config Registry (Control-Plane DB SSOT)
 *
 * Generic admin-decidable config store covering B14–B22 (label_policy /
 * docs_source / notify_channel / dispatch_rule / event_route / tool_annotation).
 *
 * Layered design (fail-closed):
 *   DB override (priority-ordered)  ←  admin-decidable, runtime switchable
 *   static config defaults          ←  built-in fallback when DB unavailable
 *
 * Guard set (Part-C):
 *   C1 zod-validated inputs · C2 fail-closed (DB down → static) · C3 config_key
 *   format · C4 UNIQUE (config_type, config_key) · C6 audit logging · C11
 *   kill-switch · C13 idempotent writes.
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

export type ConfigType =
  | "label_policy"
  | "docs_source"
  | "notify_channel"
  | "dispatch_rule"
  | "event_route"
  | "tool_annotation";

export interface ConfigEntry {
  id: string;
  configType: ConfigType;
  configKey: string;
  configValue: Record<string, unknown>;
  priority: number;
  enabled: boolean;
  description: string | null;
  updatedBy: string | null;
  createdAt: string;
  updatedAt: string;
}

// ── Guard C1: schema validation (zod) ───────────────────────────────────────
const ConfigSetInputSchema = z.object({
  configType: z.enum([
    "label_policy", "docs_source", "notify_channel",
    "dispatch_rule", "event_route", "tool_annotation",
  ]),
  configKey: z
    .string()
    .min(1, "config_key required")
    .max(128)
    .regex(/^[a-zA-Z0-9._:\-\/]+$/, "config_key: letters, digits, . _ : - / only"),
  configValue: z.record(z.string(), z.unknown()).default({}),
  priority: z.number().int().min(0).max(100000).default(100),
  enabled: z.boolean().default(true),
  description: z.string().max(512).nullish(),
});
export type ConfigSetInput = z.infer<typeof ConfigSetInputSchema>;

const ClearInputSchema = z.object({
  configType: z.enum([
    "label_policy", "docs_source", "notify_channel",
    "dispatch_rule", "event_route", "tool_annotation",
  ]),
  configKey: z.string().min(1).max(128),
});

// ── Env / kill-switch (C11) ─────────────────────────────────────────────────
function policyEnabled(): boolean {
  return process.env.MCP_TOOL_POLICY_ENABLED !== "off";
}

// ── Row mapping (snake_case ↔ camelCase) ─────────────────────────────────────
function mapConfigRow(row: Record<string, unknown>): ConfigEntry {
  return {
    id: String(row.id ?? ""),
    configType: String(row.config_type ?? "") as ConfigType,
    configKey: String(row.config_key ?? ""),
    configValue: (row.config_value ?? {}) as Record<string, unknown>,
    priority: Number(row.priority ?? 0),
    enabled: Boolean(row.enabled),
    description: (row.description as string | null) ?? null,
    updatedBy: (row.updated_by as string | null) ?? null,
    createdAt: String(row.created_at ?? ""),
    updatedAt: String(row.updated_at ?? ""),
  };
}

function toSupabaseRow(entry: {
  id?: string;
  configType: ConfigType;
  configKey: string;
  configValue: Record<string, unknown>;
  priority: number;
  enabled: boolean;
  description: string | null;
  updatedBy: string | null;
}): Record<string, unknown> {
  return {
    ...(entry.id ? { id: entry.id } : {}),
    config_type: entry.configType,
    config_key: entry.configKey,
    config_value: entry.configValue,
    priority: entry.priority,
    enabled: entry.enabled,
    description: entry.description,
    updated_by: entry.updatedBy,
  };
}

// ── DB reads ─────────────────────────────────────────────────────────────────
/** Load all enabled config entries of a type, ordered by priority desc. */
export async function listConfigEntries(configType: ConfigType): Promise<ConfigEntry[]> {
  if (!policyEnabled()) return [];
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return []; // C2 fail-closed
  const filter = `config_type.eq.${configType},enabled.eq.true`;
  const rows = (await supabaseSelect<Record<string, unknown>>("config_registry", "*", filter)) ?? [];
  return rows.map(mapConfigRow);
}

/** Load a single config entry by (config_type, config_key). */
export async function getConfigEntry(
  configType: ConfigType,
  configKey: string,
): Promise<ConfigEntry | null> {
  if (!policyEnabled()) return null;
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return null;
  const filter = `config_type.eq.${configType},config_key.eq.${encodeURIComponent(configKey)}`;
  const rows = (await supabaseSelect<Record<string, unknown>>("config_registry", "*", filter)) ?? [];
  return rows.length > 0 ? mapConfigRow(rows[0]) : null;
}

// ── DB writes (C6 audit, C13 idempotent) ─────────────────────────────────────
/** Upsert a config entry. Idempotent: same (type,key) → updates (no duplicate). */
export async function setConfigEntry(
  input: ConfigSetInput,
  actor: string,
): Promise<{ ok: boolean; error?: string; entry?: ConfigEntry }> {
  if (!policyEnabled()) return { ok: false, error: "policy disabled (kill-switch)" };
  const parsed = ConfigSetInputSchema.safeParse(input);
  if (!parsed.success) return { ok: false, error: `invalid input: ${parsed.error.message}` };
  const v = parsed.data;

  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return { ok: false, error: "SSOT unavailable (fail-closed)" };

  const existing = await getConfigEntry(v.configType, v.configKey);
  const row = toSupabaseRow({
    configType: v.configType,
    configKey: v.configKey,
    configValue: v.configValue as Record<string, unknown>,
    priority: v.priority,
    enabled: v.enabled,
    description: v.description ?? null,
    updatedBy: actor,
  });

  let result: { ok: boolean; error?: string; entry?: ConfigEntry };
  if (existing) {
    const ok = await supabaseInsert("config_registry", { ...row, id: existing.id });
    result = ok
      ? { ok: true, entry: { ...existing, configValue: row.config_value as Record<string, unknown>, priority: row.priority as number, enabled: row.enabled as boolean, description: row.description as string | null, updatedBy: actor } }
      : { ok: false, error: "update failed" };
  } else {
    const ok = await supabaseInsert("config_registry", row);
    result = ok
      ? { ok: true, entry: { id: "", configType: v.configType, configKey: v.configKey, configValue: row.config_value as Record<string, unknown>, priority: row.priority as number, enabled: row.enabled as boolean, description: row.description as string | null, updatedBy: actor, createdAt: "", updatedAt: "" } }
      : { ok: false, error: "create failed" };
  }

  if (result.ok) {
    await recordControlPlaneAudit("config_registry.set", actor, {
      entry: `${v.configType}:${v.configKey}`,
      fingerprint: auditFingerprint(JSON.stringify(v.configValue)),
    });
  }
  return result;
}

/** Delete a config entry by (type, key). */
export async function clearConfigEntry(
  configType: ConfigType,
  configKey: string,
  actor: string,
): Promise<{ ok: boolean; error?: string }> {
  if (!policyEnabled()) return { ok: false, error: "policy disabled (kill-switch)" };
  const parsed = ClearInputSchema.safeParse({ configType, configKey });
  if (!parsed.success) return { ok: false, error: `invalid input: ${parsed.error.message}` };

  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return { ok: false, error: "SSOT unavailable (fail-closed)" };

  const existing = await getConfigEntry(configType, configKey);
  if (!existing) return { ok: false, error: "entry not found" };

  const ok = await supabaseDelete("config_registry", `id.eq.${existing.id}`);
  if (ok) {
    await recordControlPlaneAudit("config_registry.clear", actor, {
      entry: `${configType}:${configKey}`,
      fingerprint: auditFingerprint(existing.id),
    });
  }
  return ok ? { ok: true } : { ok: false, error: "delete failed" };
}

// ── Typed resolvers: merge DB overrides over static defaults (fail-closed) ──

export interface LabelPolicyConfig {
  version: number;
  human: Record<string, string[]>;
  aliases: Record<string, string>;
  system_exact: string[];
  system_patterns: string[];
  canonical_color: string;
  protected_labels: string[];
}

export interface DocsSourceConfig {
  name: string;
  baseUrl: string;
  description?: string;
}

export interface NotifyChannelConfig {
  provider: "telegram" | "discord" | "webhook";
  target: string;
  template?: string;
  enabled: boolean;
}

export interface DispatchRuleConfig {
  role: string;
  slot: string;
  priority: number;
}

export interface EventRouteConfig {
  event: string;
  handler: string;
  enabled: boolean;
}

export interface ToolAnnotationConfig {
  readOnlyHint: boolean;
  idempotentHint: boolean;
  destructiveHint: boolean;
  openWorldHint: boolean;
}

// ── B14: Label policy resolver ──────────────────────────────────────────────
export async function resolveLabelPolicy(
  staticPolicy: LabelPolicyConfig,
): Promise<LabelPolicyConfig> {
  const overrides = await listConfigEntries("label_policy");
  const first = overrides.find((o) => o.configKey === "default");
  return first ? (first.configValue as unknown as LabelPolicyConfig) : staticPolicy;
}

// ── B17: Docs source resolver ────────────────────────────────────────────────
export async function resolveDocsSources(
  staticSources: DocsSourceConfig[],
): Promise<DocsSourceConfig[]> {
  const overrides = await listConfigEntries("docs_source");
  if (overrides.length === 0) return staticSources;
  const byKey = new Map(overrides.map((o) => [o.configKey, o]));
  // merge: DB overrides replace by configKey; new keys appended
  const merged = staticSources.map((s) => {
    const o = byKey.get(s.name);
    return o ? ({ ...s, ...(o.configValue as unknown as Partial<DocsSourceConfig>) } as DocsSourceConfig) : s;
  });
  for (const o of overrides) {
    if (!staticSources.some((s) => s.name === o.configKey)) {
      merged.push(o.configValue as unknown as DocsSourceConfig);
    }
  }
  return merged;
}

// ── B18: Notify channel resolver ────────────────────────────────────────────
export async function resolveNotifyChannels(
  staticChannels: NotifyChannelConfig[],
): Promise<NotifyChannelConfig[]> {
  const overrides = await listConfigEntries("notify_channel");
  if (overrides.length === 0) return staticChannels;
  const byKey = new Map(overrides.map((o) => [o.configKey, o]));
  const merged = staticChannels.map((c) => {
    const o = byKey.get(c.provider);
    return o ? ({ ...c, ...(o.configValue as unknown as Partial<NotifyChannelConfig>) } as NotifyChannelConfig) : c;
  });
  for (const o of overrides) {
    if (!staticChannels.some((c) => c.provider === o.configKey)) {
      merged.push(o.configValue as unknown as NotifyChannelConfig);
    }
  }
  return merged;
}

// ── B20: Dispatch rule resolver ─────────────────────────────────────────────
export async function resolveDispatchRules(
  staticRules: DispatchRuleConfig[],
): Promise<DispatchRuleConfig[]> {
  const overrides = await listConfigEntries("dispatch_rule");
  if (overrides.length === 0) return staticRules;
  const byKey = new Map(overrides.map((o) => [o.configKey, o]));
  const merged = staticRules.map((r) => {
    const o = byKey.get(r.role);
    return o ? ({ ...r, ...(o.configValue as unknown as Partial<DispatchRuleConfig>) } as DispatchRuleConfig) : r;
  });
  for (const o of overrides) {
    if (!staticRules.some((r) => r.role === o.configKey)) {
      merged.push(o.configValue as unknown as DispatchRuleConfig);
    }
  }
  return merged;
}

// ── B21: Event route resolver ──────────────────────────────────────────────
export async function resolveEventRoutes(
  staticRoutes: EventRouteConfig[],
): Promise<EventRouteConfig[]> {
  const overrides = await listConfigEntries("event_route");
  if (overrides.length === 0) return staticRoutes;
  const byKey = new Map(overrides.map((o) => [o.configKey, o]));
  const merged = staticRoutes.map((r) => {
    const o = byKey.get(r.event);
    return o ? ({ ...r, ...(o.configValue as unknown as Partial<EventRouteConfig>) } as EventRouteConfig) : r;
  });
  for (const o of overrides) {
    if (!staticRoutes.some((r) => r.event === o.configKey)) {
      merged.push(o.configValue as unknown as EventRouteConfig);
    }
  }
  return merged;
}

// ── B22: Tool annotation resolver ──────────────────────────────────────────
export async function resolveToolAnnotations(
  toolName: string,
  staticAnnotations: ToolAnnotationConfig,
): Promise<ToolAnnotationConfig> {
  const overrides = await listConfigEntries("tool_annotation");
  const entry = overrides.find((o) => o.configKey === toolName);
  return entry ? (entry.configValue as unknown as ToolAnnotationConfig) : staticAnnotations;
}

// ── Health ───────────────────────────────────────────────────────────────────
export async function getConfigRegistryHealth() {
  const health = await getControlPlaneHealth();
  return {
    ssotAvailable: health.ssotAvailable,
    cacheAvailable: health.cacheAvailable,
    denyMode: health.denyMode,
    enabled: policyEnabled(),
  };
}
