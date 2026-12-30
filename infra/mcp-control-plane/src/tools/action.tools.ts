import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { globalActionExecutor } from "../actions/executor.js";
import { buildRenderDeployAction, buildRenderSetEnvAction, renderEnvValueHash } from "../adapters/render/actions.js";
import { getLatestDeploy, getServiceSummary } from "../adapters/render/index.js";
import { buildRedisFlushAction } from "../adapters/redis/actions.js";
import { buildCloudflarePurgeCacheAction } from "../adapters/cloudflare/actions.js";
import { globalApprovalManager } from "../policy/approvals/lifecycle.js";
import { RequestContextStore, roleRank } from "../policy/auth.context.js";

export async function registerActionTools(server: McpServer): Promise<void> {
  server.tool(
    "action.render_deploy",
    "Trigger a Render service deployment. Pass 'overrideRequestId' if you are executing an already-approved HITL request.",
    {
      serviceId: z.string().describe("Render Service ID"),
      clearCache: z.boolean().optional().describe("Whether to clear build cache"),
      confirm: z.boolean().optional().default(false).describe("Must be true to execute (destructive guard)"),
      dry_run: z.boolean().optional().default(false).describe("If true, return the plan without executing"),
      overrideRequestId: z.string().optional().describe("Approved Request ID to bypass policy engine")
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    async ({ serviceId, clearCache, confirm, dry_run, overrideRequestId }) => {
      try {
        const plan = buildRenderDeployAction(serviceId, clearCache);
        if (dry_run) {
          // বাংলা (২০২৬-১২-৩০, plan P1-6): chat bridge থেকে dry_run preview অনুমোদিত —
          // তাই preview-এ live সারসংক্ষেপ (service + সর্বশেষ deploy) agent নিজে দেখতে
          // পারে। viewer-এর জন্য plan-only (Tower key দিয়ে metadata পড়া agent+ স্তরে)।
          const preview: Record<string, unknown> = { dry_run: true, plan };
          if (roleRank(RequestContextStore.getRole()) >= 1) {
            try {
              const [summary, latest] = await Promise.allSettled([
                getServiceSummary("render-primary", serviceId),
                getLatestDeploy("render-primary", serviceId),
              ]);
              preview.liveInfo = {
                service: summary.status === "fulfilled" ? summary.value : null,
                latestDeploy: latest.status === "fulfilled" ? latest.value : null,
                note: "Preview only — nothing was deployed. Executing requires confirm=true plus admin HITL approval (R2).",
              };
            } catch {
              preview.liveInfo = "unavailable";
            }
          } else {
            preview.liveInfo = "plan-only preview (agent role or above required for live service info)";
          }
          return { content: [{ type: "text", text: JSON.stringify(preview, null, 2) }] };
        }
        if (!confirm) {
          return { isError: true, content: [{ type: "text", text: "confirm must be true to execute action.render_deploy" }] };
        }
        const result = await globalActionExecutor.execute(plan, overrideRequestId);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err: any) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: err.message }] };
      }
    }
  );

  // বাংলা (২০২৬-১২-৩০, plan P1-5): env var SET — write-only HITL executor-action।
  // মান কখনো ফেরত/লগ/audit হয় না (শুধু SHA-256 hash approval-এ বাঁধা); presence
  // check (render.get_env_var_keys, agent+) → set-request (এই টুল, admin HITL) একই flow।
  // override-এ binding check deploy-এর চেয়ে শক্ত: approved service/key/value-hash
  // হুবহু না মিললে (value বদলে replay) execute হয় না।
  server.tool(
    "action.render_set_env_var",
    "Set one env var on a Render service (WRITE-ONLY: the value is never returned, logged, or audited — only its SHA-256 hash). HITL-gated (R2): first call returns PENDING_APPROVAL; an admin approves via policy.approve, then retry with confirm=true + overrideRequestId and the SAME value. dry_run=true returns the label-only plan (chat-bridge-safe preview).",
    {
      accountId: z.string().optional().describe("Render account ID (defaults to 'render-primary')"),
      serviceId: z.string().min(1).describe("Render Service ID"),
      key: z.string().min(1).describe("Env var KEY name, e.g. FOO_BAR"),
      value: z.string().min(1).describe("Env var VALUE (write-only; binds approval by hash, never echoed)"),
      confirm: z.boolean().optional().default(false).describe("Must be true to execute (destructive guard)"),
      dry_run: z.boolean().optional().default(false).describe("If true, return the label-only plan without executing"),
      overrideRequestId: z.string().optional().describe("Approved Request ID to bypass policy engine (must match this exact service/key/value)")
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    async ({ accountId, serviceId, key, value, confirm, dry_run, overrideRequestId }) => {
      try {
        const account = accountId?.trim() || "render-primary";
        if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
          return { isError: true, content: [{ type: "text", text: "Invalid env var key name (expected [A-Za-z_][A-Za-z0-9_]*)" }] };
        }
        const plan = buildRenderSetEnvAction(account, serviceId, key, value);
        if (dry_run) {
          return { content: [{ type: "text", text: JSON.stringify({ dry_run: true, plan: { context: plan.context, description: plan.description, parameters: plan.parameters } }, null, 2) }] };
        }
        if (!confirm) {
          return { isError: true, content: [{ type: "text", text: "confirm must be true to execute action.render_set_env_var" }] };
        }
        if (overrideRequestId) {
          const req = globalApprovalManager.getRequest(overrideRequestId);
          const bound = (req?.metadata ?? {}) as Record<string, unknown>;
          if (
            !req ||
            req.context.provider !== "render" ||
            req.context.action !== "set_env_var" ||
            bound.accountId !== account ||
            bound.serviceId !== serviceId ||
            bound.key !== key ||
            bound.valueHash !== renderEnvValueHash(value)
          ) {
            return { isError: true, content: [{ type: "text", text: "Approval binding mismatch: this request was not issued for this exact service/key/value. Request a fresh approval." }] };
          }
        }
        const result = await globalActionExecutor.execute(plan, overrideRequestId);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err: any) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: err.message }] };
      }
    }
  );

  server.tool(
    "action.redis_flush",
    "Flush Redis cache (optionally by prefix). Pass 'overrideRequestId' if you are executing an already-approved HITL request.",
    {
      prefix: z.string().optional().describe("Prefix to match keys. If empty, flushes all."),
      confirm: z.boolean().optional().default(false).describe("Must be true to execute (destructive guard)"),
      dry_run: z.boolean().optional().default(false).describe("If true, return the plan without executing"),
      overrideRequestId: z.string().optional().describe("Approved Request ID to bypass policy engine")
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ prefix, confirm, dry_run, overrideRequestId }) => {
      try {
        const plan = buildRedisFlushAction(prefix);
        if (dry_run) {
          return { content: [{ type: "text", text: JSON.stringify({ dry_run: true, plan }, null, 2) }] };
        }
        if (!confirm) {
          return { isError: true, content: [{ type: "text", text: "confirm must be true to execute action.redis_flush" }] };
        }
        const result = await globalActionExecutor.execute(plan, overrideRequestId);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err: any) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: err.message }] };
      }
    }
  );

  server.tool(
    "action.cloudflare_purge",
    "Purge Cloudflare Cache. Pass 'overrideRequestId' if you are executing an already-approved HITL request.",
    {
      confirm: z.boolean().optional().default(false).describe("Must be true to execute (destructive guard)"),
      dry_run: z.boolean().optional().default(false).describe("If true, return the plan without executing"),
      overrideRequestId: z.string().optional().describe("Approved Request ID to bypass policy engine")
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ confirm, dry_run, overrideRequestId }) => {
      try {
        const plan = buildCloudflarePurgeCacheAction();
        if (dry_run) {
          return { content: [{ type: "text", text: JSON.stringify({ dry_run: true, plan }, null, 2) }] };
        }
        if (!confirm) {
          return { isError: true, content: [{ type: "text", text: "confirm must be true to execute action.cloudflare_purge" }] };
        }
        const result = await globalActionExecutor.execute(plan, overrideRequestId);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err: any) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: err.message }] };
      }
    }
  );
}
