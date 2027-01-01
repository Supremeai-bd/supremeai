import { createHmac } from "node:crypto";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { env } from "../lib/env.js";
import { RequestContextStore, roleRank } from "../policy/auth.context.js";
import { mcpJsonOk, mcpTextError, requireAdminScope } from "./admin-scope.js";

/**
 * Live Browser proxy tools (B.1/V.10, 2027-01-02) — Tower ↔ apps/browser
 * (supremeai-browser-live) owner-scoped session API।
 *
 * বাংলা মন্তব্য: browser service owner-proof চায় (X-SupremeAI-Browser-Owner +
 * HMAC proof, 60s TTL — apps/browser/live_sessions.owner_from_headers)।
 * Tower একই secret precedence ব্যবহার করে নিজের service-owner-এর হয়ে proof
 * মিন্ট করে: BROWSER_SERVICE_TOKEN → STEALTH_WEBHOOK_SECRET →
 * SUPREMEAI_MASTER_KEY → API_KEY_SIGNING_SECRET। Secret না থাকলে টুল
 * সৎভাবে disabled ফেরত দেয় (tiny_brain.tools-এর ধাঁচ) — session কখনো fabricate নয়।
 *
 * Access: browser.view = agent read (DB grant tower_invoke নয় — সরাসরি
 * tool_access_policy row); browser.action = HITL write — requireAdminScope
 * (global-admin অথবা যাচাইকৃত tenant admin token) ছাড়া চলবে না।
 */

const BROWSER_OWNER = (): string =>
  (process.env.BROWSER_TOWER_OWNER || "").trim() || "supremeai-tower";

function proofSecret(): string {
  return (
    process.env.BROWSER_SERVICE_TOKEN ||
    process.env.STEALTH_WEBHOOK_SECRET ||
    process.env.SUPREMEAI_MASTER_KEY ||
    process.env.API_KEY_SIGNING_SECRET ||
    ""
  ).trim();
}

function browserBaseUrl(): string {
  return env.render.browser.url.replace(/\/+$/, "");
}

function ownerHeaders(): Record<string, string> | null {
  const secret = proofSecret();
  if (!secret) return null;
  const owner = BROWSER_OWNER();
  const ts = Math.floor(Date.now() / 1000);
  const sig = createHmac("sha256", secret)
    .update(`browser-owner-v1.${owner}.${ts}`)
    .digest("hex");
  return {
    "X-SupremeAI-Browser-Owner": owner,
    "X-SupremeAI-Browser-Owner-Proof": `${ts}.${sig}`,
    "Content-Type": "application/json",
  };
}

const DISABLED_BROWSER = {
  ok: false,
  disabled: true,
  reason:
    "Browser tools disabled: no owner-proof secret configured " +
    "(set BROWSER_SERVICE_TOKEN — the same secret the browser service uses). " +
    "No sessions are fabricated.",
};

function agentContextDenial(toolName: string): string | null {
  const store = RequestContextStore.get();
  if (!store) {
    return `Forbidden: tool '${toolName}' requires an authenticated request context (default-deny).`;
  }
  if (!store.isGlobalAdmin && roleRank(store.role) < 1) {
    return `Forbidden: tool '${toolName}' requires agent role or higher (current role: '${store.role}').`;
  }
  return null;
}

async function proxyBrowser(
  path: string,
  init: { method: string; body?: unknown },
): Promise<{ status: number; data: unknown }> {
  const headers = ownerHeaders() as Record<string, string>;
  const res = await fetch(`${browserBaseUrl()}${path}`, {
    method: init.method,
    headers,
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = JSON.parse(text) as unknown;
  } catch {
    data = { raw: text.slice(0, 300) };
  }
  return { status: res.status, data };
}

function proxyError(status: number, data: unknown): string {
  const detail =
    data !== null && typeof data === "object" && "detail" in data
      ? String((data as { detail: unknown }).detail).slice(0, 300)
      : JSON.stringify(data).slice(0, 300);
  return `Browser service http_${status}: ${detail}`;
}

export function registerBrowserTools(server: McpServer): void {
  server.registerTool(
    "browser.view",
    {
      description:
        "List live browser sessions owned by the Tower service owner on the browser service (Read-Only). Disabled honestly when no owner-proof secret is configured.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {},
    },
    async () => {
      const deny = agentContextDenial("browser.view");
      if (deny) return mcpTextError(deny);
      if (!ownerHeaders()) return mcpJsonOk({ ...DISABLED_BROWSER });
      try {
        const { status, data } = await proxyBrowser("/api/browser/automation/sessions", { method: "GET" });
        if (status !== 200) return mcpTextError(proxyError(status, data));
        return mcpJsonOk({ source: "browser-service", ...(data as object) });
      } catch (err) {
        return mcpTextError(`Error: ${(err as Error).message}`);
      }
    },
  );

  server.registerTool(
    "browser.action",
    {
      description:
        "Drive the live browser (HITL — admin scope required): create/act/pause/resume/close owner-scoped browser sessions via the browser service. Without a verified admin scope this tool refuses.",
      annotations: { readOnlyHint: false, idempotentHint: false },
      inputSchema: {
        operation: z
          .enum(["create", "act", "pause", "resume", "close"])
          .describe("Browser operation to proxy"),
        session_id: z.string().optional().describe("Target session (required except create)"),
        action: z.string().optional().describe("Action verb for operation 'act' (service-side validated)"),
        payload: z
          .record(z.string(), z.unknown())
          .optional()
          .describe("Extra action payload fields forwarded to POST /actions"),
        label: z.string().max(120).optional().describe("Session label for operation 'create'"),
        url: z.string().optional().describe("Initial URL for operation 'create'"),
        adminToken: z
          .string()
          .optional()
          .describe("Tenant admin token (HITL) — or call under a global-admin session"),
      },
    },
    async ({ operation, session_id, action, payload, label, url, adminToken }) => {
      const scope = requireAdminScope(adminToken);
      if (!scope.ok) {
        return mcpTextError(scope.error ?? "Forbidden: browser.action requires admin scope (HITL).");
      }
      if (!ownerHeaders()) return mcpJsonOk({ ...DISABLED_BROWSER });
      try {
        let status: number;
        let data: unknown;
        if (operation === "create") {
          ({ status, data } = await proxyBrowser("/api/browser/automation/sessions", {
            method: "POST",
            body: { label: label ?? "Tower browser", ...(url ? { url } : {}) },
          }));
        } else if (operation === "act") {
          if (!session_id || !action) return mcpTextError("browser.action 'act' requires session_id and action.");
          ({ status, data } = await proxyBrowser("/api/browser/automation/actions", {
            method: "POST",
            body: { session_id, action, ...(payload ?? {}) },
          }));
        } else if (operation === "pause" || operation === "resume") {
          ({ status, data } = await proxyBrowser(`/api/browser/automation/${operation}`, {
            method: "POST",
            body: { session_id: session_id ?? null },
          }));
        } else {
          if (!session_id) return mcpTextError("browser.action 'close' requires session_id.");
          ({ status, data } = await proxyBrowser(
            `/api/browser/automation/sessions/${encodeURIComponent(session_id)}`,
            { method: "DELETE" },
          ));
        }
        if (status < 200 || status >= 300) return mcpTextError(proxyError(status, data));
        return mcpJsonOk({ source: "browser-service", operation, ...(data as object) });
      } catch (err) {
        return mcpTextError(`Error: ${(err as Error).message}`);
      }
    },
  );
}
