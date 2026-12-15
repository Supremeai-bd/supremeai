import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { harnessAdapter } from "../adapters/harness/index.js";
import { RequestContextStore, roleRank, type UserRole } from "../policy/auth.context.js";
import { taskStepUpDenial } from "../policy/task_step_up.js";

function assertHarnessAccess(toolName: string, minRole: UserRole): string | null {
  const store = RequestContextStore.get();
  if (!store) {
    return null;
  }
  if (roleRank(store.role) < roleRank(minRole)) {
    return `Forbidden: tool '${toolName}' requires ${minRole} role or higher (current role: '${store.role}').`;
  }
  // বাংলা (owner directive 2026-12-15): admin-tier কাজে task-wise ২য় যাচাই।
  return taskStepUpDenial({ toolName, minRole, role: store.role, clientId: store.clientId });
}

export function registerHarnessTools(server: McpServer): void {
  // 1. harness.ping
  server.tool(
    "harness.ping",
    "Check connectivity and access to the Harness Next-Gen platform.",
    {},
    { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    async () => {
      const err = assertHarnessAccess("harness.ping", "viewer");
      if (err) return { content: [{ type: "text", text: err }] };

      const res = await harnessAdapter.ping();
      return { content: [{ type: "text", text: JSON.stringify(res, null, 2) }] };
    }
  );

  // 2. harness.pipeline_status
  server.tool(
    "harness.pipeline_status",
    "Query execution status of a Harness deployment or verification pipeline.",
    {
      executionId: z.string().optional().describe("The execution UUID to inspect (or pass execution_id / pipeline_id)"),
      execution_id: z.string().optional().describe("Snake_case alias for executionId"),
      pipeline_id: z.string().optional().describe("Alias for executionId / pipeline execution ID"),
    },
    { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    async ({ executionId, execution_id, pipeline_id }) => {
      // বাংলা মন্তব্য: #1048 ফিক্স — camelCase এবং snake_case উভয় প্যারামিটার গ্রহণ করা হচ্ছে
      const err = assertHarnessAccess("harness.pipeline_status", "viewer");
      if (err) return { content: [{ type: "text", text: err }] };
      const resolvedId = (executionId || execution_id || pipeline_id || "").trim();
      if (!resolvedId) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'executionId' (or 'execution_id' / 'pipeline_id') is required" }],
        };
      }

      const status = await harnessAdapter.getExecutionStatus(resolvedId);
      return { content: [{ type: "text", text: JSON.stringify(status, null, 2) }] };
    }
  );

  // 3. harness.list_environments
  server.tool(
    "harness.list_environments",
    "List registered deployment environments in Harness (e.g. Production).",
    {},
    { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    async () => {
      const err = assertHarnessAccess("harness.list_environments", "viewer");
      if (err) return { content: [{ type: "text", text: err }] };

      const envs = await harnessAdapter.listEnvironments();
      return { content: [{ type: "text", text: JSON.stringify(envs, null, 2) }] };
    }
  );
}
