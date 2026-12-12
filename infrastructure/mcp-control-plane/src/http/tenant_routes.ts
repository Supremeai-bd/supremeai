/**
 * Tenant registry admin routes (/tenants*).
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { withTimestamp } from "../lib/timestamps.js";
import { countClientsByTenant, listClients } from "../policy/client-registry.js";
import { activateTenant, createTenant, getTenant, listTenants, rotateTenantAdminToken, suspendTenant, updateTenant } from "../tenancy/tenant.registry.js";
import { type RouteContext, readUtf8Body, readJsonObjectBody, requireTrimmedName } from "./common.js";

export async function handleTenantRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, tenantId, isGlobalAdmin } = ctx;
  const TENANT_BAD_REQUEST = 400;

  if (url === "/tenants" && req.method === "GET") {
    const tenants = listTenants();
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ tenants, scope: tenantId })));
    return true;
  }

  if (url === "/tenants" && req.method === "POST") {
    readUtf8Body(req, (body) => {
      try {
        const input = readJsonObjectBody(body);
        const name = requireTrimmedName(input);
        const ownerEmail = typeof input.ownerEmail === "string" && input.ownerEmail.trim()
          ? input.ownerEmail.trim()
          : `${name.toLowerCase().replace(/[^a-z0-9]/g, "")}@tenant.supremeai.local`;
        const limits = {
          ...(typeof input.maxClients === "number" && input.maxClients > 0 ? { maxClients: input.maxClients } : {}),
          ...(typeof input.maxToolsPerMinute === "number" && input.maxToolsPerMinute > 0 ? { maxToolsPerMinute: input.maxToolsPerMinute } : {}),
        };
        const result = createTenant({
          name,
          ownerEmail,
          type: input.type === "admin" ? "admin" : "customer",
          description: input.description as string | undefined,
          limits,
          plan: input.plan as "enterprise" | "pro" | undefined,
        });
        res.writeHead(201, { "Content-Type": "application/json", "Cache-Control": "no-store" });
        res.end(JSON.stringify(withTimestamp(result)));
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }

  if (url === "/tenants" && req.method === "PATCH") {
    readUtf8Body(req, (body) => {
      try {
        const input = JSON.parse(body || "{}");
        const targetId = String(input.id ?? tenantId);
        if (!isGlobalAdmin && targetId !== tenantId) throw new Error("Forbidden: can only modify own tenant");
        if (input.activate !== undefined || input.suspend !== undefined || input.status !== undefined) {
          if (input.activate) { activateTenant(targetId); }
          else if (input.suspend || input.status === "suspended") { suspendTenant(targetId); }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify(withTimestamp({ id: targetId, status: getTenant(targetId)?.status ?? "unknown" })));
          return;
        }
        if (input.rotate !== undefined) {
          const result = rotateTenantAdminToken(targetId);
          res.writeHead(201, { "Content-Type": "application/json", "Cache-Control": "no-store" });
          res.end(JSON.stringify(withTimestamp(result)));
          return;
        }
        if (input.name !== undefined || input.description !== undefined || input.status !== undefined || input.plan !== undefined || input.limits !== undefined) {
          const existing = getTenant(targetId);
          if (!existing) throw new Error("Tenant not found");
          const updated = updateTenant(targetId, {
            name: input.name !== undefined ? String(input.name) : existing.name,
            description: input.description !== undefined ? String(input.description) : existing.description,
            status: input.status !== undefined ? input.status : existing.status,
            plan: input.plan !== undefined ? input.plan : existing.plan,
            limits: input.limits ? {
              ...existing.limits,
              ...(typeof input.limits.maxClients === "number" ? { maxClients: input.limits.maxClients } : {}),
              ...(typeof input.limits.maxToolsPerMinute === "number" ? { maxToolsPerMinute: input.limits.maxToolsPerMinute } : {}),
            } : existing.limits,
          });
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify(withTimestamp(updated)));
          return;
        }
        throw new Error("PATCH body must include activate, suspend, name/description/status/plan/limits, or rotate");
      } catch (error: any) { res.writeHead(400, { "Content-Type": "application/json" }); res.end(JSON.stringify({ error: error.message })); }
    });
    return true;
  }


  if (url.startsWith("/tenants/") && url.endsWith("/clients") && req.method === "GET") {
    const tid = url.slice("/tenants/".length, -"/clients".length);
    const scope = isGlobalAdmin ? "*" : tenantId;
    if (!isGlobalAdmin && tid !== tenantId) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Forbidden: can only view own tenant clients" }));
      return true;
    }
    const clients = listClients(scope === "*" ? "*" : scope);
    const count = countClientsByTenant(tid);
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp({ tenantId: tid, clientCount: count, clients })));
    return true;
  }
  return false;
}
