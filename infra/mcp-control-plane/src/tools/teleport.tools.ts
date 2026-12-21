import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { RequestContextStore } from "../policy/auth.context.js";
import { getClient } from "../policy/client-registry.js";
import {
  enqueueTask,
  getPresence,
  heartbeatClient,
  listPresence,
  listTasks,
  reportTask,
  type DispatchOrigin,
  type DispatchPriority,
} from "../tasks/dispatch_queue.js";

/**
 * Supreme Teleport Phase 1 — Control Tower tools (Gate T-1).
 * (SUPREME_TELEPORT plan §৩.২ + §৬ Phase 1; issues #581/#1544)
 *
 * বাংলা: চারটি টুল — `teleport.task_dispatch`, `teleport.task_list`,
 * `teleport.task_report`, `teleport.client_heartbeat`। সবই central index.ts-র
 * default-deny RBAC + per-identity rate-limit wrapper-এর ভেতরে রেজিস্টার হয়
 * (bearer ছাড়া কোনো handler চলে না — সেটি কেন্দ্রীয় গেটের চুক্তি, এখানে পুনরায়
 * লেখা হয় না)। এখানকার fail-closed চুক্তি (Gate T-1): target/clientId ছাড়া
 * বা অজ্ঞাত ক্লায়েন্টে dispatch/heartbeat — নিশ্চিত ব্যর্থতা, নীরব success নয়।
 *
 * Core handlers সরল ফাংন হিসেবে export — contract test (`test_teleport_dispatch.ts`)
 * সরাসরি সেগুলো ডাকে, MCP wrapper শুধু content shape বানায়।
 */

export type HandlerResult =
  | { ok: true; data: unknown }
  | { ok: false; error: string };

function fail(error: string): HandlerResult {
  return { ok: false, error };
}

function ok(data: unknown): HandlerResult {
  return { ok: true, data };
}

/** Gate T-1: dispatch-এর জন্য target হতে হবে রেজিস্টারড ক্লায়েন্ট বা "all"। */
export function resolveDispatchTarget(target: string): HandlerResult {
  const trimmed = target.trim();
  if (!trimmed) {
    return fail("target (client_id) is required — dispatch fail-closed (Gate T-1)");
  }
  if (trimmed === "all") return ok("all");
  if (!getClient(trimmed)) {
    return fail(`unknown target '${trimmed}' — register the client first (fail-closed, Gate T-1)`);
  }
  return ok(trimmed);
}

export interface DispatchArgs {
  target: string;
  prompt: string;
  priority: DispatchPriority;
  origin: DispatchOrigin;
  tenantId?: string;
}

export function handleTaskDispatch(args: DispatchArgs): HandlerResult {
  const resolved = resolveDispatchTarget(args.target);
  if (!resolved.ok) return resolved;
  const prompt = args.prompt.trim();
  if (!prompt) return fail("prompt is required — dispatch fail-closed");
  const tenantId =
    args.tenantId ?? RequestContextStore.get()?.tenantId ?? "tenant_default";
  const task = enqueueTask({
    target: resolved.data as string,
    prompt,
    priority: args.priority,
    origin: args.origin,
    tenantId,
  });
  return ok(task);
}

export interface ListArgs {
  target?: string;
  state?: "queued" | "succeeded" | "failed";
  tenantId?: string;
}

export function handleTaskList(args: ListArgs): HandlerResult {
  if (args.target !== undefined && args.target.trim() !== "" && args.target !== "all") {
    const resolved = resolveDispatchTarget(args.target);
    if (!resolved.ok) return resolved;
  }
  const tasks = listTasks({
    target: args.target && args.target !== "all" ? args.target : undefined,
    state: args.state,
    tenantId: args.tenantId,
  });
  return ok({ count: tasks.length, tasks });
}

export interface ReportArgs {
  taskId: string;
  status: "succeeded" | "failed";
  output?: string;
}

export function handleTaskReport(args: ReportArgs): HandlerResult {
  const taskId = args.taskId.trim();
  if (!taskId) return fail("taskId is required — report fail-closed");
  const task = reportTask(taskId, args.status, args.output);
  if (task instanceof Error) return fail(task.message);
  return ok(task);
}

