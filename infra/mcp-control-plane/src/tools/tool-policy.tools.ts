/**
 * Tool Policy Admin Tools — Phase 1 (Dynamic Tool Access System)
 *
 * Admin Dashboard থেকে dynamic tool-access grant আর system_config management-এর API স্থান।
 * Guards: admin-scope অনুযায়ী, zod validation, audit log, fail-closed errors।
 *
 * বাংলা মন্তব্য: এই টুলস শুধু metadata/grant স্পন্দন করে — কোনো sensitive value ফেরত দেয় না।
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  listToolAccessGrants,
  setToolAccessGrant,
  clearToolAccessGrant,
  listSystemConfigs,
  getSystemConfig,
  setSystemConfig,
  getControlPlaneHealth,
  recordControlPlaneAudit,
  type ControlPlaneScopeType,
  type PolicyEffect,
} from "../dynamic/control-plane-db.js";
import { requireAdminScope } from "./admin-scope.js";
import { laneMappingHealth } from "../policy/capability-lanes.js";

export async function registerToolPolicyTools(server: McpServer): Promise<void> {
  // ── tool_policy_list ─────────────────────────────────────────────────────
  server.tool(
    "tool_policy_list",
    "List dynamic tool-access grants from the Control-Plane policy store (SSOT). Filter by scope_type/scope_value.",
    {
      scope_type: z.enum(["role", "client", "profile"]).optional().describe("Filter by scope type"),
      scope_value: z.string().min(1).max(128).optional().describe("Filter by scope value"),
      adminToken: z.string().optional().describe("Tenant admin token (global admin omits)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const grants = await listToolAccessGrants(args.scope_type, args.scope_value);
      return {
        content: [{ type: "text", text: JSON.stringify({ count: grants.length, grants }, null, 2) }],
      };
    }
  );

  // ── tool_policy_set ──────────────────────────────────────────────────────
  server.tool(
    "tool_policy_set",
    "Set a dynamic tool-access grant: (scope_type, scope_value) → tool_name allow/deny. Write-through cache invalidate + audit.",
    {
      scope_type: z.enum(["role", "client", "profile"]),
      scope_value: z.string().min(1).max(128),
      tool_name: z.string().min(1).max(128).regex(/^[a-z0-9_.-]+$/i, "tool_name must be alphanumeric/dot/dash"),
      effect: z.enum(["allow", "deny"]),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await setToolAccessGrant(
        args.scope_type as ControlPlaneScopeType,
        args.scope_value,
        args.tool_name,
        args.effect as PolicyEffect,
        scope.actor ?? null
      );
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      await recordControlPlaneAudit("tool_policy_set", scope.actor ?? "unknown", {
        scope_type: args.scope_type,
        scope_value: args.scope_value,
        tool_name: args.tool_name,
        effect: args.effect,
      });
      return { content: [{ type: "text", text: JSON.stringify({ ok: true, message: "Grant set" }) }] };
    }
  );

  // ── tool_policy_clear ────────────────────────────────────────────────────
  server.tool(
    "tool_policy_clear",
    "Remove a dynamic tool-access grant (reverts to static classification for that scope/tool).",
    {
      scope_type: z.enum(["role", "client", "profile"]),
      scope_value: z.string().min(1).max(128),
      tool_name: z.string().min(1).max(128),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await clearToolAccessGrant(
        args.scope_type as ControlPlaneScopeType,
        args.scope_value,
        args.tool_name
      );
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      await recordControlPlaneAudit("tool_policy_clear", scope.actor ?? "unknown", {
        scope_type: args.scope_type,
        scope_value: args.scope_value,
        tool_name: args.tool_name,
      });
      return { content: [{ type: "text", text: JSON.stringify({ ok: true, message: "Grant cleared" }) }] };
    }
  );

  // ── system_config_list ───────────────────────────────────────────────────
  server.tool(
    "system_config_list",
    "List system_configs (key-value SSOT) from the Control-Plane store.",
    { adminToken: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const configs = await listSystemConfigs();
      return { content: [{ type: "text", text: JSON.stringify({ count: configs.length, configs }, null, 2) }] };
    }
  );

  // ── system_config_get ────────────────────────────────────────────────────
  server.tool(
    "system_config_get",
    "Get one system_config by key.",
    {
      key: z.string().min(1).max(128).regex(/^[a-z0-9_.-]+$/i),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const config = await getSystemConfig(args.key);
      if (!config) return { content: [{ type: "text", text: JSON.stringify({ key: args.key, found: false }) }] };
      return { content: [{ type: "text", text: JSON.stringify(config, null, 2) }] };
    }
  );

  // ── system_config_set ────────────────────────────────────────────────────
  server.tool(
    "system_config_set",
    "Set a system_config (key-value SSOT). Write-through cache invalidate + audit.",
    {
      key: z.string().min(1).max(128).regex(/^[a-z0-9_.-]+$/i),
      value: z.string().min(1).max(4096),
      description: z.string().max(512).optional(),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await setSystemConfig(args.key, args.value, args.description ?? null, scope.actor ?? null);
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      await recordControlPlaneAudit("system_config_set", scope.actor ?? "unknown", { key: args.key });
      return { content: [{ type: "text", text: JSON.stringify({ ok: true, message: "Config set" }) }] };
    }
  );

  // ── control_plane_health ─────────────────────────────────────────────────
  server.tool(
    "control_plane_health",
    "Health of the Control-Plane DB (SSOT) + Redis cache + fail-closed deny mode.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      const health = await getControlPlaneHealth();
      return { content: [{ type: "text", text: JSON.stringify(health, null, 2) }] };
    }
  );

  // ── capability_lanes_list ────────────────────────────────────────────────
  // Rule 12 / Step 1 SSOT: RBAC role → allowed capability lanes mapping.
  // Preserves the 5 capability roles under the 4-tier RBAC ladder with
  // separation-of-duties (agent remediates, admin+ verifies).
  server.tool(
    "capability_lanes_list",
    "List the RBAC role → capability-lanes SSOT mapping (diagnostician/planner/learner/remediator/verifier) with separation-of-duties status.",
    { adminToken: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const mapping = laneMappingHealth();
      return { content: [{ type: "text", text: JSON.stringify({ mapping }, null, 2) }] };
    }
  );
}
