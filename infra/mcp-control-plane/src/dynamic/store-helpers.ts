import { auditFingerprint, getControlPlaneHealth, recordControlPlaneAudit, supabaseInsert } from "./control-plane-db.js";

export async function getDynamicHealthStatus(policyEnabled: () => boolean) {
  const health = await getControlPlaneHealth();
  return {
    ssotAvailable: health.ssotAvailable,
    cacheAvailable: health.cacheAvailable,
    denyMode: health.denyMode,
    enabled: policyEnabled(),
  };
}

export function mapCommonMeta(row: Record<string, unknown>) {
  return {
    id: String(row.id ?? ""),
    priority: Number(row.priority ?? 0),
    enabled: Boolean(row.enabled),
    description: (row.description as string | null) ?? null,
    updatedBy: (row.updated_by as string | null) ?? null,
    createdAt: String(row.created_at ?? ""),
    updatedAt: String(row.updated_at ?? ""),
  };
}

export function toCommonRow(entry: {
  id?: string;
  priority: number;
  enabled: boolean;
  description: string | null;
  updatedBy: string | null;
}): Record<string, unknown> {
  return {
    ...(entry.id ? { id: entry.id } : {}),
    priority: entry.priority,
    enabled: entry.enabled,
    description: entry.description,
    updated_by: entry.updatedBy,
  };
}

/** Shared upsert + audit helper for dynamic Control-Plane tables (#1694). */
export async function upsertDynamicRecord<T>(opts: {
  table: string;
  auditEvent: string;
  auditEntry: string;
  auditPayload: unknown;
  actor: string;
  existingId?: string;
  row: Record<string, unknown>;
  buildEntry: () => T;
}): Promise<{ ok: boolean; error?: string; entry?: T }> {
  const health = await getControlPlaneHealth();
  if (!health.ssotAvailable) return { ok: false, error: "SSOT unavailable (fail-closed)" };

  const payload = opts.existingId ? { ...opts.row, id: opts.existingId } : opts.row;
  const ok = await supabaseInsert(opts.table, payload);
  if (!ok) return { ok: false, error: opts.existingId ? "update failed" : "create failed" };

  await recordControlPlaneAudit(opts.auditEvent, opts.actor, {
    entry: opts.auditEntry,
    fingerprint: auditFingerprint(JSON.stringify(opts.auditPayload)),
  });
  return { ok: true, entry: opts.buildEntry() };
}
