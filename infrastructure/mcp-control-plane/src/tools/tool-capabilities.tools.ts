/**
 * Tool Capabilities Admin Tools — Rule 12 Hard Cut
 *
 * Admin control surface for the `tool_capabilities` SSOT (replaces the 199
 * if/else classifyToolCapability() with a DB-driven registry). Admins can
 * dynamically list / add / remove capability rules — tool exposure is
 * admin-decidable, not hardcoded.
 *
 * Guards: admin-scope, zod validation, audit logging, fail-closed errors.
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  supabaseSelect,
  supabaseInsert,
  supabaseDelete,
  recordControlPlaneAudit,
} from "../dynamic/control-plane-db.js";
import { invalidateCapabilityCache } from "../dynamic/tool-capabilities.js";
import { DYNAMIC_WRITE_COMMON_FIELDS, mcpTextError, requireAdminScope } from "./admin-scope.js";

const TABLE = "tool_capabilities";

export async function registerToolCapabilitiesTools(server: McpServer): Promise<void> {
  // ── tool_capabilities_list ───────────────────────────────────────────────
  server.tool(
    "tool_capabilities_list",
    "List all tool capability rules from the tool_capabilities SSOT (pattern-based, priority-ordered).",
    { adminToken: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const rows = await supabaseSelect<Record<string, unknown>>(TABLE, "*");
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify({ count: rows?.length ?? 0, rules: rows ?? [] }, null, 2),
          },
        ],
      };
    }
  );

  // ── tool_capabilities_set ────────────────────────────────────────────────
  server.tool(
    "tool_capabilities_set",
    "Add or update a tool capability rule (upsert on pattern_type+pattern). Write-through cache invalidate + audit.",
    {
      pattern_type: z.enum(["exact", "prefix"]),
      pattern: z.string().min(1).max(200),
      access: z.enum(["safe", "restricted"]),
      risk_level: z.enum(["R0", "R1", "R2", "R3", "R4", "R5", "R6"]),
      data_class: z.enum(["public", "internal", "secret"]),
      required_scope: z.string().max(128).optional(),
      approval_required: z.boolean().optional(),
      ...DYNAMIC_WRITE_COMMON_FIELDS,
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return mcpTextError("Admin scope required.");
      const row: Record<string, unknown> = {
        pattern_type: args.pattern_type,
        pattern: args.pattern,
        access: args.access,
        risk_level: args.risk_level,
        data_class: args.data_class,
        required_scope: args.required_scope ?? null,
        approval_required: args.approval_required ?? false,
        priority: args.priority ?? 100,
        description: args.description ?? null,
        updated_by: scope.actor ?? null,
        updated_at: new Date().toISOString(),
      };
      const ok = await supabaseInsert(TABLE, row);
      if (!ok) return { isError: true, content: [{ type: "text", text: "Failed: capability rule upsert failed." }] };
      // Invalidate the runtime resolver cache so the change takes effect immediately.
      try { invalidateCapabilityCache(); } catch (err) { console.warn(`[tool-capabilities] cache invalidation failed (best-effort): ${(err as Error)?.message ?? err}`); }
      await recordControlPlaneAudit("tool_capabilities_set", scope.actor ?? "unknown", {
        pattern_type: args.pattern_type,
        pattern: args.pattern,
        access: args.access,
        risk_level: args.risk_level,
      });
      return { content: [{ type: "text", text: JSON.stringify({ ok: true, message: "Capability rule set", row }) }] };
    }
  );

  // ── tool_capabilities_clear ─────────────────────────────────────────────
  server.tool(
    "tool_capabilities_clear",
    "Remove a tool capability rule by (pattern_type, pattern). Reverts to default classification for that tool.",
    {
      pattern_type: z.enum(["exact", "prefix"]),
      pattern: z.string().min(1).max(200),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const filter = `pattern_type=eq.${args.pattern_type}&pattern=eq.${encodeURIComponent(args.pattern)}`;
      const ok = await supabaseDelete(TABLE, filter);
      if (!ok) return { isError: true, content: [{ type: "text", text: "Failed: capability rule delete failed." }] };
      try { invalidateCapabilityCache(); } catch (err) { console.warn(`[tool-capabilities] cache invalidation failed (best-effort): ${(err as Error)?.message ?? err}`); }
      await recordControlPlaneAudit("tool_capabilities_clear", scope.actor ?? "unknown", {
        pattern_type: args.pattern_type,
        pattern: args.pattern,
      });
      return { content: [{ type: "text", text: JSON.stringify({ ok: true, message: "Capability rule cleared" }) }] };
    }
  );
}
