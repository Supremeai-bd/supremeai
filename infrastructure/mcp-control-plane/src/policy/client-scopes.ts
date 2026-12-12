/**
 * Effective scopes for a registry record (owner directive 2026-12-11: "same
 * client name + role in the database is enough").
 *
 * A row written straight into the DB (`name` + `role` only) carries
 * `scopes: []` — and `[]` is not nullish, so the old `scopes ?? defaults`
 * fallback never fired, and EVERY scoped tool denied as if the role were too
 * low. Rule: explicit non-empty scopes win, otherwise the role's canonical set.
 */
import { defaultClientScopes, type ClientRole } from "./client-registry.js";

export function effectiveClientScopes(client: { scopes?: string[]; role: ClientRole }): string[] {
  return client.scopes && client.scopes.length > 0 ? client.scopes : defaultClientScopes(client.role);
}
