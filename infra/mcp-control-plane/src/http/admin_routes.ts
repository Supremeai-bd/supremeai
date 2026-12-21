/**
 * Approval, webhook and autonomy kill-switch routes.
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { env } from "../lib/env.js";
import { timestampDetails } from "../lib/timestamps.js";
import { verifyApprovalLink } from "../policy/approvals/signing.js";
import { hasWebhookSignature } from "../lib/webhook_signature.js";
import { type RouteContext, writeJson } from "./common.js";

export async function handleAdminRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, role } = ctx;
  if (url === "/approvals" || url.startsWith("/approvals")) {
    // Defense in depth (#698): the route gate prefix-matches /approvals*, but
    // the handler re-checks the caller role itself.
    if (role !== "admin") {
      writeJson(res, role ? 403 : 401, { error: role ? "Forbidden: Admin role required for approval listings" : "Unauthorized: Invalid or missing MCP Bearer token" }, { "WWW-Authenticate": "Bearer" });
      return true;
    }
    try {
      const { globalApprovalManager } = await import("../policy/approvals/lifecycle.js");
      const items = globalApprovalManager.getAllRequests().map(req => ({
        id: req.id,
        action: `${req.context.provider}.${req.context.action}`,
        target: req.context.provider,
        requested_by: "agent",
        requested_at: new Date(req.createdAtMs).toISOString(),
        reason: `Action requires approval. Parameters: ${JSON.stringify(req.metadata ?? {})}`,
        status: req.state.toLowerCase(),
        ...timestampDetails(req.createdAtMs, req.expiresAtMs, req.resolvedAtMs ?? req.createdAtMs),
        resolvedAt: req.resolvedAtMs ? new Date(req.resolvedAtMs).toISOString() : undefined,
        resolvedAtMs: req.resolvedAtMs,
      }));
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify({ items, total: items.length, storage: globalApprovalManager.storageMode }));
    } catch (err: any) {
      res.writeHead(500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: err.message }));
    }
    return true;
  }

  if (url.startsWith("/approve")) {
    const parsedUrl = new URL(url, `http://${req.headers.host}`);
    const id = parsedUrl.searchParams.get("id");
    const decision = (parsedUrl.searchParams.get("decision") || "APPROVED") as "APPROVED" | "REJECTED";
    if (!id) {
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Missing id parameter" }));
      return true;
    }
    // Signed-link callers have no admin role; verify their signature again here
    // (the guard above already validated it — this is defense in depth).
    if (!role) {
      const linkOk = verifyApprovalLink(id, decision, parsedUrl.searchParams.get("exp") ?? "", parsedUrl.searchParams.get("sig") ?? "");
      if (!linkOk) {
        res.writeHead(401, { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" });
        res.end(JSON.stringify({ error: "Unauthorized: invalid, expired or missing approval link signature" }));
        return true;
      }
    }
    // Defense in depth (#698): an authenticated non-admin can never resolve
    // approvals — only admin tokens or a valid signed link may.
    if (role && role !== "admin") {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Forbidden: Admin role or signed approval link required" }));
      return true;
    }
    try {
      const { globalApprovalManager } = await import("../policy/approvals/lifecycle.js");
      globalApprovalManager.resolveRequest(id, decision);
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: decision.toLowerCase(), id }));
    } catch (err: any) {
      res.writeHead(409, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: err.message, code: "approval_transition_rejected" }));
    }
    return true;
  }

  if (url.startsWith("/webhooks/")) {
    let body = "";
    // বাংলা মন্তব্য: Buffer-chunk সরাসরি toString() করলে chunk-সীমায় ভাঙা বহু-বাইট UTF-8 অক্ষর (বাংলা) U+FFFD হয়ে যায় — setEncoding Node-এর StringDecoder দিয়ে অক্ষর জোড়া লাগায়
    req.setEncoding("utf8");
    req.on("data", chunk => body += chunk.toString());
    req.on("end", async () => {
      try {
        const isGithub = url === "/webhooks/github";
        const secret = isGithub ? env.githubWebhookSecret : env.cloudflareWebhookSecret;
        const signatureHeader = isGithub ? "x-hub-signature-256" : "x-cloudflare-signature";
        if (env.nodeEnv === "production" && !hasWebhookSignature(req.headers[signatureHeader]?.toString(), body, secret ?? "")) {
          res.writeHead(401, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: "Invalid webhook signature" }));
          return;
        }
        const payload = JSON.parse(body || "{}");
        const { globalEventGateway } = await import("../events/gateway.js");
        const { globalEventNormalizer } = await import("../events/normalizer.js");

        if (url === "/webhooks/github") {
          const eventName = req.headers["x-github-event"] as string || "unknown";
          // #69: delivery id rides the normalized event for idempotency.
          const deliveryId = (req.headers["x-github-delivery"] as string) || undefined;
          const normalized = globalEventNormalizer.normalizeGitHubEvent(eventName, payload, deliveryId);
          await globalEventGateway.dispatch(normalized);
        } else if (url === "/webhooks/cloudflare") {
          const normalized = globalEventNormalizer.normalizeCloudflareEvent(payload);
          await globalEventGateway.dispatch(normalized);
        }

        res.writeHead(200);
        res.end(JSON.stringify({ status: "received" }));
      } catch (err: any) {
        res.writeHead(400);
        res.end(JSON.stringify({ error: err.message }));
      }
    });
    return true;
  }

  if (url.startsWith("/autonomy/kill")) {
    // Defense in depth (#698): the route gate prefix-matches /autonomy/kill*,
    // but the handler re-checks the caller role itself.
    if (role !== "admin") {
      writeJson(res, role ? 403 : 401, { error: role ? "Forbidden: Admin role required for the autonomy kill switch" : "Unauthorized: Invalid or missing MCP Bearer token" }, { "WWW-Authenticate": "Bearer" });
      return true;
    }
    try {
      const { globalKillSwitch } = await import("../remediation/killswitch.js");
      globalKillSwitch.emergencyStop();
      res.writeHead(200, { "Content-Type": "text/html" });
      res.end(`<h1>🚨 AUTONOMY KILLED</h1><p>System dropped to L0 mode.</p>`);
    } catch (err: any) {
      res.writeHead(500, { "Content-Type": "text/html" });
      res.end(`<h1>Error</h1><p>${err.message}</p>`);
    }
    return true;
  }
  return false;
}
