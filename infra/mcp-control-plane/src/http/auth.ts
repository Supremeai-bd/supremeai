/**
 * বাংলা (#2091): caller-resolution ও auth প্রিমিটিভগুলো এখানে — `http_server.ts`-এ
 * line-budget (শrink-only ratchet) ফুরিয়ে গিয়েছিল, আর এই ব্লকটা সম্পূর্ণ
 * self-contained (শুধু `env` + client-registry + tenant-registry পড়ে)। মূল ফাইল
 * একই নামে re-export করে, তাই call-site বা `RouteContext.resolveRole` বদলায় না।
 */
import { timingSafeEqual } from "node:crypto";
import type { IncomingMessage } from "node:http";
import { env } from "../lib/env.js";
import type { UserRole } from "../policy/auth.context.js";
import { resolveClient, type ExternalClient } from "../policy/client-registry.js";
import { verifyTenantAdminToken } from "../tenancy/tenant.registry.js";

export function safeEqual(left: string, right: string): boolean {
  const a = Buffer.from(left);
  const b = Buffer.from(right);
  return a.length === b.length && timingSafeEqual(a, b);
}
export function resolveRole(req: IncomingMessage): UserRole | null {
  let token = "";
  const authHeader = req.headers.authorization ?? "";
  const prefix = "Bearer ";
  if (authHeader.startsWith(prefix)) {
    token = authHeader.slice(prefix.length);
  }
  // SECURITY: token/key query parameters are no longer accepted. Query strings
  // leak into proxy/CDN logs, browser history and Referer headers. Browser
  // 1-click approval links use per-request expiring HMAC signatures instead —
  // see policy/approvals/signing.ts and the /approve route below.

  if (!token) return null;

  if (env.mcpAdminKey && safeEqual(token, env.mcpAdminKey)) return "admin";
  // ROOT-CAUSE FIX (#2720): MCP_API_KEY is the AGENT key, not an admin key.
  // Previously this line returned "admin" for any mcpApiKey holder, combined
  // with env.ts falling back mcpAdminKey → mcpApiKey, this meant the agent key
  // was effectively an admin key. Now: mcpApiKey grants "agent" role only.
  // Privileged operations (action_*, tenant_*, autonomy_kill_switch, approvals)
  // require the separate MCP_ADMIN_KEY.
  if (env.mcpApiKey && safeEqual(token, env.mcpApiKey)) return "agent";
  if (env.mcpAgentKey && safeEqual(token, env.mcpAgentKey)) return "agent";
  if (env.mcpViewerKey && safeEqual(token, env.mcpViewerKey)) return "viewer";
  const client = resolveClient(token);
  return client?.role ?? null;
}

/**
 * Tenant-aware caller context.
 * global admin (env keys) → isGlobalAdmin, tenant scope "*".
 * registered client   → tenantId клиента (tenant isolation).
 * tenant admin token  → управляет своим tenant через заголовок x-tenant-id.
 */
export interface CallerContext {
  role: UserRole | null;
  client?: ExternalClient;
  tenantId: string;
  isGlobalAdmin: boolean;
}
export function resolveCaller(req: IncomingMessage): CallerContext {
  const role = resolveRole(req);
  const bearer = (req.headers.authorization ?? "").replace(/^Bearer\s+/i, "");
  const client = bearer ? resolveClient(bearer) : undefined;

  // ROOT-CAUSE FIX (#2720): isEnvAdmin must ONLY match MCP_ADMIN_KEY, not
  // MCP_API_KEY. The old `|| (env.mcpApiKey && safeEqual(bearer, env.mcpApiKey))`
  // branch granted global admin to any agent-key holder.
  const isEnvAdmin =
    Boolean(env.mcpAdminKey) && safeEqual(bearer, env.mcpAdminKey);

  // Tenant admin: отдельный заголовок x-tenant-id + x-tenant-admin-token
  const headerTenantId = String(req.headers["x-tenant-id"] ?? "");
  const headerAdminToken = String(req.headers["x-tenant-admin-token"] ?? "");
  let tenantId = "tenant_default";
  let isGlobalAdmin = false;

  if (isEnvAdmin || role === "admin") {
    if (isEnvAdmin) {
      isGlobalAdmin = true;
      tenantId = "*";
    } else {
      tenantId = client?.tenantId ?? "tenant_default";
    }
  } else if (client?.tenantId) {
    tenantId = client.tenantId;
  }

  // Tenant admin token override (only if not global admin already)
  if (!isGlobalAdmin && headerTenantId && headerAdminToken && verifyTenantAdminToken(headerTenantId, headerAdminToken)) {
    isGlobalAdmin = false; // tenant admin — НЕ global admin
    tenantId = headerTenantId;
  }

  return { role, client, tenantId, isGlobalAdmin };
}
