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
import { env, SERVER_NAME, SERVER_VERSION } from "./lib/env.js";
import {
  mcpRateBuckets,
  toolIdentityRateBuckets,
  mcpRateLimitConfig,
  consumeSlidingWindow,
  consumeMcpRateLimit,
  toolRateLimitIdentity,
  consumeToolRateLimit,
  toolPayloadError,
  ToolExecutionTimeoutError,
  truncateToolResult,
} from "./lib/mcp_rate_limit.js";
import { registerAllTools } from "./tools/index.js";
import { registerTowerCatalogTools, towerToolCatalog } from "./tools/tower.catalog.js";
import { RequestContextStore, type UserRole } from "./policy/auth.context.js";
import { getServiceDescriptors } from "./service-circles.js";
import { nowTimestamp, timestampDetails, withTimestamp } from "./lib/timestamps.js";
import { approveClient, changeClientProfile, changeClientProvider, changeClientRole, countClientsByTenant, defaultClientScopes, getClient, initClientRegistry, listClients, registerClient, resolveClient, revokeClient, rotateClient, roleAllows, scopeAllows, type ExternalClient } from "./policy/client-registry.js";
import { extractClientInfoName, recordPresence, listWorkforce, registerIoredis } from "./registry/mcp_presence.js";
import { createBuiltinManifest } from "./registry/mcp.contracts.js";
import { stepUpBootReport } from "./policy/step_up.js";
import { logRegistrySource, simpleAuthBootReport } from "./lib/simple_name_auth.js";
import { autoRegisterGuestClient, clientIpFor, isValidClientName } from "./policy/auto-register.js";
import { executeGeminiFunctionCall, geminiAdapterInfo, listGeminiTools } from "./adapters/gemini/gemini.adapter.js";
import { accessModeFor, publicAccessManifest, isPublicSafeResource, toolAccessErrorAsync } from "./policy/mcp-access.js";
import {
  assertSlotAuthorization,
  resolveSlotSession,
} from "./policy/slot-verification.js";
import { attachDiscoveryFilter, isValidToolProfile } from "./policy/tool-visibility.js";
import { verifyApprovalLink } from "./policy/approvals/signing.js";
import { hasWebhookSignature } from "./lib/webhook_signature.js";
import { registerFederatedCiWatcher } from "./events/federated_ci_watcher.js";
import { registerCommandRouter } from "./events/command_router.js";
import { startIssueLifecycleWatchdog } from "./lib/issue_lifecycle.js";
import { startStaleHoldWatchdog } from "./lib/stale_hold_release.js";
import { validateRuntimeKnobs } from "./lib/env.js";
import { pullSecretsIntoProcessEnv } from "./adapters/infisical/index.js";
import { MemorySubAdapter } from "./adapters/memory/index.js";
import {
  activateTenant,
  createTenant,
  getTenant,
  listTenants,
  rotateTenantAdminToken,
  suspendTenant,
  updateTenant,
  verifyTenantAdminToken,
} from "./tenancy/tenant.registry.js";
// #2596: সেন্ট্রাল টাস্ক কিউ — GitHub rate-limit ও ghost-state নির্মূলের লিজ-স্টেট মেশিন।
import {
  claimTask,
  completeTask,
  ensureFreshSync,
  heartbeatTask,
  initTaskRegistry,
  listTasks,
  refreshFromGitHub,
  taskQueueStatus,
  isGithubLocked,
} from "./tasks/task-registry.js";

import { startHttpServer } from "./http_server.js";
// বাংলা (২০২৬-১২-৩০): http/common.ts-এর সাথে সমতুল্য (2MB) — dispatch payload
// cap-এর tiered redesign-এর অংশ; বড় payload tool-স্তরে HITL পায়, এখানে নয়।
const MAX_REQUEST_BYTES = 2_097_152;
const MCP_MANIFEST_URI = "control-tower://server/manifest";


