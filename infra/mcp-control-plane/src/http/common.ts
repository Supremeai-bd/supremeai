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

// বাংলা (২০২৬-১২-৩০): 1MB → 2MB — 256KB dispatch cap-এর সাথে মিলিয়ে বড় legit
// payload (lockfile ইত্যাদি) transport-এ আটকাত; এখন >256KB tool-স্তরে HITL পায়,
// transport শুধু abuse-এর hard ceiling (2MB) রক্ষা করে। env.ts-এর
// MCP_TOOL_PAYLOAD_MAX_BYTES-এর সাথে সমতুল্য রাখা হয়েছে।
export const MAX_REQUEST_BYTES = 2_097_152;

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
 * বাংলা (২০২৬-১২-৩০): bounded UTF-8 body reader — Content-Length pre-check-এর
 * পাশাপাশি chunked request-এর streaming byte-count (আগে header ছাড়া request
 * সীমাহীন জমত)। cap cross করলে onTooLarge একবার, তারপর request destroy;
 * onBody tooLarge পথে কখনো ডাকা হয় না। Multi-byte split-ও setEncoding সামলায়।
 */
export function readBoundedUtf8Body(
  req: IncomingMessage,
  maxBytes: number,
  onBody: (body: string) => void,
  onTooLarge: () => void,
): void {
  let body = "";
  let bytes = 0;
  let tooLarge = false;
  req.setEncoding("utf8");
  req.on("data", (chunk) => {
    if (tooLarge) return;
    bytes += Buffer.byteLength(chunk as string, "utf8");
    if (bytes > maxBytes) {
      tooLarge = true;
      onTooLarge();
      req.destroy();
      return;
    }
    body += chunk.toString();
  });
  req.on("end", () => {
    if (!tooLarge) onBody(body);
  });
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
 * Simple name-only auth denial → HTTP response (owner directive 2026-12-11).
 *
 * বাংলা: `?client=<name>` দিয়ে এসে DB-তে ওই name না থাকলে আগে ক্লায়েন্ট চুপচাপ
 * read-only viewer হয়ে ঢুকে যেত — ভুল নাম টাইপ করলে "কেন কাজ করছে না" বোঝা
 * যেত না। এখন সৎ, actionable উত্তর: 401 + নামটা DB-তে নেই / নিষ্ক্রিয় /
 * privileged তাই credential দরকার — কোনটা ঠিক বলা হয়।
 */
export function writeNameAuthDenial(
  res: ServerResponse,
  pathname: string,
  denial: { code: "unknown_name" | "inactive_name" | "ambiguous_name" | "credential_required" | "no_client_name"; status?: string; role?: string },
): boolean {
  // Protected protocol doors: refuse BEFORE any MCP session/server exists.
  const gated = pathname === "/mcp" || pathname.startsWith("/mcp/") || pathname === "/sse" || pathname.startsWith("/gemini");
  // Everything else (health, docs, admin routes) keeps its own gate —
  // name-only auth must never 401 those surfaces.
  if (!gated) return false;
  const base = "No 'Authorization' header was sent, so this connection was authorized by client name alone";
  const messages: Record<typeof denial.code, string> = {
    unknown_name: `${base} — but no active client named that exists in the registry. Create it (POST /clients {"name":"<name>","role":"agent"}) or fix the name.`,
    ambiguous_name: `${base} — several registry rows share that name, so no identity can be chosen safely. Rename one of them, or send a bearer credential.`,
    inactive_name: `${base} — the client exists but its status is '${denial.status ?? "inactive"}' (approve it or rotate/revoke intentionally).`,
    credential_required: `${base} — '${denial.role ?? "privileged"}' is a privileged role and is never granted by name alone. Send the client's bearer credential, or a current 6-digit code in the 'x-mcp-totp' header.`,
    no_client_name: "No client name and no Authorization header were sent — Tower requires a DB-registered client name (/mcp/<name> or ?client=<name>) or a bearer credential. Anonymous URL-only access is closed (owner rule 2026-12-27): create the client row first (POST /clients {\"name\":\"<name>\",\"role\":\"<role>\"}).",
  };
  writeJson(res, denial.code === "credential_required" ? 403 : 401, {
    error: messages[denial.code],
    code: `simple_auth_${denial.code}`,
    hint: "GET /auth?format=json for the 10-second version of this contract.",
  }, { "WWW-Authenticate": "Bearer" });
  return true;
}

/**
 * Public discovery of the connection contract — `GET /auth`. Name-only
 * authentication is worthless if nobody can see how to use it; this is the
 * one page an AI client (or its operator) needs.
 */
export function writeAuthGuide(acceptsJson: boolean): string {
  const guide = {
    authentication: "name-only (default)",
    how: "Connect to /mcp?client=<name> (or /mcp/<name>, /agents/<name>/sse). If the registry has an ACTIVE row for that name, its role applies — no token.",
    token_free_roles: ["viewer", "agent"],
    privileged_roles: ["admin", "supremeadmin"],
    privileged_hint: "Never granted by name. Send the user-login credential (email + password) — 'Authorization: Basic base64(email:password)' or x-mcp-user-email + x-mcp-user-password headers; it is verified against the same Supabase auth store as POST /auth/login.",
    privileged_step_up: "admin-tier tasks (anything viewer/agent cannot do) additionally need a 2nd verification: a current 6-digit TOTP in 'x-mcp-totp' (or 'x-mcp-step-up'), or a WhatsApp/Telegram OTP requested via POST /step-up/otp and presented with 'x-mcp-step-up-channel'. viewer/agent-allowed tasks need no step-up.",
    unknown_name: "401 simple_auth_unknown_name — create it with POST /clients {\"name\":\"<name>\",\"role\":\"agent\"}.",
    create_without_admin_key: "POST /clients -H 'Content-Type: application/json' -H 'x-mcp-totp: <current 6-digit code>' -d '{\"name\":\"<name>\",\"role\":\"agent\"}' (new rows start pending → PATCH /clients/<id> {\"status\":\"active\"}).",
    connection_urls: {
      streamable_http: "https://<HOST>/mcp?client=<name>",
      stable_path: "https://<HOST>/mcp/<name>",
      legacy_sse: "https://<HOST>/sse?client=<name>",
    },
    examples: {
      cursor_or_claude_desktop: { mcpServers: { "supremeai-control-tower": { url: "https://<HOST>/mcp?client=<name>" } } },
      curl_probe: "curl -s 'https://<HOST>/mcp?client=<name>' -H 'Accept: application/json, text/event-stream'",
    },
    toggle: "MCP_SIMPLE_AUTH=false restores strict token-only authentication.",
  };
  return acceptsJson ? JSON.stringify(guide) : `SupremeAI MCP Tower — authentication\n\n${JSON.stringify(guide, null, 2)}\n`;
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

/** True when the parsed JSON-RPC body is an `initialize` request (or batch containing one). */
export function isMcpInitializeRequest(body: unknown): boolean {
  if (!body) return false;
  if (Array.isArray(body)) return body.some((m) => m && typeof m === "object" && (m as { method?: unknown }).method === "initialize");
  return typeof body === "object" && (body as { method?: unknown }).method === "initialize";
}

/**
 * #2710 watchdog increment: >10min without ANY sweep completion triggers a
 * rising-edge alarm mirrored into durable health history (__watchdog__ rows).
 */
export function startHealthWatchdog(
  deriveWatchdog: (nowMs: number, bootedAtMs: number, lastSweepMs: number | null, completions: number) => {
    alarmDue: boolean;
    stale: boolean;
    sweepCompletions: number;
    lastCompletedSweepAt: string | null;
  },
  recordWatchdogAlarm: (view: any) => Promise<void>,
): number {
  const bootedAtMs = Date.now();
  let alarmActive = false;
  const timer = setInterval(() => {
    void (async () => {
      try {
        const { globalHealthCache } = await import("../health/snapshot.js");
        const view = deriveWatchdog(
          Date.now(),
          bootedAtMs,
          globalHealthCache.getLastCompletedSweepMs(),
          globalHealthCache.getSweepCompletions(),
        );
        if (view.alarmDue && !alarmActive) {
          alarmActive = true;
          console.error(
            `[HealthWatchdog] no sweep completion in >10min (completions=${view.sweepCompletions}, lastCompletedSweepAt=${String(view.lastCompletedSweepAt)}) — live-but-empty class #2665: registry is stale, not verified-healthy`,
          );
          await recordWatchdogAlarm(view);
        } else if (!view.stale) {
          alarmActive = false;
        }
      } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
    })();
  }, 60_000);
  if (typeof timer.unref === "function") timer.unref();
  return bootedAtMs;
}
