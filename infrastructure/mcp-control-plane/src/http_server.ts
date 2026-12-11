#!/usr/bin/env node
/**
 * SupremeAI MCP Control Tower — Main Entry Point
 * Supports both stdio (local: Claude Desktop, Cursor) and HTTP Streamable (remote)
 *
 * Environment loading (#109): ALL environment config — including the single
 * repo-root `.env` load — lives in `lib/env.ts` (SSOT). This file must not
 * parse `process.env` directly; every knob is a validated getter on `env`.
 */

import { timingSafeEqual, randomUUID } from "node:crypto";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { z } from "zod";
import { env } from "./lib/env.js";
import {
  mcpRateBuckets,
  toolIdentityRateBuckets,
  mcpRateLimitConfig,
  consumeSlidingWindow,
  consumeMcpRateLimit,
  toolRateLimitIdentity,
  consumeToolRateLimit,
  mutationToolGateError,
  toolPayloadError,
  ToolExecutionTimeoutError,
  truncateToolResult,
} from "./lib/mcp_rate_limit.js";
import { registerAllTools } from "./tools/index.js";
import { RequestContextStore, type UserRole } from "./policy/auth.context.js";
import { hasActiveStepUp, isStepUpEnforced, verifyStepUpCode } from "./policy/step_up.js";
import { recordSlotAudit } from "./policy/slot-audit.js";
import { deriveWatchdog, recordWatchdogAlarm } from "./health/watchdog.js";
import { defaultClientScopes, effectiveClientScopes, getClient, getStableClientByName, initClientRegistry, resolveClient, resolveClientByName, roleAllows, scopeAllows, type ExternalClient } from "./policy/client-registry.js";
import { extractClientInfoName, recordPresence, registerIoredis } from "./registry/mcp_presence.js";
import { createBuiltinManifest } from "./registry/mcp.contracts.js";
import { autoRegisterGuestClient, clientIpFor, isValidClientName } from "./policy/auto-register.js";
import { accessModeFor, publicAccessManifest, isPublicSafeResource, toolAccessErrorAsync } from "./policy/mcp-access.js";
import {
  assertSlotAuthorization,
  resolveSlotSession,
} from "./policy/slot-verification.js";
import { attachDiscoveryFilter } from "./policy/tool-visibility.js";
import { pickPressureEvictionSessionId } from "./lib/session_admission.js";
import { isSimpleNameAuthEnabled } from "./lib/simple_name_auth.js";
import { resolveSessionPrincipal, SESSION_FALLBACK_ROLE } from "./lib/session_principal.js";
import { verifyApprovalLink } from "./policy/approvals/signing.js";
import { registerFederatedCiWatcher } from "./events/federated_ci_watcher.js";
import { registerCommandRouter } from "./events/command_router.js";
import { validateRuntimeKnobs } from "./lib/env.js";
import { pullSecretsIntoProcessEnv } from "./adapters/infisical/index.js";
import { MemorySubAdapter } from "./adapters/memory/index.js";
import {
  verifyTenantAdminToken,
} from "./tenancy/tenant.registry.js";
import { verifyVanitySubdomainAccess } from "./tenancy/slug.resolver.js";
// #2596: সেন্ট্রাল টাস্ক কিউ — GitHub rate-limit ও ghost-state নির্মূলের লিজ-স্টেট মেশিন।
import {
  initTaskRegistry,
} from "./tasks/task-registry.js";
// বাংলা মন্তব্য: route বডিগুলো src/http/*.ts-এ (line-budget hotspot ভাঙা); caller-resolution ও
// auth/step-up/CORS gate এখনো এই ফাইলেই, সব handler-এর আগে চলে। src/http/ পুরোটাই
// tiny_brain_pr_guard SECRET_PREFIXES-এ — তাই সরানো route-ও মানুষের রিভিউ ছাড়া বদলায় না।
import { MAX_REQUEST_BYTES, requestPath, setRequestAcceptsGzip, writeJson, writeNameAuthDenial, type RouteContext } from "./http/common.js";
import { handleHealthLiveRoutes, handleHealthOpsRoutes } from "./http/health_routes.js";
import { handleCiAttestationRoutes } from "./http/ci_routes.js";
import { handleClientRoutes } from "./http/client_routes.js";
import { handleAuthGuideRoutes } from "./http/auth_guide_routes.js";
import { handleTenantRoutes } from "./http/tenant_routes.js";
import { handleTaskRoutes } from "./http/task_routes.js";
import { handleGeminiRoutes } from "./http/gemini_routes.js";
import { handleAdminRoutes } from "./http/admin_routes.js";
const MCP_MANIFEST_URI = "control-tower://server/manifest";

// বাংলা (#2091): auth/caller-resolution `src/http/auth.ts`-এ সরানো হলো (line budget);
// নাম একই রেখে re-export — নিচের call-site ও `RouteContext.resolveRole` অপরিবর্তিত।
import { resolveCaller, resolveRole, safeEqual, type CallerContext } from "./http/auth.js";
export { resolveCaller, resolveRole, safeEqual, type CallerContext };