// ── Per-IP rate limiting on /mcp (#695) ──────────────────────────────────────
// In-memory sliding window: MCP_RATE_LIMIT_MAX requests per client IP per
// MCP_RATE_LIMIT_WINDOW_MS (defaults: 60 requests / 60 000 ms). Exceeding the
// budget returns 429 with a Retry-After header.
async function createMcpServer(memoryAdapter?: MemorySubAdapter): Promise<McpServer> {
  const server = new McpServer({
    name: SERVER_NAME,
    version: SERVER_VERSION,
    title: "SupremeAI Control Tower",
    description: "MCP control tower for SupremeAI services, bridge, and federation.",
  });

  // Sanitize tool names: replace dots '.' with underscores '_' so that tool names
  // strictly satisfy Anthropic / Cline / Antigravity regex ^[a-zA-Z0-9_-]{1,64}$
  // AND (#695) wrap EVERY tool handler in the central default-deny RBAC gate:
  // no tool callback executes without passing the role/capability check.
  // AND (#686) the SAME wrapper also enforces the per-(identity,tool) rate
  // limit, input payload validation, the hard execution timeout and output
  // truncation — one choke point, no competing wrappers.
  const originalTool = server.tool.bind(server);
  const originalRegisterTool = (server as any).registerTool.bind(server);
  // ONE governed-handler factory shared by BOTH registration surfaces: legacy
  // server.tool(...) and the SDK-blessed registerTool(...) (#2423 option A —
  // outputSchema/structuredContent tools). Routing both through this single
  // factory keeps "one choke point, no competing wrappers" literally true
  // across the registerTool migration: RBAC, rate limiting, payload
  // validation, execution timeout and output truncation apply identically to
  // every handler regardless of which registration API declared it.
  // #735 Action-safe gate: every governed result carries metadata.action_safe —
  // true only when the result did not error AND (if it carries an isError flag)
  // isError is false. Read-only tools that succeed are safe to act on; errored,
  // denied, rate-limited, timed-out or partial results are not.
  const actionSafeGate = <T>(value: T): T => {
    if (value === null || typeof value !== "object") return value;
    const rec = value as Record<string, unknown>;
    const isError = rec.isError === true;
    rec.metadata = { ...(rec.metadata as Record<string, unknown> || {}), action_safe: !isError };
    return rec as T;
  };

  const governedHandler = (
    sanitizedName: string,
    originalHandler: (toolArgs: unknown, extra: unknown) => unknown,
  ) => {
    return async (toolArgs: unknown, extra: unknown) => {
      // 1) Central default-deny RBAC gate (#695) + LIVE slot re-authorization
      // (#48): credential-bound sessions are re-checked against the
      // operational registry on every call — suspension, demotion, rotation
      // and store outages all fail CLOSED on the immediate-next check.
      const denial = await toolAccessErrorAsync(sanitizedName);
      if (denial) {
        return actionSafeGate({ isError: true, content: [{ type: "text", text: denial }] });
      }

      // 2) Per-(identity, tool) rate limit (#686 item 4).
      // Pure in-memory read-only discovery tools (tower_catalog, tower_describe) are exempt so
      // agents can enumerate/describe all ~220 tools without tripping per-tool caps.
      if (sanitizedName !== "tower_catalog" && sanitizedName !== "tower_describe") {
        const toolRate = consumeToolRateLimit(sanitizedName);
        if (!toolRate.allowed) {
          return actionSafeGate({
            isError: true,
            content: [{
              type: "text",
              text: `Rate limit exceeded for tool '${sanitizedName}' (max ${env.runtime.toolRateLimitMax} per ${env.runtime.toolRateLimitWindowMs}ms per identity). Retry in ~${Math.ceil(toolRate.retryAfterMs / 1000)}s.`,
            }],
            metadata: { rateLimited: true, tool: sanitizedName, retryAfterMs: toolRate.retryAfterMs },
          });
        }
      }

      // 3) Input payload validation + strict size cap (#686 item 1).
      const payloadError = toolPayloadError(sanitizedName, toolArgs);
      if (payloadError) {
        return actionSafeGate({ isError: true, content: [{ type: "text", text: payloadError }] });
      }

      // 4) Hard execution timeout (#686 item 3). The handler promise cannot
      // be cancelled, but the caller is released with a structured isError
      // denial as soon as the budget is spent.
      const timeoutBudgetMs = env.runtime.toolTimeoutMs;
      let timeoutTimer: ReturnType<typeof setTimeout> | undefined;
      let result: unknown;
      try {
        result = await Promise.race([
          Promise.resolve(originalHandler(toolArgs, extra)),
          new Promise<never>((_resolve, reject) => {
            timeoutTimer = setTimeout(
              () => reject(new ToolExecutionTimeoutError(sanitizedName, timeoutBudgetMs)),
              timeoutBudgetMs,
            );
            if (typeof timeoutTimer === "object" && timeoutTimer !== null && typeof (timeoutTimer as { unref?: () => void }).unref === "function") {
              (timeoutTimer as { unref: () => void }).unref();
            }
          }),
        ]);
      } catch (error) {
        if (error instanceof ToolExecutionTimeoutError) {
          return actionSafeGate({
            isError: true,
            content: [{
              type: "text",
              text: `${error.message} (MCP_TOOL_TIMEOUT_MS). The call was aborted at the governance layer.`,
            }],
            metadata: { timedOut: true, tool: sanitizedName, timeoutMs: timeoutBudgetMs },
          });
        }
        throw error; // non-timeout failures keep the SDK's normal error path
      } finally {
        if (timeoutTimer !== undefined) clearTimeout(timeoutTimer);
      }

      // 5) Output truncation (#686 item 2).
      return actionSafeGate(truncateToolResult(sanitizedName, result));
    };
  };
  (server as any).tool = (name: string, ...args: any[]) => {
    const sanitizedName = typeof name === "string" ? name.replace(/\./g, "_") : name;
    let handlerIndex = -1;
    for (let i = args.length - 1; i >= 0; i--) {
      if (typeof args[i] === "function") { handlerIndex = i; break; }
    }
    if (handlerIndex >= 0) {
      const wrappedArgs = args.slice();
      const governed = governedHandler(
        sanitizedName,
        args[handlerIndex] as (toolArgs: unknown, extra: unknown) => unknown,
      );
      wrappedArgs[handlerIndex] = governed;

      // Progressive disclosure (tower.catalog/describe/invoke): record the
      // descriptor and the GOVERNED handler from this exact interception
      // point, so the catalog can never describe a contract the call path
      // does not enforce. See src/tools/tower.catalog.ts.
      const schemaArgs = args
        .slice(0, handlerIndex)
        .filter((value: unknown) => value && typeof value === "object");
      const annotationKeys = ["readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"];
      let shape: unknown;
      let annotations: Record<string, unknown> | undefined;
      for (const candidate of schemaArgs as Array<Record<string, unknown>>) {
        if (annotationKeys.some((key) => key in candidate)) {
          annotations = candidate;
        } else if (shape === undefined) {
          shape = candidate;
        }
      }
      towerToolCatalog.record(
        {
          name: sanitizedName,
          description: typeof args[0] === "string" ? args[0] : "",
          ...(shape !== undefined ? { shape } : {}),
          ...(annotations !== undefined ? { annotations } : {}),
        },
        governed as (toolArgs: unknown, extra: unknown) => unknown,
      );

      args = wrappedArgs;
    }
    return (originalTool as any)(sanitizedName, ...args);
  };
  // #2423 option A: registerTool is the SDK's blessed surface for tools that
  // declare outputSchema / emit structuredContent (server.tool is deprecated
  // SDK-side and cannot carry outputSchema). Patch it with the SAME name
  // sanitization and route callbacks through governedHandler so structured-
  // output tools keep the exact central governance sequence above.
  (server as any).registerTool = (name: string, config: any, cb: any) => {
    const sanitizedName = typeof name === "string" ? name.replace(/\./g, "_") : name;
    const governed = typeof cb === "function"
      ? governedHandler(sanitizedName, cb as (toolArgs: unknown, extra: unknown) => unknown)
      : cb;
    if (typeof cb === "function") {
      towerToolCatalog.record(
        {
          name: sanitizedName,
          description: typeof config?.description === "string" ? config.description : "",
          ...(config?.inputSchema !== undefined ? { shape: config.inputSchema } : {}),
          ...(config?.outputSchema !== undefined ? { outputSchema: config.outputSchema } : {}),
          ...(config?.annotations !== undefined ? { annotations: config.annotations } : {}),
        },
        governed as (toolArgs: unknown, extra: unknown) => unknown,
      );
    }
    return originalRegisterTool(sanitizedName, config, governed);
  };

  await registerAllTools(server, memoryAdapter);

  // Master tools: registered last so they can see the complete registry, and
  // before attachDiscoveryFilter() so tools/list gates them like any other
  // tool. They advertise discovery over the full concrete tool registry without
  // merging any schema (per-tool zod validation stays authoritative).
  registerTowerCatalogTools(server, towerToolCatalog);

  // Tool Exposure Policy: one discovery choke point for ALL pillars. Wraps
  // the SDK's tools/list handler so every caller sees only the tools their
  // RBAC role AND client toolProfile allow (list ⊆ call). Reads the
  // RequestContextStore per request — /sse, /messages, /mcp and /gemini are
  // all covered by this single installation.
  attachDiscoveryFilter(server);

  server.resource(
    "server-manifest",
    MCP_MANIFEST_URI,
    { description: "Verified SupremeAI MCP server identity and trust metadata", mimeType: "application/json" },
    async () => ({
      contents: [{
        uri: MCP_MANIFEST_URI,
        mimeType: "application/json",
        text: JSON.stringify({ ...createBuiltinManifest(SERVER_VERSION), publicAccess: publicAccessManifest() }),
      }],
    }),
  );

  // ── Resources (MCP Protocol — Data/State Exposure) ──
  // FIX #1329: SDK arg order is (name, uriTemplate, ...) — the registrations
  // below previously passed them swapped, which made every resources/read
  // return -32603 Invalid URL (bare name is not a URL) and -32602 not found
  // (the real URI was never registered).
  server.resource(
    "system-health",
    "control-tower://system/health",
    { description: "Real-time health status of all SupremeAI services", mimeType: "application/json" },
    async () => {
      try {
        const { globalHealthCache } = await import("./health/snapshot.js");
        const snapshots = globalHealthCache.getAllSnapshots();
        // বাংলা মন্তব্য (root-fix): আগে যেকোনো non-healthy (এমনকি "unknown") স্ট্যাটাস
        // পুরো সিস্টেমকে "degraded" ঘোষণা করাত — স্টেল credential জনিত unknown একটি
        // সার্ভিসের জন্যই পুরো টাওয়ার লাল দেখাত। এখন শুধু প্রকৃত অবনতি
        // (degraded/down/circuit_open) হলে degraded; বাকি সব healthy হলে unknown;
        // সব সুস্থ হলে healthy। evidence/error থাকলে প্রতিটি সার্ভিসের সাথে যুক্ত —
        // পাবলিক ভিউয়ারও "কেন" দেখতে পারবে (actionable, অনুমান নয়)।
        const services = Object.entries(snapshots).map(([provider, snapshot]) => ({
          provider,
          status: snapshot.status,
          checkedAt: snapshot.checkedAt,
          latencyMs: snapshot.latencyMs,
          ...(snapshot.evidence?.summary ? { evidence: snapshot.evidence.summary } : {}),
          ...(snapshot.error ? { error: snapshot.error } : {}),
        }));
        const degradedProviders = services.filter((s) => ["degraded", "down", "circuit_open"].includes(String(s.status)));
        const unknownProviders = services.filter((s) => String(s.status) === "unknown");
        const overallStatus = degradedProviders.length > 0 ? "degraded" : unknownProviders.length > 0 ? "unknown" : "healthy";
        return { contents: [{ uri: "control-tower://system/health", mimeType: "application/json", text: JSON.stringify({ status: overallStatus, degradedProviders: degradedProviders.map((s) => s.provider), unknownProviders: unknownProviders.map((s) => s.provider), services, timestamp: new Date().toISOString() }, null, 2) }] };
      } catch (error) {
  console.error(error instanceof Error ? error.name : "error");
        return { contents: [{ uri: "control-tower://system/health", mimeType: "application/json", text: JSON.stringify({ status: "unknown", error: String(error) }) }] };
      }
    }
  );

  server.resource(
    "system-dependencies",
    "control-tower://system/dependencies",
    { description: "Service dependency graph — which services depend on which", mimeType: "application/json" },
    async () => {
      const context = RequestContextStore.get();
      if (context?.accessMode === "public_viewer" && !isPublicSafeResource("control-tower://system/dependencies")) {
        return { contents: [{ uri: "control-tower://system/dependencies", mimeType: "application/json", text: JSON.stringify({ error: "Authentication required for dependency details", code: "protected_capability" }) }] };
      }
      try {
        const { globalDependencyGraph } = await import("./health/dependency.js");
        return { contents: [{ uri: "control-tower://system/dependencies", mimeType: "application/json", text: JSON.stringify(globalDependencyGraph.getRawMap(), null, 2) }] };
      } catch (error) {
  console.error(error instanceof Error ? error.name : "error");
        return { contents: [{ uri: "control-tower://system/dependencies", mimeType: "application/json", text: JSON.stringify({ error: String(error) }) }] };
      }
    }
  );

  server.resource(
    "client-registry",
    "control-tower://clients/registry",
    { description: "Registered MCP clients and their roles/scopes", mimeType: "application/json" },
    async () => {
      const context = RequestContextStore.get();
      if (context?.accessMode !== "admin") {
        return { contents: [{ uri: "control-tower://clients/registry", mimeType: "application/json", text: JSON.stringify({ error: "Admin authentication required", code: "protected_capability" }) }] };
      }
      return { contents: [{ uri: "control-tower://clients/registry", mimeType: "application/json", text: JSON.stringify({ clients: listClients(), timestamp: new Date().toISOString() }, null, 2) }] };
    }
  );

  // ── Prompts (MCP Protocol — Reusable Workflow Templates) ──
  server.prompt(
    "diagnose_service",
    "Diagnose a service issue by checking health, dependencies, and recent changes",
    {
      serviceName: z.string().describe("Name of the service to diagnose"),
      includeHistory: z.boolean().optional().describe("Include recent health history"),
    },
    async ({ serviceName, includeHistory }) => {
      const lines = [
        "## Service Diagnosis - " + serviceName,
        "",
        "### Instructions",
        "1. Use system_health tool to check current status of " + serviceName,
        "2. Use system_summary tool to get service capabilities",
        "3. Read control-tower://system/dependencies to check dependency chain",
        "4. Read control-tower://system/health for full system health context",
      ];
      if (includeHistory) {
        lines.push("5. Analyze recent health trends from the snapshot history");
      }
      lines.push(
        "",
        "### Output Format",
        "Return a structured diagnosis report with:",
        "- service: " + serviceName,
        '- status: "healthy" | "degraded" | "down"',
        "- root_cause: identified or suspected root cause",
        "- dependencies_affected: list of dependent services impacted",
        "- recommendations: array of suggested actions",
        '- urgency: "low" | "medium" | "high" | "critical"'
      );
      return {
        messages: [{
          role: "user" as const,
          content: { type: "text" as const, text: lines.join("\n") },
        }],
      };
    }
  );

  server.prompt(
    "onboard_client",
    "Generate onboarding instructions for a new MCP client with appropriate scopes",
    {
      clientName: z.string().describe("Name for the new client"),
      role: z.enum(["viewer", "agent", "admin"]).describe("Role for the new client"),
      provider: z.string().optional().describe("Provider name (e.g. cursor, claude, custom)"),
    },
    async ({ clientName, role, provider }) => {
      const lines = [
        "## Client Onboarding - " + clientName,
        "",
        "### Task",
        "Register a new MCP client with the following details:",
        "- Name: " + clientName,
        "- Role: " + role,
        "- Provider: " + (provider || "generic"),
        "",
        "### Instructions",
        "1. Use client.register tool to create the client with appropriate scopes",
        "2. Display the generated credentials securely",
        "3. Provide connection instructions based on role:",
        "   - viewer: read-only access to health, resources, and prompts",
        "   - agent: viewer + tool execution capabilities",
        "   - admin: full access including client management and approvals",
        "",
        "### Security Notes",
        "- Credentials should be shown ONCE and never logged",
        "- Viewer tokens can be shared more freely",
        "- Admin tokens require secure storage",
        "- Set appropriate expiry based on use case",
        "",
        "### Output Format",
        "Return the client credentials and connection configuration in a secure format.",
      ];
      return {
        messages: [{
          role: "user" as const,
          content: { type: "text" as const, text: lines.join("\n") },
        }],
      };
    }
  );

  return server;
}


