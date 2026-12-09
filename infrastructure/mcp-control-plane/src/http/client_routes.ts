/**
 * External-client registry admin routes (/clients*).
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { ROLE_LADDER } from "../policy/roles.js";
import { recordSlotAudit } from "../policy/slot-audit.js";
import { withTimestamp } from "../lib/timestamps.js";
import { approveClient, changeClientProfile, changeClientProvider, changeClientRole, clientCredentialId, defaultClientScopes, listClients, registerClient, revokeClient, rotateClient } from "../policy/client-registry.js";
import { clientIpFor } from "../policy/auto-register.js";
import { isValidToolProfile } from "../policy/tool-visibility.js";
import { listTenants } from "../tenancy/tenant.registry.js";
import { type RouteContext, readUtf8Body } from "./common.js";

export async function handleClientRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, role, client, tenantId, isGlobalAdmin } = ctx;
  if (url === "/clients" && req.method === "GET") {
    const scope = isGlobalAdmin ? "*" : tenantId;
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ scope, tenants: isGlobalAdmin ? listTenants() : undefined, clients: listClients(scope) })));
    return true;
  }

  if (url === "/clients" && req.method === "POST") {
    readUtf8Body(req, (body) => {
      try {
        const input = JSON.parse(body || "{}");
        if (typeof input.name !== "string" || !input.name.trim()) throw new Error("name is required");
        // Audit fix 2026-12-07: ৪-স্তর ল্যাডার SSOT থেকে — আগে admin/supremeadmin
        // mint-ই করা যেত না (schema ডাকে ৪টা, HTTP দিত ৩টা)।
        if (!(ROLE_LADDER as readonly string[]).includes(input.role)) {
          throw new Error(`role must be one of: ${ROLE_LADDER.join(", ")}`);
        }
        const provider = typeof input.provider === "string" && input.provider.trim() ? input.provider.trim() : "generic";
        const protocol = ["streamable-http", "sse", "stdio", "custom"].includes(input.protocol) ? input.protocol : "streamable-http";
        // Tenant isolation: client токен создаётся в tenant вызывающего.
        const targetTenant = isGlobalAdmin
          ? (typeof input.tenantId === "string" && input.tenantId ? input.tenantId : "tenant_default")
          : tenantId;
        const toolProfile = isValidToolProfile(input.toolProfile) ? input.toolProfile : undefined;
        const result = registerClient(input.name.trim(), input.role, input.scopes ?? defaultClientScopes(input.role), input.expiresAt, provider, protocol, targetTenant, undefined, toolProfile);
        // Audit fix 2026-12-07: "কে কাকে কোন role-এ বানালো" — append-only প্রমাণ।
        recordSlotAudit({
          slotId: result.client.id,
          credentialId: clientCredentialId(result.client.id),
          role: result.client.role,
          operation: "admin",
          tool: "POST /clients",
          outcome: "allowed",
          clientIp: clientIpFor(req),
          tenantId: targetTenant,
        });
        res.writeHead(201, { "Content-Type": "application/json", "Cache-Control": "no-store" });
        res.end(JSON.stringify(withTimestamp({ ...result, tenantId: targetTenant })));
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }

  if (url.startsWith("/clients/") && url.endsWith("/approve") && req.method === "POST") {
    const id = url.slice("/clients/".length, -"/approve".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    const client = approveClient(id, scope);
    res.writeHead(client ? 200 : 409, { "Content-Type": "application/json" });
    res.end(JSON.stringify(withTimestamp(client ?? { error: "Client is not pending or was not found" })));
    return true;
  }

  if (url.startsWith("/clients/") && req.method === "PATCH") {
    const id = url.slice("/clients/".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    readUtf8Body(req, (body) => {
      try {
        const input = JSON.parse(body || "{}");
        let client;
        if (input.role) {
          if (!(ROLE_LADDER as readonly string[]).includes(input.role)) {
            throw new Error(`role must be one of: ${ROLE_LADDER.join(", ")}`);
          }
          client = changeClientRole(id, input.role, scope);
          if (client) {
            recordSlotAudit({
              slotId: id,
              credentialId: clientCredentialId(id),
              role: client.role,
              operation: "admin",
              tool: "PATCH /clients (role)",
              outcome: "allowed",
              clientIp: clientIpFor(req),
              tenantId: isGlobalAdmin ? client.tenantId : tenantId,
            });
          }
        } else if (input.provider) {
          client = changeClientProvider(id, String(input.provider), scope);
        } else if ("toolProfile" in input) {
          // Tool Exposure Policy: set ('chatgpt' | 'readonly') or clear (null).
          if (input.toolProfile !== null && !isValidToolProfile(input.toolProfile)) {
            throw new Error("toolProfile must be 'chatgpt', 'readonly', or null");
          }
          client = changeClientProfile(id, input.toolProfile ?? null, scope);
        } else {
          throw new Error("Provide 'role', 'provider' or 'toolProfile' to update");
        }
        if (!client) throw new Error("Client not found or inactive");
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(withTimestamp(client)));
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }

  if (url.startsWith("/clients/") && req.method === "DELETE") {
    const id = url.slice("/clients/".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    const ok = revokeClient(id, scope);
    res.writeHead(ok ? 200 : 404, { "Content-Type": "application/json" });
    res.end(JSON.stringify(withTimestamp({ revoked: ok, id })));
    return true;
  }

  if (url.startsWith("/clients/") && url.endsWith("/rotate") && req.method === "POST") {
    const id = url.slice("/clients/".length, -"/rotate".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    const result = rotateClient(id, scope);
    res.writeHead(result ? 200 : 404, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp(result ?? { error: "Client not found or inactive" })));
    return true;
  }
  return false;
}
