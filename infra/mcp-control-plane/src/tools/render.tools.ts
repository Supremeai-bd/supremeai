import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  listServices,
  getServiceHealth,
  getDeployLogs,
  getServiceEnvVars,
  getEnvVarKeys,
  listLogs,
  listServiceDeploys,
  rollbackServiceDeploy,
  RenderLogFilters,
} from "../adapters/render/index.js";
import {
  approvalTarget,
  gateTargetedWrite,
  hitlPendingPayload,
} from "./integrations.tools.js";
import { RequestContextStore, roleRank, type UserRole } from "../policy/auth.context.js";

export function assertRenderAccess(toolName: string, minRole: UserRole): string | null {
  // বাংলা মন্তব্য (#1067): রিকোয়েস্ট কন্টেক্সট অনুপস্থিত বা আনঅথেন্টিকেটেড হলে fail-open নয় — কঠোরভাবে fail-closed ব্লক।
  const store = RequestContextStore.get();
  if (!store || !store.authenticated) {
    return `Forbidden: tool '${toolName}' requires an authenticated '${minRole}' request context.`;
  }
  if (roleRank(store.role) < roleRank(minRole)) {
    return `Forbidden: tool '${toolName}' requires ${minRole} role or higher (current role: '${store.role}').`;
  }
  return null;
}

/** Shared shape for the render.get_logs optional filter block. */
const renderLogFiltersSchema = {
  startTime: z
    .string()
    .optional()
    .describe("ISO 8601 window start (default: 15 minutes ago)"),
  endTime: z.string().optional().describe("ISO 8601 window end (default: now)"),
  level: z
    .enum(["debug", "info", "warning", "error"])
    .optional()
    .describe("Severity filter (default: all levels)"),
  type: z
    .enum(["app", "build"])
    .optional()
    .describe("app = runtime logs, build = deploy/build logs (default: both). Public HTTP request logs need a Render Pro workspace and are intentionally not exposed."),
  text: z.string().optional().describe("Substring search inside log messages"),
  limit: z
    .number()
    .int()
    .min(1)
    .max(100)
    .optional()
    .describe("Max entries per page (default 50, API cap 100)"),
  cursor: z.string().optional().describe("Pagination cursor returned by a previous call"),
};

// বাংলা মন্তব্য (#tower-account-hint): agent-রা raw owner id (tea-…) বা ভুল alias দিলে আগে
// অস্পষ্ট "account not found" / ভুল account-এর misleading "service not found" আসত।
const RENDER_ACCOUNT_HINT = "Configured Render account alias (render-primary, render-worker, render-scraper, render-mcp, render-api, render-brain, render-mcp-green, render-browser). Optional when serviceId is given: the account owning that service is used automatically.";
const RENDER_ACCOUNT_REQUIRED = "Configured Render account alias (render-primary, render-worker, render-scraper, render-mcp, render-api, render-brain, render-mcp-green, render-browser). Required.";

