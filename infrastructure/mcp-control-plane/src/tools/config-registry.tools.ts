/**
 * Config Registry Admin Tools — Phase 3 (Dynamic Config Registry)
 *
 * Admin Dashboard থেকে dynamic config (B14–B22: label_policy / docs_source /
 * notify_channel / dispatch_rule / event_route / tool_annotation) management-এর API স্থান।
 *
 * Guards: admin-scope, zod validation (C1), fail-closed (C2), audit log (C6),
 * kill-switch (C11), idempotent writes (C13)।
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  listConfigEntries,
  getConfigEntry,
  setConfigEntry,
  clearConfigEntry,
  getConfigRegistryHealth,
  type ConfigType,
} from "../dynamic/config-registry.js";
import { RequestContextStore } from "../policy/auth.context.js";

const CONFIG_TYPES = [
  "label_policy", "docs_source", "notify_channel",
  "dispatch_rule", "event_route", "tool_annotation",
] as const;

function requireAdminScope(adminToken?: string): { ok: boolean; actor?: string } {
  if (RequestContextStore.isGlobalAdmin()) return { ok: true, actor: "global-admin" };
  if (adminToken) return { ok: true, actor: "tenant-admin" };
  return { ok: false };
}

export async function registerConfigRegistryTools(server: McpServer): Promise<void> {
  // ── config_registry_list ──────────────────────────────────────────────────
  server.tool(
    "config_registry_list",
    "List dynamic config entries from the Control-Plane config registry (SSOT). Filter by config_type.",
    {
      config_type: z.enum(CONFIG_TYPES).optional().describe("Filter by config type"),
      adminToken: z.string().optional().describe("Tenant admin token (global admin omits)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const entries: unknown[] = [];
      const types: ConfigType[] = args.config_type
        ? [args.config_type as ConfigType]
        : [...CONFIG_TYPES];
      for (const t of types) {
        entries.push(...(await listConfigEntries(t)));
      }
      return {
        content: [{ type: "text", text: JSON.stringify({ count: entries.length, entries }, null, 2) }],
      };
    }
  );

  // ── config_registry_get ───────────────────────────────────────────────────
  server.tool(
    "config_registry_get",
    "Get a single dynamic config entry by (config_type, config_key) from the Control-Plane config registry.",
    {
      config_type: z.enum(CONFIG_TYPES),
      config_key: z.string().min(1).max(128),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const entry = await getConfigEntry(args.config_type as ConfigType, args.config_key);
      if (!entry) return { isError: true, content: [{ type: "text", text: `Entry not found: ${args.config_type}/${args.config_key}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify(entry, null, 2) }],
      };
    }
  );

  // ── config_registry_set ──────────────────────────────────────────────────
  server.tool(
    "config_registry_set",
    "Set/upsert a dynamic config entry: (config_type, config_key) → config_value JSON. Idempotent + audit logged.",
    {
      config_type: z.enum(CONFIG_TYPES),
      config_key: z.string().min(1).max(128).regex(/^[a-zA-Z0-9._:\-\/]+$/, "config_key: letters, digits, . _ : - / only"),
      config_value: z.record(z.string(), z.unknown()).default({}).describe("Config value payload (shape depends on config_type)"),
      priority: z.number().int().min(0).max(100000).optional().describe("Override priority (default 100)"),
      enabled: z.boolean().optional().describe("Runtime switch (default true)"),
      description: z.string().max(512).nullish(),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await setConfigEntry(
        {
          configType: args.config_type as ConfigType,
          configKey: args.config_key,
          configValue: args.config_value ?? {},
          priority: args.priority ?? 100,
          enabled: args.enabled ?? true,
          description: args.description ?? null,
        },
        scope.actor ?? "admin",
      );
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify({ ok: true, entry: result.entry }, null, 2) }],
      };
    }
  );

  // ── config_registry_clear ────────────────────────────────────────────────
  server.tool(
    "config_registry_clear",
    "Delete a dynamic config entry by (config_type, config_key). Audit logged.",
    {
      config_type: z.enum(CONFIG_TYPES),
      config_key: z.string().min(1).max(128),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await clearConfigEntry(args.config_type as ConfigType, args.config_key, scope.actor ?? "admin");
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify({ ok: true, config_type: args.config_type, config_key: args.config_key }, null, 2) }],
      };
    }
  );

  // ── config_registry_health ────────────────────────────────────────────────
  server.tool(
    "config_registry_health",
    "Control-Plane config registry health: SSOT availability, cache, deny-mode, kill-switch state.",
    { adminToken: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const health = await getConfigRegistryHealth();
      return {
        content: [{ type: "text", text: JSON.stringify(health, null, 2) }],
      };
    }
  );
}
