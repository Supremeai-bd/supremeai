import { z } from "zod";
import { RequestContextStore } from "../policy/auth.context.js";
import { verifyTenantAdminToken } from "../tenancy/tenant.registry.js";

export const DYNAMIC_WRITE_COMMON_FIELDS = {
  priority: z.number().int().min(0).max(100000).optional().describe("Override priority (default 100)"),
  enabled: z.boolean().optional().describe("Runtime switch (default true)"),
  description: z.string().max(512).nullish(),
  adminToken: z.string().optional(),
};

export type AdminScopeOptions = {
  /** Tenant whose admin token is verified. Defaults to the live default tenant. */
  tenantId?: string;
  /** Injectable verifier for tests; defaults to the registry's timing-safe check (#698). */
  verify?: (tenantId: string, adminToken: string) => { id: string } | null | undefined;
};

/**
 * Shared admin-scope check for Control-Plane dynamic MCP tools.
 *
 * #2295: mere PRESENCE of an adminToken used to grant `tenant-admin` — any
 * non-empty string passed, so every dynamic-write tool (policy_rule_set,
 * config_registry_set, tool_capabilities_set, …) was open to whoever could
 * name the tool. Now the token must actually verify against the tenant's
 * stored hash (timing-safe compare, #698); the global-admin session/JWT path
 * is unchanged. Fail-closed: a verifier/registry failure never grants access.
 */
export function requireAdminScope(
  adminToken?: string,
  opts: AdminScopeOptions = {},
): { ok: boolean; actor?: string; error?: string } {
  if (RequestContextStore.isGlobalAdmin()) return { ok: true, actor: "global-admin" };
  if (adminToken) {
    const tenantId = opts.tenantId ?? "tenant_default";
    const verify = opts.verify ?? ((t: string, tok: string) => verifyTenantAdminToken(t, tok));
    try {
      if (verify(tenantId, adminToken)) return { ok: true, actor: "tenant-admin" };
    } catch (err) {
      // fail-closed: registry/store trouble never grants access
      console.debug('[admin-scope] token verify threw (stays fail-closed):', err);
    }
    return { ok: false, error: "Forbidden: invalid tenant admin token" };
  }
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
