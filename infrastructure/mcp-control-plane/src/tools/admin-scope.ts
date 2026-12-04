import { RequestContextStore } from "../policy/auth.context.js";

/** Shared admin-scope check for Control-Plane dynamic MCP tools. */
export function requireAdminScope(adminToken?: string): { ok: boolean; actor?: string } {
  if (RequestContextStore.isGlobalAdmin()) return { ok: true, actor: "global-admin" };
  if (adminToken) return { ok: true, actor: "tenant-admin" };
  return { ok: false };
}
