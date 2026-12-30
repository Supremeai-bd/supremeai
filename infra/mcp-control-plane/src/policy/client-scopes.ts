/**
 * Effective scopes for a registry record (owner directive 2026-12-11: "same
 * client name + role in the database is enough").
 *
 * বাংলা (single-rule consolidation 2026-12-30): DB `role_scopes` prime layer
 * সম্পূর্ণ মুছে দেওয়া হলো — scopes আর কোনো tool gate করে না। এখানে শুধু
 * session তথ্যের জন্য canonical role set ফেরত আসে: client row-তে explicit
 * scopes থাকলে সেগুলো, নাহলে role-এর default set।
 */
import { defaultClientScopes, type ClientRole } from "./client-registry.js";

export function effectiveClientScopes(
  client: { scopes?: string[]; role: ClientRole },
): string[] {
  if (client.scopes && client.scopes.length > 0) return client.scopes;
  return defaultClientScopes(client.role);
}
