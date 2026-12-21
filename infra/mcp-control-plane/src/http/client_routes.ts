/**
 * External-client registry admin routes (/clients*).
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { isLadderRole, ROLE_LADDER, type LadderRole } from "../policy/roles.js";
import { recordSlotAudit } from "../policy/slot-audit.js";
import { withTimestamp } from "../lib/timestamps.js";
import { approveClient, reinstateClient, changeClientName, changeClientProfile, changeClientProvider, changeClientRole, clientCredentialId, defaultClientScopes, getClient, listClients, registerClient, revokeClient, rotateClient, SLOT_ID_PREFIX } from "../policy/client-registry.js";
import { provisionSlot } from "../policy/slot-verification.js";
import { clientIpFor } from "../policy/auto-register.js";
import { isValidToolProfile } from "../policy/tool-visibility.js";
import { listTenants } from "../tenancy/tenant.registry.js";
import { type RouteContext, readUtf8Body, readJsonObjectBody, requireTrimmedName } from "./common.js";

/** বাংলা: `/clients` ও `/agent-identities` — দুটো POST-ই একই body-আকার নেয়।
 *  এই ভ্যালিডেশন একবারই লেখা থাকে যাতে দুটো route আলাদা করে drift না করে
 *  (jscpd exact-clone guard ঠিক এই ডুপ্লিকেশনটাই ধরেছিল)। */
function parseAgentIdentityInput(body: string): { input: Record<string, unknown>; name: string; role: LadderRole } {
  const input = readJsonObjectBody(body);
  const name = requireTrimmedName(input);
  if (!isLadderRole(input.role)) {
    throw new Error(`role must be one of: ${ROLE_LADDER.join(", ")}`);
  }
  return { input, name, role: input.role };
}

/** বাংলা: টেন্যান্ট-স্কোপ — গ্লোবাল অ্যাডমিন ছাড়া কেউ অন্যের টেন্যান্টে তৈরি করতে পারে না। */
function scopedTargetTenant(input: Record<string, unknown>, isGlobalAdmin: boolean, tenantId: string): string {
  return isGlobalAdmin
    ? (typeof input.tenantId === "string" && input.tenantId ? input.tenantId : "tenant_default")
    : tenantId;
}

