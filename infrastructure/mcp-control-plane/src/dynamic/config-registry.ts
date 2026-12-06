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
import { getDynamicHealthStatus, mapCommonMeta, toCommonRow, upsertDynamicRecord } from "./store-helpers.js";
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
  | "tool_annotation"
  | "tool_profile"
  | "capability_lane";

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
    "dispatch_rule", "event_route", "tool_annotation", "tool_profile", "capability_lane",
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
    "dispatch_rule", "event_route", "tool_annotation", "tool_profile", "capability_lane",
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
    ...mapCommonMeta(row),
    configType: String(row.config_type ?? "") as ConfigType,
    configKey: String(row.config_key ?? ""),
    configValue: (row.config_value ?? {}) as Record<string, unknown>,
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
    ...toCommonRow(entry),
    config_type: entry.configType,
    config_key: entry.configKey,
    config_value: entry.configValue,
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

  return upsertDynamicRecord<ConfigEntry>({
    table: "config_registry",
    auditEvent: "config_registry.set",
    auditEntry: `${v.configType}:${v.configKey}`,
    auditPayload: v.configValue,
    actor,
    existingId: existing?.id,
    row,
    buildEntry: () => ({
      id: existing?.id ?? "",
      configType: v.configType,
      configKey: v.configKey,
      configValue: row.config_value as Record<string, unknown>,
      priority: row.priority as number,
      enabled: row.enabled as boolean,
      description: row.description as string | null,
      updatedBy: actor,
      createdAt: existing?.createdAt ?? "",
      updatedAt: existing?.updatedAt ?? "",
    }),
  });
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

async function resolveConfigOverrides<T>(
  configType: ConfigType,
  staticItems: T[],
  getKey: (item: T) => string,
): Promise<T[]> {
  const overrides = await listConfigEntries(configType);
  if (overrides.length === 0) return staticItems;
  const byKey = new Map(overrides.map((o) => [o.configKey, o]));
  const merged = staticItems.map((item) => {
    const o = byKey.get(getKey(item));
    return o ? ({ ...item, ...(o.configValue as unknown as Partial<T>) } as T) : item;
  });
  for (const o of overrides) {
    if (!staticItems.some((item) => getKey(item) === o.configKey)) {
      merged.push(o.configValue as unknown as T);
    }
  }
  return merged;
}

// ── B17: Docs source resolver ────────────────────────────────────────────────
export const resolveDocsSources = (staticSources: DocsSourceConfig[]): Promise<DocsSourceConfig[]> =>
  resolveConfigOverrides("docs_source", staticSources, (s) => s.name);

// ── B18: Notify channel resolver ────────────────────────────────────────────
export const resolveNotifyChannels = (staticChannels: NotifyChannelConfig[]): Promise<NotifyChannelConfig[]> =>
  resolveConfigOverrides("notify_channel", staticChannels, (c) => c.provider);

// ── B20: Dispatch rule resolver ─────────────────────────────────────────────
export const resolveDispatchRules = (staticRules: DispatchRuleConfig[]): Promise<DispatchRuleConfig[]> =>
  resolveConfigOverrides("dispatch_rule", staticRules, (r) => r.role);

// ── B21: Event route resolver ──────────────────────────────────────────────
export const resolveEventRoutes = (staticRoutes: EventRouteConfig[]): Promise<EventRouteConfig[]> =>
  resolveConfigOverrides("event_route", staticRoutes, (r) => r.event);

// ── B22: Tool annotation resolver ──────────────────────────────────────────
export async function resolveToolAnnotations(
  toolName: string,
  staticAnnotations: ToolAnnotationConfig,
): Promise<ToolAnnotationConfig> {
  const overrides = await listConfigEntries("tool_annotation");
  const entry = overrides.find((o) => o.configKey === toolName);
  return entry ? (entry.configValue as unknown as ToolAnnotationConfig) : staticAnnotations;
}

// ── B23/Rule 12: Tool profile resolver (TOOL_PROFILES → DB-backed) ───────────
export interface ToolProfileConfig {
  tools: string[];
}

let _toolProfileCache: Record<string, readonly string[]> | null = null;

export async function resolveToolProfiles(
  staticProfiles: Record<string, readonly string[]>,
): Promise<Record<string, readonly string[]>> {
  const overrides = await listConfigEntries("tool_profile");
  if (overrides.length === 0) {
    _toolProfileCache = staticProfiles;
    return staticProfiles;
  }
  const merged: Record<string, readonly string[]> = { ...staticProfiles };
  for (const o of overrides) {
    const cfg = o.configValue as unknown as ToolProfileConfig;
    if (cfg?.tools) merged[o.configKey] = cfg.tools;
  }
  _toolProfileCache = merged;
  return merged;
}

/** Sync resolver — for call sites that can't await (cached, fail-closed to static). */
export function getToolProfilesSync(
  staticProfiles: Record<string, readonly string[]>,
): Record<string, readonly string[]> {
  return _toolProfileCache ?? staticProfiles;
}

export function primeToolProfileCache(staticProfiles: Record<string, readonly string[]>): void {
  _toolProfileCache = staticProfiles;
}

// ── Health ───────────────────────────────────────────────────────────────────
export const getConfigRegistryHealth = () => getDynamicHealthStatus(policyEnabled);