export async function registerRenderTools(server: McpServer): Promise<void> {
  // ── Unified Consolidated Render Tool ──
  server.tool(
    "render.manage",
    "Unified Render diagnostic and management operations (list_services, service_health, get_logs).",
    {
      action: z.enum(["list_services", "service_health", "get_logs"]).describe("Render operation to perform"),
      accountId: z.string().optional().describe(RENDER_ACCOUNT_HINT),
      serviceId: z.string().optional().describe("Render service ID (required for service_health and get_logs)"),
      ...renderLogFiltersSchema,
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, serviceId, action, startTime, endTime, level, type, text, limit, cursor }) => {
      const denial = assertRenderAccess("render.manage", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      const account = (accountId || "").trim();

      try {
        if (action === "list_services") {
          if (!account) {
            return { isError: true, content: [{ type: "text", text: "Error: 'accountId' is required for list_services" }] };
          }
          const services = await listServices(account);
          return { content: [{ type: "text", text: JSON.stringify(services, null, 2) }] };
        }
        if (action === "service_health") {
          if (!serviceId) {
            return { isError: true, content: [{ type: "text", text: "Error: 'serviceId' is required for service_health" }] };
          }
          const health = await getServiceHealth(account, serviceId);
          return { content: [{ type: "text", text: JSON.stringify(health, null, 2) }] };
        }
        if (action === "get_logs") {
          if (!serviceId) {
            return { isError: true, content: [{ type: "text", text: "Error: 'serviceId' is required for get_logs" }] };
          }
          const filters: RenderLogFilters = { startTime, endTime, level, type, text, limit, cursor };
          const result = await listLogs(account, serviceId, filters);
          return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
        }
        return { isError: true, content: [{ type: "text", text: `Unknown action: ${action}` }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "render.list_services",
    "List all services in a specific Render account.",
    {
      accountId: z.string().describe(RENDER_ACCOUNT_REQUIRED),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId }) => {
      const denial = assertRenderAccess("render.list_services", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      try {
        const services = await listServices(accountId);
        return {
          content: [{ type: "text", text: JSON.stringify(services, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "render.service_health",
    "Get detailed health and deploy status for a specific Render service.",
    {
      accountId: z.string().optional().describe(RENDER_ACCOUNT_HINT),
      serviceId: z.string().describe("The Render service ID (e.g. srv-abc12345)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, serviceId }) => {
      const denial = assertRenderAccess("render.service_health", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      try {
        const health = await getServiceHealth((accountId || "").trim(), serviceId);
        return {
          content: [{ type: "text", text: JSON.stringify(health, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "render.get_logs",
    "Query REAL Render application/build logs for a service (GET /v1/logs — not deploy metadata). Supports time window, severity, log type and text search; output is secret-sanitized and read-only.",
    {
      accountId: z.string().optional().describe(RENDER_ACCOUNT_HINT),
      account_id: z.string().optional().describe("Snake_case alias for accountId"),
      serviceId: z.string().optional().describe("The Render service ID (e.g. srv-abc12345; or pass service_id)"),
      service_id: z.string().optional().describe("Snake_case alias for serviceId"),
      ...renderLogFiltersSchema,
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, account_id, serviceId, service_id, startTime, endTime, level, type, text, limit, cursor }) => {
      const denial = assertRenderAccess("render.get_logs", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      const resolvedAccount = (accountId || account_id || "").trim();
      const resolvedService = (serviceId || service_id || "").trim();
      if (!resolvedService) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'serviceId' (or 'service_id') is required for render.get_logs" }],
        };
      }
      try {
        const filters: RenderLogFilters = { startTime, endTime, level, type, text, limit, cursor };
        const result = await listLogs(resolvedAccount, resolvedService, filters);
        return {
          content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "render.get_env_vars",
    "List environment variable NAMES for a Render service, each with `hasValue` (Read-Only). Values are NEVER returned (owner policy: Tower does not expose env/vault values).",
    {
      accountId: z.string().describe(RENDER_ACCOUNT_REQUIRED),
      serviceId: z.string().describe("The Render service ID (e.g. srv-abc12345)"),
      keysOnly: z.boolean().optional().describe("When true, return a plain list of KEY names instead of {key, hasValue} objects"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, serviceId, keysOnly }) => {
      // বাংলা (২০২৬-১২-৩০): নাম/উপস্থিতি-মাত্র (মান কখনো নয়) — agent role-এও খোলা;
      // মান দেখার পথ Tower-এ ইচ্ছাকৃতভাবে নেই।
      const denial = assertRenderAccess("render.get_env_vars", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      try {
        const envVars = await getServiceEnvVars(accountId, serviceId, keysOnly ?? false);
        return {
          content: [{ type: "text", text: JSON.stringify(envVars, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "render.get_env_var_keys",
    "List only the environment variable KEY names set on a Render service (values hidden) — Read-Only.",
    {
      accountId: z.string().describe(RENDER_ACCOUNT_REQUIRED),
      serviceId: z.string().describe("The Render service ID (e.g. srv-abc12345)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, serviceId }) => {
      const denial = assertRenderAccess("render.get_env_var_keys", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      try {
        const keys = await getEnvVarKeys(accountId, serviceId);
        return {
          content: [{ type: "text", text: JSON.stringify(keys, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  // বাংলা মন্তব্য (২০২৬-১২-৩০): rollback-এর target খোঁজার read tool (R0) —
  // কোন deployId-তে ফিরবো তা না জেনে rollback করা যায় না; agent-রা নিজেই
  // list করে target নির্বাচন করতে পারে, কিন্তু rollback execute HITL-gated।
  server.tool(
    "render.list_deploys",
    "List recent deploys for a Render service (newest first; read-only). Use to find a deployId before render.rollback.",
    {
      accountId: z.string().optional().describe(RENDER_ACCOUNT_HINT),
      serviceId: z.string().describe("The Render service ID (e.g. srv-abc12345)"),
      limit: z.number().int().min(1).max(100).optional().describe("Max deploys to return (default 10)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, serviceId, limit }) => {
      const denial = assertRenderAccess("render.list_deploys", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      try {
        const deploys = await listServiceDeploys(accountId?.trim() || "", serviceId, limit ?? 10);
        return { content: [{ type: "text", text: JSON.stringify(deploys, null, 2) }] };
      } catch (err) {
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  // বাংলা মন্তব্য (২০২৬-১২-৩০): deploy-এর জোড়া — rollback। Policy R2 (render/rollback)।
  // github.merge_pr-এর একই প্যাটার্ন: প্রথম কলে target-bound HITL request তৈরি হয়
  // (কিছুই execute হয় না), admin 'policy.approve' দিয়ে অনুমোদন করলে একই কল
  // approvalRequestId সহ retry-তে তবেই rollback চলে। Approval replay অন্য
  // service/deploy-এ কাজ করবে না (approvalTarget binding)।
  server.tool(
    "render.rollback",
    "Roll back a Render service to a previous deploy (by deployId). HITL-gated: first call returns an approval request; an admin must approve via policy.approve, then retry with approvalRequestId. Use render.list_deploys to find target deploy IDs.",
    {
      accountId: z.string().optional().describe("The account ID (defaults to 'render-primary')"),
      serviceId: z.string().min(1).describe("The Render service ID (e.g. srv-abc12345)"),
      deployId: z.string().min(1).describe("Target deploy to roll back to (from render.list_deploys)"),
      approvalRequestId: z
        .string()
        .optional()
        .describe("HITL request ID from a prior call, already APPROVED by an admin"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ accountId, serviceId, deployId, approvalRequestId }) => {
      const denial = assertRenderAccess("render.rollback", "agent");
      if (denial) return { isError: true, content: [{ type: "text", text: denial }] };
      const resolvedAccount = (accountId?.trim() || "render-primary");
      try {
        const pending = await gateTargetedWrite(
          "render",
          "rollback",
          approvalTarget({ serviceId, deployId }),
          { accountId: resolvedAccount, serviceId, deployId, requestedBy: RequestContextStore.getRole() },
          approvalRequestId,
        );
        if (pending) {
          return {
            content: [{
              type: "text",
              text: JSON.stringify(hitlPendingPayload(
                pending,
                { serviceId, deployId },
                "No rollback was executed.",
              ), null, 2),
            }],
          };
        }
        const data = await rollbackServiceDeploy(resolvedAccount, serviceId, deployId);
        return { content: [{ type: "text", text: JSON.stringify(data, null, 2) }] };
      } catch (err) {
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );
}