export async function handleClientRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, pathname, role, client, tenantId, isGlobalAdmin } = ctx;
  if (pathname === "/agent-identities" && req.method === "GET") {
    const scope = isGlobalAdmin ? "*" : tenantId;
    const identities = listClients(scope).filter((entry) => entry.id.startsWith(SLOT_ID_PREFIX) && entry.provider === "slot");
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ identities })));
    return true;
  }

  if (pathname === "/agent-identities" && req.method === "POST") {
    readUtf8Body(req, (body) => {
      try {
        const { input, name, role } = parseAgentIdentityInput(body);
        const targetTenant = scopedTargetTenant(input, isGlobalAdmin, tenantId);
        const created = provisionSlot({
          name,
          role,
          tenantId: targetTenant,
          provider: "slot",
          protocol: "streamable-http",
        });
        recordSlotAudit({ slotId: created.slot.id, credentialId: clientCredentialId(created.slot.id), role: created.slot.role,
          operation: "admin", tool: "POST /agent-identities", outcome: "allowed", clientIp: clientIpFor(req), tenantId: targetTenant });
        res.writeHead(201, { "Content-Type": "application/json", "Cache-Control": "no-store" });
        res.end(JSON.stringify(withTimestamp({ identity: created.slot, credential: created.credential, approvalRequired: true })));
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }

  if (pathname.startsWith("/agent-identities/") && req.method === "PATCH") {
    const id = pathname.slice("/agent-identities/".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    readUtf8Body(req, (body) => {
      try {
        const input = JSON.parse(body || "{}");
        const existing = getClient(id);
        if (!id.startsWith(SLOT_ID_PREFIX) || !existing || existing.provider !== "slot" || (scope !== "*" && existing.tenantId !== scope)) {
          throw new Error("Registered agent identity not found");
        }
        const hasRole = typeof input.role === "string";
        const hasName = typeof input.name === "string";
        if (hasRole === hasName) throw new Error("Provide exactly one of 'role' or 'name'");
        let updated;
        if (hasRole) {
          if (!(ROLE_LADDER as readonly string[]).includes(input.role)) throw new Error(`role must be one of: ${ROLE_LADDER.join(", ")}`);
          updated = changeClientRole(id, input.role, scope);
        } else if (hasName) {
          updated = changeClientName(id, input.name, scope);
        }
        if (!updated) throw new Error("Registered agent identity not found or inactive");
        recordSlotAudit({ slotId: id, credentialId: clientCredentialId(id), role: updated.role, operation: "admin",
          tool: hasRole ? "PATCH /agent-identities (role)" : "PATCH /agent-identities (name)", outcome: "allowed",
          clientIp: clientIpFor(req), tenantId: updated.tenantId });
        res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
        res.end(JSON.stringify(withTimestamp(updated)));
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }

  if (pathname.startsWith("/agent-identities/") && req.method === "DELETE") {
    const id = pathname.slice("/agent-identities/".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    const existing = listClients(scope).find((entry) => entry.id === id && entry.provider === "slot");
    const revoked = Boolean(existing && id.startsWith(SLOT_ID_PREFIX) && revokeClient(id, scope));
    recordSlotAudit({ slotId: id, credentialId: clientCredentialId(id), role: existing?.role, operation: "admin",
      tool: "DELETE /agent-identities", outcome: revoked ? "allowed" : "denied",
      reason: revoked ? undefined : "identity-not-found", clientIp: clientIpFor(req), tenantId: existing?.tenantId ?? tenantId });
    res.writeHead(revoked ? 200 : 404, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ id, revoked })));
    return true;
  }

  if (url === "/clients" && req.method === "GET") {
    const scope = isGlobalAdmin ? "*" : tenantId;
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ scope, tenants: isGlobalAdmin ? listTenants() : undefined, clients: listClients(scope) })));
    return true;
  }

  if (url === "/clients" && req.method === "POST") {
    readUtf8Body(req, (body) => {
      try {
        // Audit fix 2026-12-07: ৪-স্তর ল্যাডার SSOT থেকে — আগে admin/supremeadmin
        // mint-ই করা যেত না (schema ডাকে ৪টা, HTTP দিত ৩টা)। ভ্যালিডেশন এখন
        // `parseAgentIdentityInput`-এ এক জায়গায় (duplicate-clone guard #2086)।
        const { input, name, role } = parseAgentIdentityInput(body);
        const provider = typeof input.provider === "string" && input.provider.trim() ? input.provider.trim() : "generic";
        const protocols = ["streamable-http", "sse", "stdio", "custom"] as const;
        const protocol = protocols.find((value) => value === input.protocol) ?? "streamable-http";
        // Tenant isolation: client токен создаётся в tenant вызывающего.
        const targetTenant = scopedTargetTenant(input, isGlobalAdmin, tenantId);
        const toolProfile = isValidToolProfile(input.toolProfile) ? input.toolProfile : undefined;
        const result = registerClient(name, role, (input.scopes as string[] | undefined) ?? defaultClientScopes(role), input.expiresAt as string | undefined, provider, protocol, targetTenant, undefined, toolProfile);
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
        } else if (input.status) {
          // Owner directive 2026-12-11: rows that pre-date simple name-only auth
          // sit in `pending` and would 401 as `simple_auth_inactive_name`. Allow
          // an explicit activate/reactivate so the owner can fix them in place
          // (revocation stays terminal — revoke is its own DELETE lane).
          if (input.status !== "active") throw new Error("status can only be set to 'active' here (use DELETE to revoke)");
          const alreadyActive = listClients(scope).find((entry) => entry.id === id && entry.status === "active");
          client = reinstateClient(id, scope) ?? approveClient(id, scope) ?? alreadyActive;
          if (client) {
            recordSlotAudit({ slotId: id, credentialId: clientCredentialId(id), role: client.role, operation: "admin",
              tool: "PATCH /clients (status)", outcome: "allowed", clientIp: clientIpFor(req), tenantId: isGlobalAdmin ? client.tenantId : tenantId });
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
          throw new Error("Provide 'role', 'status', 'provider' or 'toolProfile' to update");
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
