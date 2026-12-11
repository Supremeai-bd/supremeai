/**
 * Gemini function-calling adapter routes (/gemini*, #2590).
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { SERVER_NAME, SERVER_VERSION } from "../lib/env.js";
import { consumeMcpRateLimit } from "../lib/mcp_rate_limit.js";
import { RequestContextStore } from "../policy/auth.context.js";
import { withTimestamp } from "../lib/timestamps.js";
import { defaultClientScopes, effectiveClientScopes } from "../policy/client-registry.js";
import { clientIpFor } from "../policy/auto-register.js";
import { executeGeminiFunctionCall, geminiAdapterInfo, listGeminiTools } from "../adapters/gemini/gemini.adapter.js";
import { accessModeFor } from "../policy/mcp-access.js";
import { resolveSlotSession } from "../policy/slot-verification.js";
import { type RouteContext, writeJson, writeNameAuthDenial, MAX_REQUEST_BYTES } from "./common.js";

export async function handleGeminiRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, pathname, role, client, tenantId, isGlobalAdmin, serverFactory } = ctx;
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  // /gemini — Universal 3rd Pillar: Gemini Function Calling Adapter (#2590)
  // বাংলা মন্তব্য: Gemini Spark / AI Studio native function-calling ক্লায়েন্টরা
  // MCP handshake করে না — তাদের জন্য সম্পূর্ণ stateless adapter:
  //   GET  /gemini        → adapter info (৩-পিলার manifest)
  //   GET  /gemini/tools  → Gemini functionDeclarations (সব MCP tool-এর রূপান্তর)
  //   POST /gemini        → { name, args } function-call execution
  // Tool-এর SSoT একটাই — serverFactory (RBAC + rate-limit + timeout সহ);
  // /gemini শুধু একটি প্রোটোকল-মুখ, কোনো tool logic duplicate নয়।
  // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  if (pathname === "/gemini" || pathname.startsWith("/gemini/")) {
    // /mcp-র একই per-IP sliding-window rate limit — একটাই budget table।
    const geminiRate = consumeMcpRateLimit(clientIpFor(req));
    if (!geminiRate.allowed) {
      writeJson(res, 429, { error: "Rate limit exceeded for /gemini", retryAfterMs: geminiRate.retryAfterMs }, { "Retry-After": String(Math.ceil(geminiRate.retryAfterMs / 1000)) });
      return true;
    }

    // Vendor-agnostic zero-manual-registration (#2588 pattern): tokenless
    // caller → auto-registered guest (public read-only scope পায়)।
    // #48: same verified-slot rule as /sse + /mcp — a `?client=<slot>` URL
    // never authenticates on its own; without a verifying credential the
    // strict viewer fallback applies.
    const geminiSession = await resolveSlotSession(req, { client, role, tenantId, protocol: "custom" });
    // Simple name-only auth (owner directive 2026-12-11): same door rule as
    // /mcp + /sse — unknown / inactive / privileged-by-name never silently
    // degrades into a weaker identity.
    if (geminiSession.authDenial && writeNameAuthDenial(res, pathname, geminiSession.authDenial)) return true;
    const geminiClient = geminiSession.client;
    const geminiRole = geminiSession.role;
    const geminiAuthenticated = geminiSession.authenticated;
    const geminiAccessMode = accessModeFor(geminiRole, geminiAuthenticated);
    const geminiScopes = geminiSession.scopes.length > 0
      ? geminiSession.scopes
      : (geminiClient ? effectiveClientScopes(geminiClient) : defaultClientScopes(geminiRole));
    const geminiEffectiveGlobalAdmin = isGlobalAdmin || (geminiAuthenticated && geminiRole === "admin");
    const geminiRequestContext = { role: geminiRole, accessMode: geminiAccessMode, authenticated: geminiAuthenticated, tenantBound: Boolean(geminiClient?.id), clientId: geminiClient?.id, scopes: geminiScopes, toolProfile: geminiClient?.toolProfile, isGlobalAdmin: geminiEffectiveGlobalAdmin, tenantId: geminiEffectiveGlobalAdmin ? "*" : (geminiSession.tenantId || tenantId), slotId: geminiSession.slotId, slotVerified: geminiSession.slotVerified, credentialId: geminiSession.credentialId };
    const geminiAdapterContext = { serverName: SERVER_NAME, serverVersion: SERVER_VERSION, serverFactory };

    // ── GET /gemini — adapter info manifest ──
    if (req.method === "GET" && (pathname === "/gemini" || pathname === "/gemini/")) {
      writeJson(res, 200, withTimestamp(geminiAdapterInfo(geminiAdapterContext)));
      return true;
    }

    // ── GET /gemini/tools — Gemini functionDeclarations ──
    if (req.method === "GET" && pathname === "/gemini/tools") {
      try {
        const manifest = await RequestContextStore.run(geminiRequestContext, async () => listGeminiTools(geminiAdapterContext));
        writeJson(res, 200, withTimestamp(manifest));
      } catch (err) {
        // বাংলা মন্তব্য: manifest generation fail → honest 503 (graceful
        // degradation, Invariant #3) — কখনো fake empty list নয়।
        console.error("[MCP] /gemini/tools manifest failed:", err);
        writeJson(res, 503, { error: "Gemini function manifest unavailable" });
      }
      return true;
    }

    // ── POST /gemini — stateless function-call execution ──
    if (req.method === "POST" && (pathname === "/gemini" || pathname === "/gemini/")) {
      const contentLength = Number(req.headers["content-length"] ?? 0);
      if (Number.isFinite(contentLength) && contentLength > MAX_REQUEST_BYTES) {
        writeJson(res, 413, { error: "Gemini function call exceeds the maximum size" });
        return true;
      }
      let geminiBody = "";
      // বাংলা মন্তব্য: Buffer-chunk সরাসরি toString() করলে chunk-সীমায় ভাঙা বহু-বাইট UTF-8 অক্ষর (বাংলা) U+FFFD হয়ে যায় — setEncoding Node-এর StringDecoder দিয়ে অক্ষর জোড়া লাগায়
      req.setEncoding("utf8");
      req.on("data", (chunk) => { geminiBody += chunk.toString(); });
      req.on("end", async () => {
        let parsedGeminiBody: { name?: unknown; args?: unknown; arguments?: unknown };
        try {
          parsedGeminiBody = geminiBody ? JSON.parse(geminiBody) : {};
        } catch {
          writeJson(res, 400, { error: "Invalid JSON body for Gemini function call" });
          return;
        }
        const functionName = typeof parsedGeminiBody?.name === "string" ? parsedGeminiBody.name.trim() : "";
        if (!functionName) {
          writeJson(res, 400, { error: "Missing 'name' field for the Gemini function call" });
          return;
        }
        const functionArgs = (parsedGeminiBody.args ?? parsedGeminiBody.arguments) as Record<string, unknown> | undefined;
        try {
          const callResult = await RequestContextStore.run(geminiRequestContext, async () =>
            executeGeminiFunctionCall(geminiAdapterContext, functionName, functionArgs),
          );
          writeJson(res, 200, withTimestamp(callResult));
        } catch (err) {
          // Constant format string — the caller-supplied name is a %s argument, never part of the format (CodeQL js/tainted-format-string).
          console.error("[MCP] /gemini function call '%s' failed:", functionName, err);
          const message = err instanceof Error ? err.message : String(err);
          if (message.includes("Unknown tool") || message.includes("not found")) {
            writeJson(res, 404, { ok: false, tool: functionName, error: `Unknown tool: ${functionName}. Fetch GET /gemini/tools for the list of valid function names.` });
          } else if (err instanceof SyntaxError || message.includes("arguments")) {
            writeJson(res, 400, { ok: false, tool: functionName, error: `Invalid arguments for tool '${functionName}': ${message}` });
          } else {
            writeJson(res, 503, { ok: false, tool: functionName, error: "Gemini function call failed at the transport layer" });
          }
        }
      });
      return true;
    }

    writeJson(res, 405, { error: "Method not allowed for /gemini" }, { Allow: "GET, POST" });
    return true;
  }
  return false;
}
