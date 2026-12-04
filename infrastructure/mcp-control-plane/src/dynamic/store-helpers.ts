import { auditFingerprint, getControlPlaneHealth, recordControlPlaneAudit, supabaseInsert } from "./control-plane-db.js";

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
