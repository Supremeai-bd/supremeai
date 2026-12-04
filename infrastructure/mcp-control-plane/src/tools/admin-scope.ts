import { RequestContextStore } from "../policy/auth.context.js";

/** Shared admin-scope check for Control-Plane dynamic MCP tools. */
export function requireAdminScope(adminToken?: string): { ok: boolean; actor?: string } {
  if (RequestContextStore.isGlobalAdmin()) return { ok: true, actor: "global-admin" };
  if (adminToken) return { ok: true, actor: "tenant-admin" };
  return { ok: false };
}

export const mcpTextError = (text: string) => ({
  isError: true as const,
  content: [{ type: "text" as const, text }],
});

export const mcpJsonOk = (data: unknown) => ({
  content: [{ type: "text" as const, text: JSON.stringify(data, null, 2) }],
});