// #112: UserRole has a single definition in policy/auth.context.ts (the #110
// 6-tier ladder). The wire-level "anonymous" state is expressed at the USE
// SITE as `UserRole | null`, not baked into the type — the old local
// duplicate (`+ null`) had already drifted from the policy ladder.
// বাংলা মন্তব্য: লোকাল ডুপ্লিকেট ইউনিয়ন মুছে SSOT re-export — null এখন শুধু
// ব্যবহারস্থলে (anonymous caller) প্রকাশ করা হয়।
export type { UserRole };



// #69: signature verification extracted to src/lib/webhook_signature.ts for
// unit testing — behavior unchanged (fail-closed, raw-body HMAC, constant-time).


async function startStdioServer(server: McpServer): Promise<void> {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  // #698: RequestContextStore.getRole() is fail-closed — a missing request
  // context no longer silently grants "admin". stdio IS a genuinely trusted
  // local transport, so that trust is established EXPLICITLY here (the only
  // transport-internal opt-in path): every inbound message is wrapped in an
  // admin RequestContext. HTTP transports build their own per-request contexts
  // with the caller's real role and must never rely on this.
  const transportAny = transport as unknown as { onmessage?: (...args: unknown[]) => void };
  const innerOnmessage = transportAny.onmessage;
  if (typeof innerOnmessage === "function") {
    transportAny.onmessage = (...args: unknown[]) =>
      RequestContextStore.run(
        { role: "admin", accessMode: "admin", authenticated: true, isGlobalAdmin: true, tenantBound: false, tenantId: "*", scopes: ["*"] },
        () => innerOnmessage(...args),
      );
  } else {
    // Unexpected SDK shape: fail safe — stdio callers degrade to the fail-closed
    // default (viewer) instead of admin.
    console.error("[MCP] stdio transport did not expose onmessage; context-less calls stay fail-closed (viewer)");
  }
  console.error("[MCP] SupremeAI Control Tower running in stdio mode");
}

