/**
 * Shared plumbing for the Control Tower HTTP surface (src/http_server.ts + src/http/*_routes.ts).
 *
 * Moved verbatim out of src/http_server.ts so the route modules can write responses without
 * importing the server module back (no import cycle). Behaviour unchanged:
 *   - JSON is gzip-compressed (gzipSync + Content-Encoding) when the caller accepts gzip and the
 *     payload is ≥ 1 KiB — the free-tier bandwidth guard checks this file and http_server.ts.
 *   - `setRequestAcceptsGzip` is the per-request fallback the server sets on every request.
 */

import type { IncomingMessage, ServerResponse } from "node:http";
import { gzipSync } from "node:zlib";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { UserRole } from "../policy/auth.context.js";
import type { ExternalClient } from "../policy/client-registry.js";

export const MAX_REQUEST_BYTES = 1_048_576;

let currentReqAcceptsGzip = false;

/** Per-request gzip preference fallback (used when `res.req` is unavailable). */
export function setRequestAcceptsGzip(acceptsGzip: boolean): void {
  currentReqAcceptsGzip = acceptsGzip;
}

/**
 * বাংলা মন্তব্য: Buffer-chunk সরাসরি toString() করলে chunk-সীমায় ভাঙা বহু-বাইট UTF-8 অক্ষর (বাংলা)
 * U+FFFD হয়ে যায় — setEncoding Node-এর StringDecoder দিয়ে অক্ষর জোড়া লাগায়। পুরো বডি জমলে onEnd।
 */
export function readUtf8Body(req: IncomingMessage, onEnd: (body: string) => void): void {
  let body = "";
  req.setEncoding("utf8");
  req.on("data", (chunk) => { body += chunk.toString(); });
  req.on("end", () => onEnd(body));
}

/**
 * বাংলা: POST body → JSON অবজেক্ট, এক জায়গায়। `/clients`, `/tenants` আর
 * `/agent-identities` — তিনটিই একই preamble লিখত (jscpd exact-clone guard
 * ধরেছিল)। ভুল/খালি body মানে সবসময় `{}`; ফিল্ড-যাচাই caller-এর দায়িত্ব।
 */
export function readJsonObjectBody(body: string): Record<string, unknown> {
  const parsed = JSON.parse(body || "{}") as unknown;
  return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
}

/** বাংলা: `name` বাধ্যতামূলক ও খালি-নয় — তিনটি তৈরি-route-এর সাধারণ শর্ত। */
export function requireTrimmedName(input: Record<string, unknown>): string {
  if (typeof input.name !== "string" || !input.name.trim()) throw new Error("name is required");
  return input.name.trim();
}

export function requestPath(req: IncomingMessage): string {
  return new URL(req.url ?? "/", `http://${req.headers.host || "localhost"}`).pathname;
}

export function writeJson(res: ServerResponse, status: number, payload: unknown, extraHeaders: Record<string, string> = {}): void {
  const raw = JSON.stringify(payload);
  const reqAcceptEncoding = (res as { req?: IncomingMessage }).req?.headers?.["accept-encoding"];
  const acceptsGzip = reqAcceptEncoding !== undefined ? /\bgzip\b/i.test(String(reqAcceptEncoding)) : currentReqAcceptsGzip;
  if (acceptsGzip && Buffer.byteLength(raw) >= 1024) {
    const compressed = gzipSync(Buffer.from(raw, "utf-8"));
    res.writeHead(status, {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Content-Encoding": "gzip",
      "Vary": "Accept-Encoding",
      ...extraHeaders,
    });
    res.end(compressed);
    return;
  }
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...extraHeaders,
  });
  res.end(raw);
}

/**
 * Per-request values a route handler needs. Built in http_server.ts AFTER the caller has been
 * resolved and the auth / step-up / tenant-slug / CORS gates have run, so handlers only ever see
 * already-authorized requests (they still re-check roles themselves — defense in depth, #698).
 */
export interface RouteContext {
  req: IncomingMessage;
  res: ServerResponse;
  url: string;
  pathname: string;
  role: UserRole | null;
  client: ExternalClient | undefined;
  tenantId: string;
  isGlobalAdmin: boolean;
  /** Bearer → role resolver owned by http_server.ts (auth code never leaves that file). */
  resolveRole: (req: IncomingMessage) => UserRole | null;
  /** Fresh per-session MCP server factory (startHttpServer's argument). */
  serverFactory: () => Promise<McpServer>;
  /** Boot time of the health watchdog — /health staleness telemetry is relative to it. */
  healthWatchdogBootedAtMs: number;
}