async function startHttpServer(serverFactory: () => Promise<McpServer>): Promise<void> {
  // Dynamically import transports
  const { StreamableHTTPServerTransport } = await import(
    "@modelcontextprotocol/sdk/server/streamableHttp.js"
  );
  const { SSEServerTransport } = await import(
    "@modelcontextprotocol/sdk/server/sse.js"
  );

  type StreamableTransport = InstanceType<typeof StreamableHTTPServerTransport>;

  // Per-session transports for SSE
  const sseSessions = new Map<string, any>();
  const sseClientMap = new Map<string, ExternalClient>();
  // #48: per-session slot bindings — credential-verified slot identity that
  // every subsequent /messages re-checks live (immediate-next-check
  // revocation for in-flight SSE streams).
  const sseSlotMap = new Map<string, { slotId: string; credentialId?: string }>();

  // ── Per-session transports for streamable HTTP /mcp (#2588) ────────────────
  // The old boot-time GLOBAL singleton transport was the root cause of the
  // `404 -32001 Session not found` outage: once ANY client closed a session
  // the SDK marked the shared transport `_closed` and every subsequent
  // `initialize` from every new client (e.g. Gemini Spark) failed forever.
  // Like /sse, each `initialize` now gets a FRESH transport + a FRESH
  // per-session McpServer; later requests are routed by the Mcp-Session-Id
  // header. The auto-registered guest client is stored per session so every
  // request re-reads its role from the registry — admin role changes apply
  // instantly, with no server restart.
  interface HttpSessionEntry {
    transport: StreamableTransport;
    server: McpServer;
    client?: ExternalClient;
    lastActivityMs: number;
    /** #48: slot binding re-verified live on every session request. */
    slot?: { slotId: string; credentialId?: string };
  }
  const httpSessions = new Map<string, HttpSessionEntry>();

  /** Drop idle /mcp sessions so long-lived processes cannot leak transports. */
  function reapIdleHttpSessions(): void {
    // #109: idle interval through the validated env SSOT (0 = never reap).
    const idleMs = env.runtime.httpSessionIdleMs;
    if (idleMs <= 0 || httpSessions.size === 0) return;
    const cutoff = Date.now() - idleMs;
    for (const entry of httpSessions.values()) {
      if (entry.lastActivityMs >= cutoff) continue;
      // transport.close() → onclose → map delete + per-session server release.
      try { entry.transport.close(); } catch {
        const sid = entry.transport.sessionId;
        if (sid) httpSessions.delete(sid);
        void Promise.resolve().then(() => entry.server.close()).catch(() => undefined);
      }
    }
  }

  // #621 Phase 3: enforce the sliding idle window CONTINUOUSLY, not only
  // lazily on the next initialize. The bounded session table previously only
  // reaped when a NEW client initialized, so idle/dead sessions could occupy
  // table slots between initializes; a 60s unref'd sweep keeps the table
  // honest (lastActivityMs stays the single sliding-expiry signal).
  const sessionReaperTimer = setInterval(reapIdleHttpSessions, 60_000);
  // Never hold the process open just for the reaper — Render spin-down must
  // stay possible; the timer dies with the event loop.

  // #2710 watchdog increment (#2673 remedy pt.2): >10min without ANY sweep
  // completion (scheduled or manual) is the #2665 live-but-empty class
  // signature — alarm on the RISING EDGE only, re-arm on the next completion.
  // Anti-false-clear: a one-off manual sweep re-stamps the completion clock
  // and buys exactly one staleness window of silence; it cannot permanently
  // silence this alarm. The alarm is also mirrored into the durable health
  // history (__watchdog__ rows) so post-mortems survive restarts.
  const healthWatchdogBootedAtMs = Date.now();
  let healthWatchdogAlarmActive = false;
  const healthWatchdogTimer = setInterval(() => {
    void (async () => {
      try {
        const { globalHealthCache } = await import("./health/snapshot.js");
        const view = deriveWatchdog(
          Date.now(),
          healthWatchdogBootedAtMs,
          globalHealthCache.getLastCompletedSweepMs(),
          globalHealthCache.getSweepCompletions(),
        );
        if (view.alarmDue && !healthWatchdogAlarmActive) {
          healthWatchdogAlarmActive = true;
          console.error(
            `[HealthWatchdog] no sweep completion in >10min (completions=${view.sweepCompletions}, lastCompletedSweepAt=${String(view.lastCompletedSweepAt)}) — live-but-empty class #2665: registry is stale, not verified-healthy`,
          );
          await recordWatchdogAlarm(view);
        } else if (!view.stale) {
          // Fresh completion landed — re-arm so the NEXT gap re-alarms.
          healthWatchdogAlarmActive = false;
        }
      } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
    })();
  }, 60_000);
  if (typeof healthWatchdogTimer.unref === "function") healthWatchdogTimer.unref();

  /** True when the parsed JSON-RPC body is an `initialize` request (or batch containing one). */
  function isMcpInitializeRequest(body: unknown): boolean {
    if (!body) return false;
    if (Array.isArray(body)) return body.some((m) => m && typeof m === "object" && (m as { method?: unknown }).method === "initialize");
    return typeof body === "object" && (body as { method?: unknown }).method === "initialize";
  }

  const httpServer = createServer(async (req: IncomingMessage, res: ServerResponse) => {
    setRequestAcceptsGzip(/\bgzip\b/i.test(String(req.headers["accept-encoding"] ?? "")));
    const url = req.url ?? "/";
    let pathname = requestPath(req);
    // Stable named endpoint: `/mcp/<registered-name>` is an identity selector,
    // never a credential. Authentication still requires the registered slot's
    // registered Bearer credential, and that credential must resolve to this
    // exact record before its stored role can be applied.
    const namedMcp = /^\/mcp\/([^/]+)$/.exec(pathname);
    let namedMcpIdentity: string | undefined;
    let namedMcpRecord: ExternalClient | undefined;
    if (namedMcp) {
      let decodedName: string;
      try { decodedName = decodeURIComponent(namedMcp[1] ?? ""); }
      catch { writeJson(res, 400, { error: "Invalid agent identity name" }); return; }
      if (!isValidClientName(decodedName) || decodedName !== namedMcp[1]) {
        writeJson(res, 400, { error: "Invalid agent identity name" });
        return;
      }
      // Simple name-only auth (owner directive 2026-12-11): `/mcp/<name>` is
      // exactly equivalent to `/mcp?client=<name>` — the SAME session resolver
      // decides (unknown → 401, inactive → 401, privileged → 403, viewer/agent →
      // grant). This path only guarantees the name is a real durable row so a
      // typo is a clear 404 instead of a downstream transport error.
      const simpleName = isSimpleNameAuthEnabled() && !String(req.headers.authorization ?? "").trim();
      const simpleNameRow = simpleName ? resolveClientByName(decodedName).record : undefined;
      if (simpleName && !simpleNameRow) {
        writeJson(res, 404, { error: `No client named '${decodedName}' is registered — create it with POST /clients {name, role}`, code: "simple_auth_unknown_name" });
        return;
      }
      const identity = getStableClientByName(decodedName) ?? simpleNameRow;
      if (!identity) {
        writeJson(res, 404, { error: "Agent identity is not registered" });
        return;
      }
      namedMcpIdentity = decodedName;
      namedMcpRecord = identity;
      const incoming = new URL(url, `http://${req.headers.host || "localhost"}`);
      incoming.pathname = "/mcp";
      req.url = incoming.pathname + incoming.search;
      pathname = "/mcp";
    }
    const caller = resolveCaller(req);
    const role = caller.role;
    let client = caller.client;
    // `/mcp/<name>` + simple auth: the name IS the identity. A presented
    // credential must still belong to that exact record; with NO credential the
    // session resolver (resolveSlotSession) decides — unknown → 401, inactive →
    // 401, privileged → 403, viewer/agent → grant.
    const nameOnlyNamedPath = Boolean(namedMcpIdentity) && !String(req.headers.authorization ?? "").trim() && isSimpleNameAuthEnabled();
    if (namedMcpIdentity && !nameOnlyNamedPath && client?.id !== namedMcpRecord?.id) {
      writeJson(res, role ? 403 : 401, {
        error: "Use the credential issued for this exact registered agent identity",
        code: "agent_identity_mismatch",
      });
      return;
    }
    let tenantId = caller.tenantId;
    const isGlobalAdmin = caller.isGlobalAdmin;

    // বাংলা মন্তব্য (#1135 ফেজ ২): TOTP step-up — হেডারে বৈধ ৬-ডিজিট কোড এলে
    // এখনই grant জারি (verify + replay-guard); একই রিকোয়েস্টের পরবর্তী
    // privileged tool-কল এই grant-ই কভার করে। অবৈধ কোড = নীরব-অগ্রাহ্য নয়,
    // grant নেই — capabilityDenial পরে fail-closed deny করবে।
    // Audit fix 2026-12-07: env admin key (MCP_ADMIN_KEY) holder-এরও step-up
    // principal দরকার — নাহলে admin-only route-গুলোর নতুন gate কখনো পাসই করত না।
    // Owner directive 2026-12-11: an operator who holds ONLY the admin TOTP
    // secret (no MCP_ADMIN_KEY in the deployment) must still be able to
    // provision the registry — otherwise "name + role is enough" has no door to
    // create the names through. `x-mcp-totp` already grants admin in
    // slot-verification.viewerFallback; here the SAME code is accepted as a
    // step-up grant for the `env-admin-key` principal (verification + replay
    // guard + expiry are unchanged — an invalid code grants nothing).
    const presentedStepUp = String(req.headers["x-mcp-step-up"] ?? "").trim();
    const presentedTotp = String(req.headers["x-mcp-totp"] ?? "").trim();
    let stepUpPrincipal = client?.id ?? (isGlobalAdmin ? "env-admin-key" : undefined);
    if (!stepUpPrincipal && presentedTotp) {
      const totpPrincipal = "env-admin-key";
      const verdict = verifyStepUpCode(totpPrincipal, presentedTotp);
      if (verdict.ok) stepUpPrincipal = totpPrincipal;
    }
    if (stepUpPrincipal && presentedStepUp) void verifyStepUpCode(stepUpPrincipal, presentedStepUp);
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Referrer-Policy", "no-referrer");

    // Wave 5.3 Phase B: Personal MCP Gateway `<slug>.mcp.supremeai.ai` cross-verification gate
    const effectiveHost = String(req.headers["x-forwarded-host"] ?? req.headers.host ?? "");
    const hasExplicitAuth = Boolean(
      (req.headers.authorization ?? "").trim() ||
        (req.headers["x-tenant-admin-token"] ?? "").toString().trim(),
    );
    const slugCheck = verifyVanitySubdomainAccess({
      hostHeader: effectiveHost,
      callerTenantId: tenantId,
      isGlobalAdmin,
      hasExplicitAuth,
    });
    if (!slugCheck.allowed) {
      writeJson(res, slugCheck.statusCode ?? 403, { error: slugCheck.error });
      return;
    }
    if (slugCheck.isVanitySubdomain && slugCheck.resolvedTenantId && !isGlobalAdmin) {
      tenantId = slugCheck.resolvedTenantId;
    }

    // F-06: CORS allowlist for studio + MCP Apps origins
    const ALLOWED_ORIGINS = new Set([
      "https://supremeai-studio.pages.dev",
      "https://supremeai-studio.paykaribazaronline.workers.dev",
      "http://localhost:5173",
      "http://localhost:3000",
    ]);
    const origin = req.headers.origin;
    if (origin && ALLOWED_ORIGINS.has(origin)) {
      res.setHeader("Access-Control-Allow-Origin", origin);
      res.setHeader("Vary", "Origin");
      res.setHeader("Access-Control-Allow-Credentials", "true");
    }
    if (req.method === "OPTIONS") {
      res.setHeader("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS");
      res.setHeader("Access-Control-Allow-Headers", "Content-Type, Authorization, Mcp-Session-Id, X-MCP-Slot-Token, X-MCP-Step-Up, X-Tenant-Id, X-Tenant-Admin-Token");
      res.setHeader("Access-Control-Max-Age", "86400");
      res.writeHead(204);
      res.end();
      return;
    }

    // #48: `/agents/<slot>/sse|mcp` — the slot URL form from the issue. The
    // URL is an identity doorway ONLY: it normalizes to `?client=<slot>` and
    // authentication still requires the slot credential (slot-verification.ts
    // resolveSlotSession — URL alone never grants the slot's stored role).
    const agentsRoute = /^\/agents\/([^/]+)\/(sse|mcp)$/.exec(pathname);
    if (agentsRoute) {
      const slotName = agentsRoute[1] ?? "";
      if (!isValidClientName(slotName)) {
        writeJson(res, 400, { error: "Invalid slot name in /agents/<slot>/ path" });
        return;
      }
      req.url = `/${agentsRoute[2]}?client=${encodeURIComponent(slotName)}`;
      pathname = `/${agentsRoute[2]}`;
    }

    // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    // বাংলা মন্তব্য: অথেনটিকেশন ও অ্যাক্সেস কন্ট্রোল পলিসি (MCP Auth Architecture)
    // ১. /mcp এন্ডপয়েন্ট: Claude Web (claude.ai), v0, Cursor বা যেকোনো পাবলিক এআই ক্লায়েন্টের 
    //    জন্য ওপেন রাখা হয়েছে (role = 'viewer' বা টোকেন দিলে সেই অনুযায়ী 'admin'/'agent')। 
    //    Claude Web যেহেতু ক���স্টম হেডার পাঠাতে পারে না, তাই এটি কোনো OAuth ছাড়াই সহজে সংযুক্ত হতে পারবে।
    // ২. অ্যাডমিন রুটসমূহ (/approve, /approvals, /clients, /autonomy/kill): এগুলো জীবনঘাতী বা সংবেদনশীল 
    //    অপারেশন। এগুলো কঠোরভাবে শুধুমাত্র ভ্যালিড MCP_API_KEY বা MCP_ADMIN_KEY দ্বারা সুরক্ষিত।
    // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    // #698: admin-only routes must PREFIX-match consistently with the handlers
    // below, so suffix paths (/approvals/list, /autonomy/killswitch,
    // /approveXYZ, …) can never slip past the gate. The handlers themselves
    // re-check the caller role (defense in depth).
    const adminOnlyRoute = pathname.startsWith("/approve") || pathname.startsWith("/approvals") || pathname.startsWith("/clients") || pathname.startsWith("/agent-identities") || pathname.startsWith("/autonomy/kill") || pathname.startsWith("/tenants");

    // Browser 1-click approval links: an HMAC signature bound to the request id,
    // the decision and an expiry — never a permanent credential in the URL.
    // The signature is verified again at the /approve endpoint (defense in depth).
    let isSignedApprovalLink = false;
    if (pathname === "/approve") {
      try {
        const guardUrl = new URL(url, `http://${req.headers.host || "localhost"}`);
        const gid = guardUrl.searchParams.get("id") ?? "";
        const gDecision = guardUrl.searchParams.get("decision") || "APPROVED";
        isSignedApprovalLink = Boolean(gid) && verifyApprovalLink(gid, gDecision, guardUrl.searchParams.get("exp") ?? "", guardUrl.searchParams.get("sig") ?? "");
      } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
    }

    // Owner directive 2026-12-11: name-only auth is useless if `/clients` (the
    // only door that creates the names) answers 503 just because no env key is
    // set. A valid admin TOTP step-up (`x-mcp-step-up`) is an accepted
    // alternative credential for this gate — it is strictly stronger than a
    // bearer token, and every handler still enforces its own role check.
    const stepUpSatisfiesAdminGate = Boolean(presentedStepUp || presentedTotp) && isStepUpEnforced();
    if (env.nodeEnv === "production" && adminOnlyRoute && !env.mcpApiKey && !env.mcpAdminKey && !stepUpSatisfiesAdminGate) {
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "MCP_API_KEY is required in production (or send a current admin TOTP in 'x-mcp-step-up')" }));
      return;
    }

    // Tenant routes: глобальный админ ИЛИ tenant admin (по заголовкам x-tenant-*).
    const isTenantAdminByHeader = Boolean(
      req.headers["x-tenant-id"] && req.headers["x-tenant-admin-token"] &&
      verifyTenantAdminToken(String(req.headers["x-tenant-id"]), String(req.headers["x-tenant-admin-token"]))
    );
    // Registry management (`/clients`, `/agents/<id>` mutations) is the owner's
    // own provisioning surface: a verified admin TOTP step-up (checked right
    // below) is accepted as the credential when no bearer key is configured.
    const adminTierRoute = pathname.startsWith("/clients") || pathname.startsWith("/agent-identities");
    const canAccessProtectedRoute =
      role === "admin" ||
      (adminTierRoute && (isTenantAdminByHeader || isGlobalAdmin || stepUpSatisfiesAdminGate));

    // ── #1135 ফেজ ২ + audit fix 2026-12-07: privileged admin action-এ ২য় স্তর ──
    // admin/supremeadmin authority দিয়ে tenant তৈরি, kill-switch বা অ্যাপ্রুভাল
    // resolve করা মানে সর্বোচ্চ ক্ষমতা প্রয়োগ; token চুরি হলে সেটাই যথেষ্ট হওয়া
    // উচিত নয়। তাই env MCP_ADMIN_KEY (recovery lane) ছাড়া প্রতিটি admin-only
    // route-এ TOTP step-up grant বাধ্যতামূলক — `x-mcp-step-up` হেডারে বৈধ কোড
    // এলে উপরের verifyStepUpCode() ইতিমধ্যেই grant দিয়েছে (client.id বা
    // env-admin-key principal-এ)। Sign করা approval-link নিজেই এক-বারের
    // ক্রেডেনশিয়াল, তাই সেখানে লাগবে না।
    if (
      adminOnlyRoute &&
      !isSignedApprovalLink &&
      isStepUpEnforced() &&
      !(stepUpPrincipal && hasActiveStepUp(stepUpPrincipal))
    ) {
      recordSlotAudit({
        slotId: client?.id,
        credentialId: client?.id,
        role: role ?? undefined,
        operation: "admin",
        tool: pathname,
        outcome: "denied",
        reason: "step-up-grant-missing",
        clientIp: clientIpFor(req),
        tenantId,
      });
      res.writeHead(403, { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" });
      res.end(
        JSON.stringify({
          error:
            "Forbidden: this admin endpoint requires a valid TOTP step-up — send a current 6-digit code in the 'x-mcp-step-up' header (#1135).",
          code: "step_up_required",
        }),
      );
      return;
    }

    if (adminOnlyRoute && !canAccessProtectedRoute && !isSignedApprovalLink) {
      res.writeHead(role ? 403 : 401, { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" });
      res.end(JSON.stringify({ error: role ? "Forbidden: Admin role required for this endpoint" : "Unauthorized: Invalid or missing MCP Bearer token" }));
      return;
    }
    if (adminOnlyRoute && pathname.startsWith("/tenants") && role !== "admin") {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Forbidden: Tenants endpoints require global admin" }));
      return;
    }

    const routeCtx: RouteContext = {
      req, res, url, pathname, role, client, tenantId, isGlobalAdmin,
      resolveRole, serverFactory, healthWatchdogBootedAtMs,
    };
    if (await handleHealthLiveRoutes(routeCtx)) return;

    if (await handleCiAttestationRoutes(routeCtx)) return;

    if (await handleHealthOpsRoutes(routeCtx)) return;

    // Simple name-only auth (owner directive 2026-12-11): `GET /auth` publishes
    // the whole contract — which roles are token-free, how a 401 is fixed, and
    // the live list of names that work right now.
    if (await handleAuthGuideRoutes(routeCtx)) return;

    if (await handleClientRoutes(routeCtx)) return;

    if (await handleTenantRoutes(routeCtx)) return;

    if (await handleTaskRoutes(routeCtx)) return;

    // বাংলা মন্তব্য: /mcp-তে টোকেন ছাড়া সংযোগ public_viewer হিসেবে safe, public read-only capability পায়।
    // Support SSE transport for Web AI clients (like Claude Web or legacy MCP SSE)
    if (pathname === "/sse" && req.method === "GET") {
      // Bounded session table: each SSE session pins a transport + socket.
      // Without a cap, reconnect storms exhaust memory on small instances.
      // #109: cap through the validated env SSOT (0 = refuse all sessions).
      const maxSseSessions = env.runtime.maxSseSessions;
      if (sseSessions.size >= maxSseSessions) {
        writeJson(res, 503, { error: "Too many concurrent SSE sessions", activeSessions: sseSessions.size });
        return;
      }

      // #1767 + #2588: Dynamic Auto-Registration for No-Auth AI clients —
      // VENDOR-AGNOSTIC and shared with /mcp (see policy/auto-register.ts).
      // #48 Verified Slot Architecture: the URL alone is NEVER authentication.
      // A presented `?client=`/`/agents/<slot>/` identity adopts its stored
      // role ONLY when the request also presents a credential that verifies
      // live against the operational registry — otherwise the strict
      // `viewer` fallback applies (an observability record is still created
      // so the dashboard sees the connected AI).
      const session = await resolveSlotSession(req, { client, role, tenantId, protocol: "sse" });
      // Simple name-only auth denial (unknown / inactive / privileged-by-name):
      // refuse the stream up-front instead of silently serving a weaker identity.
      if (session.authDenial && writeNameAuthDenial(res, pathname, session.authDenial)) return;
      const effectiveClient = session.client;
      // #3297 auto-presence: SSE connect — interactive client সংযুক্ত হলো;
      // presence key লিখে রাখি (fire-and-forget)।
      void recordPresence({
        clientName: effectiveClient?.name ?? "sse-client",
        clientId: effectiveClient?.id ?? clientIpFor(req),
        protocol: "sse",
        tenantId,
      }).catch(() => undefined);

      const activeRole = session.role;
      const authenticated = session.authenticated;
      const accessMode = accessModeFor(activeRole, authenticated);
      const scopes = session.scopes.length > 0 ? session.scopes : defaultClientScopes(activeRole);
      const slotBinding = session.slotId && session.slotVerified ? { slotId: session.slotId, credentialId: session.credentialId } : undefined;
      const sseTransport = new SSEServerTransport("/messages", res);
      sseSessions.set(sseTransport.sessionId, sseTransport);
      if (effectiveClient) {
        sseClientMap.set(sseTransport.sessionId, effectiveClient);
      }
      if (slotBinding) {
        sseSlotMap.set(sseTransport.sessionId, slotBinding);
      }
      // P0 crash-loop fix: the MCP SDK forbids connecting one Protocol instance
      // to a second transport while another is live ("Already connected to a
      // transport"). Every session therefore gets its OWN McpServer via the
      // factory (full tool registration + RBAC wrapper included) — /sse and
      // /mcp alike (#2588). NEVER re-throw from the request handler: an
      // uncaught rejection here terminates the Node process.
      let sseServer: McpServer;
      try {
        sseServer = await serverFactory();
      } catch (err) {
        console.error("[MCP] SSE per-session server init failed:", err);
        sseSessions.delete(sseTransport.sessionId);
        sseClientMap.delete(sseTransport.sessionId);
        try { writeJson(res, 503, { error: "SSE session unavailable: server init failed" }); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
        return;
      }
      let dropped = false;
      const dropSession = () => {
        if (dropped) return;
        dropped = true;
        sseSessions.delete(sseTransport.sessionId);
        sseClientMap.delete(sseTransport.sessionId);
        sseSlotMap.delete(sseTransport.sessionId);
        try { sseTransport.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
        // Release the per-session server + transport.
        void Promise.resolve().then(() => sseServer.close()).catch(() => undefined);
      };
      // The SDK's onclose can miss abrupt TCP drops (client crash, proxy idle
      // timeout). The socket 'close' event is ground truth — clean up on either.
      res.once("close", dropSession);
      sseTransport.onclose = dropSession;
      try {
        // Audit fix 2026-12-07 (tenant isolation): আগে `authenticated && role === "admin"`
        // মানেই global-admin ধরা হতো — অর্থাৎ যেকোনো registry-admin client (যার
        // tenant_admin token ছাড়া authority থাকা উচিত নয়) সব tenant-এ ঢুকে পড়ত।
        // এখন global admin শুধুই env-key holder (resolveCaller-এ সিদ্ধান্ত, MCP_ADMIN_KEY);
        // registry admin = তার নিজের tenant-এর admin। tenantId "*" আর কখনো নীরবে দেওয়া হয় না।
        const effectiveGlobalAdmin = isGlobalAdmin;
        await RequestContextStore.run({ role: activeRole, accessMode, authenticated, tenantBound: Boolean(effectiveClient?.id), clientId: effectiveClient?.id, scopes, toolProfile: effectiveClient?.toolProfile, isGlobalAdmin: effectiveGlobalAdmin, tenantId: effectiveGlobalAdmin ? "*" : session.tenantId, slotId: session.slotId, slotVerified: session.slotVerified, credentialId: session.credentialId }, async () => {
          await sseServer.connect(sseTransport);
        });
      } catch (err) {
        console.error("[MCP] SSE session failed to establish:", err);
        dropSession();
        // NEVER re-throw from the request handler: an uncaught rejection here
        // terminates the Node process (that was the P0). The client sees a
        // dropped/failed SSE stream and can retry.
        try { writeJson(res, 503, { error: "SSE session could not be established" }); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
        return;
      }
      return;
    }


    if (pathname === "/messages" && req.method === "POST") {
      const parsedUrl = new URL(req.url ?? "/", `http://${req.headers.host || "localhost"}`);
      const sid = parsedUrl.searchParams.get("sessionId");
      const sseTransport = sid ? sseSessions.get(sid) : undefined;
      if (!sseTransport) {
        // #621 Phase 3: structured + recoverable (same contract as /mcp).
        writeJson(res, 404, { error: "Session not found", code: "session_not_found", recoverable: true, action: "reconnect-sse" });
        return;
      }
      // #48: slot-bound sessions are re-authorized LIVE on every message —
      // suspension, demotion and credential rotation terminate the in-flight
      // stream on the immediate-next check (execution cancellation).
      const slotBinding = sid ? sseSlotMap.get(sid) : undefined;
      let slotRole: UserRole | undefined;
      let slotScopes: string[] | undefined;
      if (slotBinding && sid) {
        const verdict = await assertSlotAuthorization(slotBinding.slotId, slotBinding.credentialId, { operation: "message" });
        if (!verdict.allowed) {
          const transport = sseSessions.get(sid);
          if (transport) { try { transport.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); } }
          sseSessions.delete(sid);
          sseClientMap.delete(sid);
          sseSlotMap.delete(sid);
          writeJson(res, 403, {
            error: `Forbidden: slot '${slotBinding.slotId}' authorization failed (${verdict.reason ?? "denied"}) — SSE session terminated (fail-closed, #48).`,
            code: "slot_authorization_failed",
          });
          return;
        }
        slotRole = verdict.role;
        slotScopes = verdict.scopes;
      }
      // Re-read live (#1767); Batch 3c: strict, so `??` can't resurrect a revoked client.
      const mappedClient = sid ? sseClientMap.get(sid) : undefined;
      const refreshedClient = mappedClient?.id ? getClient(mappedClient.id, { strict: true }) : client;
      // বাংলা মন্তব্য: fail-closed — guest রেকর্ড authentication নয়, শেষ fallback viewer (কখনো admin নয়)।
      const principal = resolveSessionPrincipal({ slotRole, slotVerified: Boolean(slotBinding), clientRole: refreshedClient?.role, bearerRole: role, isEnvGlobalAdmin: isGlobalAdmin });
      const activeRole = principal.role;
      const authenticated = principal.authenticated;
      const accessMode = accessModeFor(activeRole, authenticated);
      const scopes = slotScopes ?? refreshedClient?.scopes ?? defaultClientScopes(activeRole);
      const effectiveGlobalAdmin = principal.isGlobalAdmin;
      await RequestContextStore.run({ role: activeRole, accessMode, authenticated, tenantBound: Boolean(refreshedClient?.id || slotBinding), clientId: refreshedClient?.id ?? slotBinding?.slotId, scopes, toolProfile: refreshedClient?.toolProfile, isGlobalAdmin: effectiveGlobalAdmin, tenantId: effectiveGlobalAdmin ? "*" : tenantId, slotId: slotBinding?.slotId, slotVerified: Boolean(slotBinding), credentialId: slotBinding?.credentialId }, async () => {
        await sseTransport.handlePostMessage(req, res);
      });
      return;
    }

    if (pathname === "/mcp") {
      // Per-IP rate limit (#695): sliding window, 429 + Retry-After when exceeded.
      const rate = consumeMcpRateLimit(clientIpFor(req));
      if (!rate.allowed) {
        writeJson(
          res,
          429,
          { error: "Rate limit exceeded for /mcp", retryAfterMs: rate.retryAfterMs },
          { "Retry-After": String(Math.ceil(rate.retryAfterMs / 1000)) }
        );
        return;
      }
      if (!["GET", "POST", "DELETE"].includes(req.method ?? "")) {
        writeJson(res, 405, { error: "Method not allowed" }, { Allow: "GET, POST, DELETE" });
        return;
      }
      const contentLength = Number(req.headers["content-length"] ?? 0);
      if (Number.isFinite(contentLength) && contentLength > MAX_REQUEST_BYTES) {
        writeJson(res, 413, { error: "MCP request exceeds the maximum size" });
        return;
      }
      // বাংলা মন্তব্য: ক্রেডেনশিয়াল ছাড়া caller কখনো admin নয় — fail-closed viewer।
      const activeRole = role ?? SESSION_FALLBACK_ROLE;
      const authenticated = role !== null;
      const accessMode = accessModeFor(activeRole, authenticated);
      const scopes = client ? effectiveClientScopes(client) : defaultClientScopes(activeRole);
      const requiredRole = accessMode === "admin" ? "admin" : accessMode === "agent" ? "agent" : "viewer";
      if (!roleAllows(activeRole, requiredRole)) {
        writeJson(res, 403, { error: "Forbidden: client role cannot access MCP tools", code: "protected_capability" });
        return;
      }

      // Accept header compatibility (allow generic web fetchers that omit Accept)
      if (!req.headers["accept"] || req.headers["accept"] === "*/*") {
        req.headers["accept"] = "application/json, text/event-stream";
      }

      // ── Per-session stateful routing (#2588) ────────────────────────────────
      // The OLD code forced every client through ONE boot-time global transport
      // (auto-injecting the shared session id into headerless requests and
      // poking `(transport as any)._webStandardTransport._initialized` on
      // re-initialize). Once any client closed its session the shared transport
      // went `_closed` and EVERY new client got `404 -32001 Session not found`
      // forever — the live Gemini Spark failure. Canonical stateful pattern:
      // existing requests route by Mcp-Session-Id header; only a fresh
      // `initialize` (no header) mints a NEW per-session transport + server.
      let body = "";
      // বাংলা মন্তব্য: Buffer-chunk সরাসরি toString() করলে chunk-সীমায় ভাঙা বহু-বাইট UTF-8 অক্ষর (বাংলা) U+FFFD হয়ে যায় — setEncoding Node-এর StringDecoder দিয়ে অক্ষর জোড়া লাগায়
      req.setEncoding("utf8");
      req.on("data", (chunk) => { body += chunk.toString(); });
      req.on("end", async () => {
        let parsedBody: any;
        try {
          if (body) parsedBody = JSON.parse(body);
        } catch (err) { console.error(err instanceof Error ? err.name : "error"); }

        // ── Anonymous-mutation plane bound (#2363 Option A) ──
        // Per-(caller IP, tool) hourly window on the 4 mutation tools.
        // 429 + Retry-After at the HTTP layer; read plane and malformed
        // bodies fail open into the downstream RBAC/limits untouched.
        const mutationGate = mutationToolGateError(parsedBody, clientIpFor(req));
        if (mutationGate) {
          writeJson(
            res,
            429,
            { error: `Rate limit exceeded for mutation tool '${mutationGate.tool}'`, tool: mutationGate.tool, retryAfterMs: mutationGate.retryAfterMs },
            { "Retry-After": String(Math.ceil(mutationGate.retryAfterMs / 1000)) }
          );
          return;
        }

        const sessionIdHeader = typeof req.headers["mcp-session-id"] === "string"
          ? (req.headers["mcp-session-id"] as string)
          : undefined;

        // ── Existing session: route by header, refresh role LIVE from the ──
        // registry (admin role changes apply instantly, like /messages #1767).
        // #48: slot-bound sessions additionally re-authorize live on EVERY
        // request — suspension/demotion/rotation fail closed immediately.
        if (sessionIdHeader) {
          const entry = httpSessions.get(sessionIdHeader);
          if (!entry) {
            // #621 Phase 3: session loss is EXPECTED after redeploys/spin-downs
            // (the session table is in-memory by design). Structured, recoverable
            // error so automated agents self-heal with a fresh initialize instead
            // of treating -32001 as fatal.
            writeJson(res, 404, { jsonrpc: "2.0", error: { code: -32001, message: "Session not found. Send a new initialize request to establish a session.", data: { code: "session_not_found", recoverable: true, action: "send-initialize" } }, id: null });
            return;
          }
          entry.lastActivityMs = Date.now();
          let slotRole: UserRole | undefined;
          let slotScopes: string[] | undefined;
          if (entry.slot) {
            const verdict = await assertSlotAuthorization(entry.slot.slotId, entry.slot.credentialId, { operation: "message" });
            if (!verdict.allowed) {
              const sessionError = {
                jsonrpc: "2.0" as const,
                error: {
                  code: -32001,
                  message: `Slot '${entry.slot.slotId}' authorization failed (${verdict.reason ?? "denied"}) — session terminated (fail-closed, #48). Send a new initialize request.`,
                  data: { code: "slot_authorization_failed", reason: verdict.reason ?? "denied" },
                },
                id: null,
              };
              try { entry.transport.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
              httpSessions.delete(sessionIdHeader);
              writeJson(res, 403, sessionError);
              return;
            }
            slotRole = verdict.role;
            slotScopes = verdict.scopes;
          }
          const refreshedClient = entry.client?.id ? getClient(entry.client.id, { strict: true }) : undefined;  // Batch 3c: strict, no revocation resurrection
          // #3297 auto-presence: প্রতিটি সেশন-রিকোয়েস্টই interactive client-এর
          // liveness প্রমাণ — sliding-TTL presence রিফ্রেশ (fire-and-forget,
          // presence কখনোই মূল পাথ ভাঙবে না)।
          void recordPresence({
            clientName: refreshedClient?.name ?? entry.client?.name ?? "mcp-session",
            clientId: refreshedClient?.id ?? entry.client?.id ?? sessionIdHeader,
            protocol: "streamable-http",
            tenantId,
          }).catch(() => undefined);
          // বাংলা মন্তব্য: initialize-এর মতোই follow-up-এও guest রেকর্ড authentication নয়।
          const principal = resolveSessionPrincipal({ slotRole, slotVerified: Boolean(entry.slot), clientRole: refreshedClient?.role, bearerRole: role, isEnvGlobalAdmin: isGlobalAdmin });
          const sessionRole = principal.role;
          const sessionAuthenticated = principal.authenticated;
          const sessionAccessMode = accessModeFor(sessionRole, sessionAuthenticated);
          const sessionScopes = slotScopes ?? (refreshedClient ? effectiveClientScopes(refreshedClient) : defaultClientScopes(sessionRole));
          const effectiveGlobalAdmin = principal.isGlobalAdmin;
          await RequestContextStore.run({ role: sessionRole, accessMode: sessionAccessMode, authenticated: sessionAuthenticated, tenantBound: Boolean(refreshedClient?.id || entry.slot), clientId: refreshedClient?.id ?? entry.slot?.slotId, scopes: sessionScopes, toolProfile: refreshedClient?.toolProfile, isGlobalAdmin: effectiveGlobalAdmin, tenantId: effectiveGlobalAdmin ? "*" : tenantId, slotId: entry.slot?.slotId, slotVerified: Boolean(entry.slot), credentialId: entry.slot?.credentialId }, async () => {
            await entry.transport.handleRequest(req, res, parsedBody);
          });
          return;
        }

        // ── No session header: only a fresh `initialize` may create one. ──
        if (!isMcpInitializeRequest(parsedBody)) {
          writeJson(res, 400, { jsonrpc: "2.0", error: { code: -32000, message: `Bad Request: Mcp-Session-Id header missing. ${req.method === "GET" ? "The GET method requires an active session." : "Send an initialize request first."}` }, id: null });
          return;
        }

        // Bounded session table (mirror of the SSE cap) + idle reaping.
        reapIdleHttpSessions();
        const maxHttpSessions = env.runtime.maxHttpSessions;
        if (httpSessions.size >= maxHttpSessions) {
          // #1886: pressure-eviction admission. Under sustained short-lived
          // client churn (cron fleet reconnecting per dispatch, tokenless AI
          // crawlers) the reaper's 1 h idle TTL cannot free slots fast enough
          // and the full table refuses EVERY fresh initialize — a steady-state
          // fleet-door lockout (live incident 2026-10-28, /mcp 503
          // activeSessions:100 while /sse stayed open). Admit by evicting the
          // single least-recently-active occupant IF it has been idle ≥
          // sessionAdmissionIdleFloorMs; the victim gets the table's existing
          // structured recovery path (404/-32001 send-initialize, same as
          // redeploys/spin-downs), so no new client-visible failure mode.
          // floor=0 keeps the historical refuse-only behavior.
          const evictId = pickPressureEvictionSessionId(
            Array.from(httpSessions.entries(), ([sessionId, e]) => ({ sessionId, lastActivityMs: e.lastActivityMs })),
            Date.now(),
            env.runtime.sessionAdmissionIdleFloorMs,
          );
          if (evictId !== null) {
            const victim = httpSessions.get(evictId);
            if (victim) {
              // Same release mechanics as reapIdleHttpSessions(): transport
              // close fires onclose → map delete + per-session server close;
              // the catch branch releases manually if onclose never fires.
              try { victim.transport.close(); } catch {
                httpSessions.delete(evictId);
                void Promise.resolve().then(() => victim.server.close()).catch(() => undefined);
              }
            }
          }
          if (httpSessions.size >= maxHttpSessions) {
            writeJson(res, 503, { jsonrpc: "2.0", error: { code: -32000, message: "Too many concurrent MCP sessions", activeSessions: httpSessions.size }, id: null });
            return;
          }
        }

        // Zero-manual-registration hook (#2588): a tokenless client — Gemini
        // Spark, xAI Grok, ANY AI — is auto-registered in the database on its
        // very first handshake, with protocol, client id, IP and timestamps.
        // #48 Verified Slot Architecture + owner directive 2026-12-11: a
        // `?client=<slot>` / `/agents/<slot>/` URL adopts the registry role when
        // a credential verifies live, OR (simple auth) when the DB row is ACTIVE
        // and viewer/agent. Unknown / inactive / privileged-by-name → 401/403.
        // `/mcp/<name>` with simple auth → the shared `?client=` resolver decides
        // (one rule, never two drifting paths). Runs AFTER the /agents/ URL
        // normalization, which owns `req.url` for that door.
        if (namedMcpIdentity && isSimpleNameAuthEnabled() && !String(req.headers.authorization ?? "").trim()) {
          const namedUrl = new URL(req.url ?? "/mcp", `http://${req.headers.host || "localhost"}`);
          if (!namedUrl.searchParams.get("client")) namedUrl.searchParams.set("client", namedMcpIdentity);
          req.url = namedUrl.pathname + namedUrl.search;
        }
        const session = await resolveSlotSession(req, { client, role, tenantId, protocol: "streamable-http" });
        if (session.authDenial && writeNameAuthDenial(res, pathname, session.authDenial)) return;
        // The identity check is unchanged and now also holds for simple auth:
        // both this path and the session resolve the SAME durable row, so a
        // name-only grant satisfies it; any mismatch (a credential for another
        // identity) still fails closed.
        if (namedMcpIdentity) {
          const expectedId = namedMcpRecord?.id;
          if (!session.slotVerified || session.slotId !== expectedId) {
            writeJson(res, role ? 403 : 401, { error: "The credential must authenticate the exact registered agent identity", code: "agent_identity_mismatch" });
            return;
          }
        }
        const effectiveClient = session.client;
        // #3297 auto-presence: নতুন initialize handshake-ই interactive client-এর
        // প্রথম সংযোগ-সংকেত — clientInfo.name (MCP spec) বা auto-registered
        // guest label থেকে identity, Redis-এ 300s sliding TTL।
        void recordPresence({
          clientName:
            extractClientInfoName(parsedBody) ??
            effectiveClient?.name ??
            "unknown-mcp-client",
          clientId: effectiveClient?.id ?? clientIpFor(req),
          protocol: "streamable-http",
          tenantId,
        }).catch(() => undefined);
        const initRole = session.role;
        const initAuthenticated = session.authenticated;
        const initAccessMode = accessModeFor(initRole, initAuthenticated);
        const initScopes = session.scopes.length > 0 ? session.scopes : defaultClientScopes(initRole);
        const slotBinding = session.slotId && session.slotVerified ? { slotId: session.slotId, credentialId: session.credentialId } : undefined;

        const httpTransport = new StreamableHTTPServerTransport({
          sessionIdGenerator: () => randomUUID(),
        });
        let sessionServer: McpServer;
        try {
          sessionServer = await serverFactory();
        } catch (err) {
          console.error("[MCP] /mcp per-session server init failed:", err);
          try { httpTransport.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
          try { writeJson(res, 503, { jsonrpc: "2.0", error: { code: -32000, message: "MCP session unavailable: server init failed" }, id: null }); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
          return;
        }
        let dropped = false;
        const dropSession = () => {
          if (dropped) return;
          dropped = true;
          const sid = httpTransport.sessionId;
          if (sid) httpSessions.delete(sid);
          void Promise.resolve().then(() => sessionServer.close()).catch(() => undefined);
        };
        // SDK close (DELETE termination, protocol error) is the lifecycle hook.
        httpTransport.onclose = dropSession;
        try {
          await sessionServer.connect(httpTransport);
        } catch (err) {
          console.error("[MCP] /mcp session connect failed:", err);
          dropSession();
          try { writeJson(res, 503, { jsonrpc: "2.0", error: { code: -32000, message: "MCP session could not be established" }, id: null }); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
          return;
        }
        // Audit fix 2026-12-07: effectiveGlobalAdmin-এর পুরোনো `|| (initAuthenticated && initRole === "admin")`
        // শাখা সরানো হয়েছে — shared setUp/POST path-এর নিজস্ব (আরও কঠোর) principal নিয়মে।
        // registry-admin কখনো tenant_id="*" পাবে না (tenant isolation)।
        const effectiveGlobalAdmin = isGlobalAdmin;
        await RequestContextStore.run({ role: initRole, accessMode: initAccessMode, authenticated: initAuthenticated, tenantBound: Boolean(effectiveClient?.id), clientId: effectiveClient?.id, scopes: initScopes, toolProfile: effectiveClient?.toolProfile, isGlobalAdmin: effectiveGlobalAdmin, tenantId: effectiveGlobalAdmin ? "*" : session.tenantId, slotId: session.slotId, slotVerified: session.slotVerified, credentialId: session.credentialId }, async () => {
          await httpTransport.handleRequest(req, res, parsedBody);
        });
        // The SDK assigns the session id DURING the initialize handshake; only
        // register the entry if the handshake actually established one (and
        // did not already tear the session down).
        if (httpTransport.sessionId && !dropped) {
          httpSessions.set(httpTransport.sessionId, { transport: httpTransport, server: sessionServer, client: effectiveClient, lastActivityMs: Date.now(), slot: slotBinding });
        }
      });
      return;
    }

    if (await handleGeminiRoutes(routeCtx)) return;

    if (await handleAdminRoutes(routeCtx)) return;

    res.writeHead(404);
    res.end("Not found");
  });

  // #2588: no boot-time global transport/server connection anymore — every
  // /sse and /mcp session connects its OWN fresh McpServer instance (see the
  // session tables above). This was the root cause of the shared-transport
  // `404 -32001 Session not found` lockout.

  httpServer.listen(env.port, () => {
    console.error(`[MCP] SupremeAI Control Tower → http://localhost:${env.port}/mcp`);
    console.error(`[MCP] Health → http://localhost:${env.port}/health`);
  });
}

export { startHttpServer };