export interface HeartbeatArgs {
  clientId: string;
}

export function handleClientHeartbeat(args: HeartbeatArgs): HandlerResult {
  const clientId = args.clientId.trim();
  if (!clientId) return fail("clientId is required — heartbeat fail-closed (Gate T-1)");
  if (!getClient(clientId)) {
    return fail(`unknown client '${clientId}' — register before heartbeat (fail-closed, Gate T-1)`);
  }
  const record = heartbeatClient(clientId);
  const status = getPresence(clientId);
  return ok({ ...record, online: status?.online ?? true });
}

export function handleDeviceStatus(): HandlerResult {
  return ok({ devices: listPresence() });
}

function text(result: HandlerResult) {
  return {
    content: [
      {
        type: "text" as const,
        text: JSON.stringify(result.ok ? result.data : { error: result.error }, null, 2),
      },
    ],
    ...(result.ok ? {} : { isError: true as const }),
  };
}

export async function registerTeleportTools(server: McpServer): Promise<void> {
  server.tool(
    "teleport.task_dispatch",
    "Supreme Teleport Phase 1: dispatch a user prompt to a registered local device/client (target: client_id or 'all'). Fail-closed: missing/unknown target or empty prompt is rejected. Origin records how the command arrived (telegram/dashboard/api).",
    {
      target: z
        .string()
        .min(1)
        .max(64)
        .regex(/^[a-zA-Z0-9_-]+$/, "target must be a client id (or 'all')")
        .describe("Target client id, e.g. 'antigravity-local', 'cline-node', or 'all'"),
      prompt: z.string().min(1).max(8000).describe("The instruction to execute on the target device"),
      priority: z
        .enum(["normal", "urgent"])
        .default("normal")
        .describe("Dispatch priority — urgent tasks surface first"),
      origin: z
        .enum(["telegram", "dashboard", "api"])
        .default("api")
        .describe("Where the command originated"),
      tenantId: z.string().optional().describe("Tenant scope (defaults to caller context)"),
    },
    { readOnlyHint: false },
    async (args) => text(handleTaskDispatch(args as DispatchArgs))
  );

  server.tool(
    "teleport.task_list",
    "List Supreme Teleport dispatch tasks (urgent first). Filter by target client, state (queued/succeeded/failed) or tenant. Read-only queue view for the dashboard/telegram selectors.",
    {
      target: z.string().optional().describe("Filter by target client id (omit or 'all' for every target)"),
      state: z.enum(["queued", "succeeded", "failed"]).optional().describe("Filter by task state"),
      tenantId: z.string().optional().describe("Filter by tenant"),
    },
    { readOnlyHint: true },
    async (args) => text(handleTaskList(args as ListArgs))
  );

  server.tool(
    "teleport.task_report",
    "Report the honest terminal result of a dispatched teleport task (succeeded | failed + output). Rejects unknown tasks and double-reports — a terminal task can never be rewritten (no fake success).",
    {
      taskId: z.string().min(1).max(64).describe("Dispatch task id, e.g. 'DSP-1a2b3c4d'"),
      status: z.enum(["succeeded", "failed"]).describe("Execution outcome as observed by the client"),
      output: z.string().max(16000).optional().describe("Result text, diff summary, or error message"),
    },
    { readOnlyHint: false },
    async (args) => text(handleTaskReport(args as ReportArgs))
  );

  server.tool(
    "teleport.client_heartbeat",
    "Record a liveness heartbeat for a registered teleport client and return its presence (online within the 90s window). Fail-closed: unknown/unregistered clients are rejected.",
    {
      clientId: z
        .string()
        .min(1)
        .max(64)
        .regex(/^[a-zA-Z0-9_-]+$/, "clientId must be alphanumeric, dashes, or underscores")
        .describe("Registered client id (client.register output)"),
    },
    { readOnlyHint: false },
    async (args) => text(handleClientHeartbeat(args as HeartbeatArgs))
  );

  server.tool(
    "teleport.device_status",
    "List all teleport device presence records with online/stale flags (90s window) — registry-truth only, no mock devices.",
    {},
    { readOnlyHint: true },
    async () => text(handleDeviceStatus())
  );
}
