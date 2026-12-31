/**
 * Google Colab Hosted MCP Server tools (`https://colaboratory.googleapis.com/mcp`).
 *
 * বাংলা মন্তব্য: Tiny Brain GPU ট্রেইনিং ও রিমোট কোড এক্সিকিউশনের জন্য Google Colab
 * Hosted MCP সার্ভারের সাথে OAuth 2.0 অটো-রিফ্রেশড Bearer টোকেন দিয়ে সংযুক্ত হয়।
 */

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

const COLAB_MCP_URL = "https://colaboratory.googleapis.com/mcp";
const GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token";

let cachedAccessToken: string | null = null;
let cachedTokenExpiresAt = 0;

async function getColabBearerToken(): Promise<{ ok: true; token: string } | { ok: false; reason: string; hint: string }> {
  const staticToken = (process.env.COLAB_ACCESS_TOKEN || "").trim();
  if (staticToken) return { ok: true, token: staticToken };

  const now = Date.now();
  if (cachedAccessToken && now < cachedTokenExpiresAt - 60_000) {
    return { ok: true, token: cachedAccessToken };
  }

  const clientId = (process.env.COLAB_OAUTH_CLIENT_ID || "").trim();
  const clientSecret = (process.env.COLAB_OAUTH_CLIENT_SECRET || "").trim();
  const refreshToken = (process.env.COLAB_OAUTH_REFRESH_TOKEN || "").trim();

  if (!clientId || !clientSecret || !refreshToken) {
    return {
      ok: false,
      reason: "colab_oauth_not_configured",
      hint: "Set COLAB_OAUTH_CLIENT_ID, COLAB_OAUTH_CLIENT_SECRET, and COLAB_OAUTH_REFRESH_TOKEN (or COLAB_ACCESS_TOKEN) in Infisical [prod].",
    };
  }

  const body = new URLSearchParams({
    client_id: clientId,
    client_secret: clientSecret,
    refresh_token: refreshToken,
    grant_type: "refresh_token",
  });
  const resp = await fetch(GOOGLE_TOKEN_URL, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });
  if (!resp.ok) {
    return {
      ok: false,
      reason: `colab_oauth_refresh_http_${resp.status}`,
      hint: "Verify COLAB_OAUTH_REFRESH_TOKEN and OAuth client credentials in Infisical [prod].",
    };
  }
  const data = (await resp.json()) as { access_token?: string; expires_in?: number };
  if (!data.access_token) {
    return {
      ok: false,
      reason: "colab_oauth_missing_access_token",
      hint: "Google OAuth token endpoint did not return an access_token.",
    };
  }
  cachedAccessToken = data.access_token;
  cachedTokenExpiresAt = now + Math.max(300, Number(data.expires_in || 3600)) * 1000;
  return { ok: true, token: cachedAccessToken };
}

async function callColabMcpRpc(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
  const auth = await getColabBearerToken();
  if (!auth.ok) return { ok: false, reason: auth.reason, hint: auth.hint };

  const resp = await fetch(COLAB_MCP_URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${auth.token}`,
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: Date.now(),
      method,
      params,
    }),
  });
  const text = await resp.text();
  if (!resp.ok) {
    return {
      ok: false,
      status: resp.status,
      reason: `colab_mcp_http_${resp.status}`,
      body: text.slice(0, 600),
    };
  }
  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 9): Colab MCP কখনো SSE ফরম্যাটে উত্তর দেয়
  // ("event: message\ndata: {...}")। আগে JSON.parse ব্যর্থ হলে {ok:true, raw} ফেরত
  // যেত — ভেতরের JSON-RPC error / result.isError লুকিয়ে থাকত (লাইভ-অডিটে
  // execute_code "Request contains an invalid argument" এ ব্যর্থ হয়েও wrapper
  // ok:true দেখিয়েছিল)। এখন data:-লাইন জোড়া দিয়ে পার্স করে ভেতরের ব্যর্থতা উপরে তোলা হয়।
  const parseBody = (body: string): { json: Record<string, unknown> | null } => {
    try {
      return { json: JSON.parse(body) as Record<string, unknown> };
    } catch {
      return { json: null };
    }
  };
  let parsed: { json: Record<string, unknown> | null };
  try {
    parsed = { json: JSON.parse(text) as Record<string, unknown> };
  } catch {
    const dataText = text
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trim())
      .join("\n");
    parsed = dataText ? parseBody(dataText) : { json: null };
  }
  if (!parsed.json) {
    return { ok: false, reason: "colab_mcp_unparseable_response", raw: text.slice(0, 4000) };
  }
  const inner = parsed.json;
  const innerResult = inner.result as Record<string, unknown> | undefined;
  const failed = Boolean(inner.error) || innerResult?.isError === true;
  return failed
    ? { ok: false, reason: "colab_tool_error", result: inner }
    : { ok: true, result: inner };
}

export function registerColabTools(server: McpServer): void {
  server.tool(
    "colab_status",
    "Check Google Colab Hosted MCP configuration and OAuth readiness (never exposes credentials).",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      const hasStatic = Boolean((process.env.COLAB_ACCESS_TOKEN || "").trim());
      const hasOAuth = Boolean(
        (process.env.COLAB_OAUTH_CLIENT_ID || "").trim() &&
          (process.env.COLAB_OAUTH_CLIENT_SECRET || "").trim() &&
          (process.env.COLAB_OAUTH_REFRESH_TOKEN || "").trim()
      );
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                ok: hasStatic || hasOAuth,
                endpoint: COLAB_MCP_URL,
                authMode: hasStatic ? "static_access_token" : hasOAuth ? "oauth_refresh_token" : "unconfigured",
              },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  server.tool(
    "colab_list_tools",
    "List available tools from Google Colab Hosted MCP server (https://colaboratory.googleapis.com/mcp).",
    {},
    { readOnlyHint: true, idempotentHint: true, openWorldHint: true },
    async () => {
      const out = await callColabMcpRpc("tools/list", {});
      return {
        content: [{ type: "text", text: JSON.stringify(out, null, 2) }],
      };
    }
  );

  server.tool(
    "colab_call",
    "Invoke a tool on Google Colab Hosted MCP server (e.g. create_runtime, run_code, delete_runtime) using Infisical OAuth credentials.",
    {
      tool: z.string().min(1).max(128).describe("Colab MCP tool name (discover via colab_list_tools)"),
      arguments: z.record(z.string(), z.unknown()).optional().default({}).describe("Tool arguments object"),
    },
    { readOnlyHint: false, destructiveHint: false, openWorldHint: true },
    async ({ tool, arguments: toolArgs }) => {
      const out = await callColabMcpRpc("tools/call", { name: tool, arguments: toolArgs });
      return {
        content: [{ type: "text", text: JSON.stringify(out, null, 2) }],
      };
    }
  );
}
