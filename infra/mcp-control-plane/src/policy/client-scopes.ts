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

export type { RoleScopesMap } from "./role-scopes-state.js";
export { primeRoleScopes, getPrimedRoleScopes } from "./role-scopes-state.js";
import { getPrimedRoleScopes, type RoleScopesMap } from "./role-scopes-state.js";

export function effectiveClientScopes(
  client: { scopes?: string[]; role: ClientRole },
  roleScopesDb?: RoleScopesMap,
): string[] {
  if (client.scopes && client.scopes.length > 0) return client.scopes;
  const fromDb = (roleScopesDb ?? getPrimedRoleScopes())?.[client.role];
  if (fromDb && fromDb.length > 0) return [...fromDb];
  return defaultClientScopes(client.role);
}
