import { z } from "zod";
import { RequestContextStore } from "../policy/auth.context.js";

export const DYNAMIC_WRITE_COMMON_FIELDS = {
  priority: z.number().int().min(0).max(100000).optional().describe("Override priority (default 100)"),
  enabled: z.boolean().optional().describe("Runtime switch (default true)"),
  description: z.string().max(512).nullish(),
  adminToken: z.string().optional(),
};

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

export const commonWriteOpts = (args: {
  priority?: number;
  enabled?: boolean;
  description?: string | null;
}) => ({
  priority: args.priority ?? 100,
  enabled: args.enabled ?? true,
  description: args.description ?? null,
});