async function main(): Promise<void> {
  // #109: single SSOT read for transport + fail-fast validation of every
  // numeric knob — a garbage value aborts boot here, loudly.
  validateRuntimeKnobs();
  const mode = process.env.MCP_MODE === "stdio" ? "stdio" : env.runtime.transport;
  if (mode === "stdio") {
    // MCP stdio transport reserves stdout exclusively for JSON-RPC frames.
    console.log = console.error;
  }

  // #3297 auto-presence: TCP-fallback account-গুলোর জন্য ioredis ctor
  // presence-মডিউলে রেজিস্টার করা (Upstash REST হলে দরকারই পড়ে না)।
  try {
    const ioredisModule = await import("ioredis");
    registerIoredis(ioredisModule.default as unknown as new (url: string, opts: object) => unknown);
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }

  // Unified Gateway: internal Python memory sidecar (stdio bridge).
  // Non-blocking start — tools degrade gracefully while it spawns.
  // Disable with SUPREMEAI_DISABLE_MEMORY_SIDECAR=1.
  const memoryAdapter = new MemorySubAdapter();
  if (!env.disableMemorySidecar) {
    memoryAdapter.start().catch((err) =>
      console.error("[Memory Sidecar] Background start failed:", err),
    );
    const shutdown = () => {
      memoryAdapter.stop().catch(() => undefined);
    };
    process.on("exit", shutdown);
    process.on("SIGINT", () => { shutdown(); process.exit(0); });
    process.on("SIGTERM", () => { shutdown(); process.exit(0); });
  }
  // For local dev / debugging only: block until the sidecar is ready.
  const logReady = env.logMemoryReady;
  if (logReady && logReady !== "0" && logReady !== "false") {
    try {
      const tools = await memoryAdapter.listTools();
      console.error("[Memory Sidecar] Successfully listed", tools.length, "tools from live Python MCP server.");
    } catch (err) {
      console.error("[Memory Sidecar] Could not list tools from live Python MCP server:", err);
    }
  }

  try {
    const infisicalResult = await pullSecretsIntoProcessEnv();
    if (infisicalResult.loaded > 0) {
      console.error(`[Infisical] Successfully injected ${infisicalResult.loaded} secrets from Infisical vault.`);
    }

    // #1421: hydrate the client registry AFTER the vault pull (chain env fully
    // populated) and BEFORE the server accepts requests, so registered agent
    // identities survive redeploys/restarts without manual re-registration.
    const registryBoot = await initClientRegistry();

    // Audit fix 2026-12-07: admin TOTP step-up-এর সত্য অবস্থা boot-এ LOUD করে বলা হয়
    // (secret কোন env থেকে এলো / break-glass / সম্পূর্ণ অনুপস্থিত) — আগে ভুল env
    // নামের কারণে gate নীরবে বন্ধ থাকত।
    stepUpBootReport();

    // Owner directive 2026-12-11: name-only auth (URL + active DB name, viewer/
    // agent) — ON by default; OFF চাইলে MCP_SIMPLE_AUTH=false। কেউ যেন অনুমান
    // না করে, boot-এ এক লাইনে সত্যিটা বলা হয়।
    simpleAuthBootReport();
    // কোন store থেকে নাম পড়া হচ্ছে সেটা এক লাইনে বলা হয় — ভুল store হলে
    // প্রতিটি নাম 401 দেখাবে, তাই এটা অনুমানের বিষয় নয়।
    logRegistrySource(registryBoot.backend, registryBoot.loaded);

    // #2596: টাস্ক-কিউ রেজিস্ট্রিও একই সারিতে হাইড্রেট — tower restart-এ
    // চালু লিজ হারাবে না; সাথে প্রথম সিঙ্ক এগিয়ে ছোড়া (non-blocking)।
    await initTaskRegistry();

    // #66 taxonomy-drift guard: boot-এ resolved GitHub repo slug ছাপা হয়
    // (zero-secret) — যাতে stale default বা ভুল GITHUB_REPO ভ্যালু সাইলেন্ট
    // 404 হয়ে টুল-কলে ধরা না পড়ে, বরং স্টার্টআপ লগেই চোখে পড়ে।
    console.error(`[MCP] GitHub adapter resolved repo → ${env.github.repo} (override via GITHUB_REPO)`);
    void refreshFromGitHub();

    // #69: event-driven bridge intake — webhook → workflow_dispatch wake-up.
    // Idempotent, fail-closed (no-op unless BRIDGE_INTAKE_ENABLED=true) and
    // replays the durable outbox on boot. Must be armed BEFORE the server
    // accepts webhook traffic.
    // #199: federated CI failure reporter — workflow_run.completed(failure)
    // → actionable issue on the control-plane board. Idempotent, fail-closed
    // (no-op unless FEDERATED_CI_WATCHER_ENABLED=true). Also armed BEFORE the
    // server accepts webhook traffic.
    await registerFederatedCiWatcher();

    // #211 slice 1: post-merge lifecycle cleanup (auto-close issue +
    // auto-delete head branch) + ChatOps slash-command parsing. Idempotent,
    // fail-honest (tokenless boot degrades to notify-only), armed BEFORE the
    // server accepts webhook traffic — same doctrine as registerBridgeIntake.
    registerCommandRouter();
    startIssueLifecycleWatchdog();
    startStaleHoldWatchdog();

    const server = await createMcpServer(memoryAdapter);

    // Pre-warm the health snapshot cache asynchronously at boot so /health and
    // status(scope="all") have immediate telemetry after deploy/restart.
    import("./health/engine.js")
      .then(({ globalHealthEngine }) => {
        globalHealthEngine.runFullSweep().catch((err) => console.error("[HealthEngine] Initial boot sweep error:", err));

        // Recurring 8-minute health sweep (configurable via HEALTH_SWEEP_INTERVAL_MS, bounded [5m..9m] to stay inside 10m watchdog)
        const sweepIntervalMs = Math.max(300_000, Math.min(540_000, Number(process.env.HEALTH_SWEEP_INTERVAL_MS) || 8 * 60 * 1000));
        const recurringSweepTimer = setInterval(() => {
          globalHealthEngine.runFullSweep().catch((err) => console.error("[HealthEngine] Periodic sweep error:", err));
        }, sweepIntervalMs);
        if (typeof recurringSweepTimer.unref === "function") {
          recurringSweepTimer.unref();
        }
      })
      .catch((err) => console.error("[HealthEngine] Initial boot sweep load error:", err));

    if (mode === "stdio") {
      await startStdioServer(server);
    } else {
      await startHttpServer(() => createMcpServer(memoryAdapter));
    }
  } catch (err) {
    console.error("[MCP] Fatal startup error:", err);
    process.exit(1);
  }
}

main();
