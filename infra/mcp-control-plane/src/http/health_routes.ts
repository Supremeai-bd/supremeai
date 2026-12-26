/**
 * Health, liveness, release identity and workforce telemetry routes.
 *
 * Moved out of src/http_server.ts (line-budget hotspot); behaviour unchanged (byte-identical responses).
 * The auth / step-up / CORS gate still runs in http_server.ts BEFORE any of these
 * handlers; each handler returns true when it wrote the response, false to fall through.
 */
import { env, SERVER_NAME, SERVER_VERSION } from "../lib/env.js";
import { getServiceDescriptors } from "../service-circles.js";
import { nowTimestamp, withTimestamp } from "../lib/timestamps.js";
import { deriveWatchdog } from "../health/watchdog.js";
import { isImpairedHealthStatus } from "../health/snapshot.js";
import { listWorkforce } from "../registry/mcp_presence.js";
import { type RouteContext, writeJson } from "./common.js";

/** বাংলা মন্তব্য: /health ও /health/summary একই snapshot টেবিল থেকে provider-সারি বানায় — এক জায়গায় লোড। */
async function loadHealthSnapshots() {
  const { globalHealthCache } = await import("../health/snapshot.js");
  return { globalHealthCache, snapshotEntries: Object.entries(globalHealthCache.getAllSnapshots()) };
}

export async function handleHealthLiveRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, pathname, role, client, healthWatchdogBootedAtMs } = ctx;
  if (pathname === "/health/live" || pathname === "/healthz") {
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(req.method === "HEAD" ? undefined : '{"status":"ok","live":true}');
    return true;
  }

  if (pathname === "/health" || pathname === "/" || url === "/health" || url === "/") {
    // ROOT-CAUSE FIX (#2724): /health was hardcoded `status: "ok"` regardless
    // of actual service health. This violated AGENTS.md Rule #3 (Graceful
    // Degradation: "Honesty over polish"). Now: /health queries the same
    // globalHealthCache that /health/summary uses, and returns an honest
    // aggregate status. Uptime monitors probing /health will now correctly
    // alert when services are degraded.
    try {
      const { globalHealthCache, snapshotEntries } = await loadHealthSnapshots();
      const services = snapshotEntries.map(([provider, snapshot]) => ({
        provider,
        status: snapshot.status,
      }));
      // Only observed impairment counts. Unconfigured optional providers are
      // "unknown" in the sweep; configured optional failures remain visible.
      const unhealthy = services.filter((s) => isImpairedHealthStatus(String(s.status))).length;
      // #2681: an empty snapshot table (post-restart, before any check ran) must NOT
      // read "ok" — that is the #2665 live-but-empty signature ("ok" + total:0 while
      // the system runs work). Boot-state honesty: derive "starting" (remains 200 —
      // a boot state is not an outage). Empty-array vacuous truth is the trap:
      // unhealthy === 0 is vacuously true over services = [].
      const status: string = services.length === 0 ? "starting" : unhealthy === 0 ? "ok" : unhealthy < services.length ? "degraded" : "outage";
      // বাংলা মন্তব্য: ডাউনস্ট্রিম সার্ভিস outage হলেও MCP Tower নিজে সচল আছে, তাই HTTP 200 রিটার্ন করা হচ্ছে (বডিতে status অপরিবর্তিত)।
      const httpStatus = 200;
      // #2710 watchdog increment: additive staleness telemetry so consumers
      // can distinguish "all-clear" from "no data / data too old" (the #2665
      // anti-false-clear requirement). Additive keys only — existing
      // consumers read status/services and are unaffected.
      const watchdogView = deriveWatchdog(
        Date.now(),
        healthWatchdogBootedAtMs,
        globalHealthCache.getLastCompletedSweepMs(),
        globalHealthCache.getSweepCompletions(),
      );
      res.writeHead(httpStatus, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify(withTimestamp({
        status,
        server: SERVER_NAME,
        version: SERVER_VERSION,
        scope: "provider",
        services: {
          healthy: services.filter((s) => s.status === "healthy").length,
          degraded: unhealthy,
          unknown: services.filter((s) => s.status === "unknown").length,
          unconfigured: services.filter((s) => String(s.status) === "unconfigured").length,
          total: services.length,
        },
        // F5 (Refs #2544 → #2514 F5/G5 → #4): additive config-visibility key
        // (#2710 additive-keys precedent) — operators/monitors can SEE a
        // silently-disconnected Brain consumer instead of discovering it
        // when tiny_brain.* tools answer DISABLED. "unconfigured" is not
        // impairment: this key never flips the aggregate status above.
        tinyBrain: { configured: (process.env.TINY_BRAIN_URL || "").trim().length > 0 },
        lastCompletedSweepAt: watchdogView.lastCompletedSweepAt,
        sweepCompletions: watchdogView.sweepCompletions,
        stale: watchdogView.stale,
      })));
    } catch {
      // Fallback: if health cache isn't loaded yet (cold start), report "starting" —
      // #2681: an unreadable cache is never evidence that everything is healthy,
      // so the fallback must not emit a bare "ok" either.
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(withTimestamp({ status: "starting", server: SERVER_NAME, version: SERVER_VERSION, note: "health cache not yet loaded", stale: true, lastCompletedSweepAt: null, sweepCompletions: 0 })));
    }
    return true;
  }

  // ── Safe deployment identity endpoint (run 41918034520) ─────────────────
  // HTTP 200 alone is only PROCESS_ALIVE. Exposes the running commit SHA so
  // an external verifier can distinguish VERIFIED from STALE/UNKNOWN. No
  // secrets are exposed.
  if (pathname === "/release" && req.method === "GET") {
    const commit = (process.env.RENDER_GIT_COMMIT || process.env.GIT_COMMIT || process.env.GITHUB_SHA || process.env.COMMIT_SHA || "").trim();
    const service = (process.env.RENDER_SERVICE_NAME || process.env.SUPREMEAI_SERVICE_NAME || "supremeai-mcp-tower").trim();
    const environment = (process.env.RENDER_ENV || process.env.NODE_ENV || "production").trim();
    const buildId = (process.env.RENDER_DEPLOY_ID || process.env.RENDER_INSTANCE_ID || process.env.BUILD_ID || "").trim();
    const startedAt = new Date(healthWatchdogBootedAtMs || Date.now()).toISOString();
    const payload = {
      service,
      environment,
      commit,
      build_id: buildId,
      started_at: startedAt,
      capabilities: {
        mcp: "registered",
        database: "unknown",
        orchestrator: "unknown",
        browser: "unknown",
        gateway: "unknown",
      },
    };
    res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify(withTimestamp(payload)));
    return true;
  }

  // ── #3297: Unified workforce telemetry — autonomous + interactive ─────────
  if (pathname === "/api/agents" && req.method === "GET") {
    // বাংলা: ড্যাশবোর্ড/টেলিমেট্রির জন্য একীভূত agent-গণনা —
    // autonomous Git worker + interactive AI client উভয়ই, শ্রেণিবিভাগসহ।
    // Read-only; viewer ভূমিকাই যথেষ্ট (sensitive metadata নেই)।
    if (!role) {
      writeJson(res, 401, { error: "Unauthorized: MCP Bearer token required" }, { "WWW-Authenticate": "Bearer" });
      return true;
    }
    try {
      const workforce = await listWorkforce();
      writeJson(res, 200, workforce, { "Cache-Control": "no-store" });
    } catch (err) {
      writeJson(res, 503, { error: `Workforce telemetry unavailable: ${(err as Error).message}` });
    }
    return true;
  }
  return false;
}

export async function handleHealthOpsRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, url, resolveRole } = ctx;
  if (url === "/health/summary") {
    try {
      const { globalHealthCache, snapshotEntries } = await loadHealthSnapshots();
      const services = snapshotEntries.map(([provider, snapshot]) => ({
        provider,
        status: snapshot.status,
        checkedAt: snapshot.checkedAt,
        latencyMs: snapshot.latencyMs,
      }));
      // 2026-11-24 fix: mirror the /health aggregate semantics — "unknown" is
      // inconclusive, not impaired (see the /health handler for the loop
      // rationale); keep readiness honest about real impairment only.
      const unhealthy = services.filter((service) => isImpairedHealthStatus(String(service.status))).length;
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify({
        status: unhealthy ? "degraded" : "healthy",
        scope: "provider",
        serviceCount: services.length,
        unhealthyCount: unhealthy,
        services: services.map((service) => ({
          ...service,
          circle: getServiceDescriptors().find((descriptor) => descriptor.provider === service.provider)?.circle ?? "unknown",
          configured: getServiceDescriptors().find((descriptor) => descriptor.provider === service.provider)?.configured ?? false,
        })),
        ...nowTimestamp(),
      }));
    } catch {
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "unknown", error: "Summary unavailable" }));
    }
    return true;
  }

  if (url === "/health/dashboard") {
    if (env.nodeEnv === "production" && !resolveRole(req)) {
      res.writeHead(401, { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" });
      res.end(JSON.stringify({ error: "Unauthorized" }));
      return true;
    }
    try {
      const { globalHealthCache } = await import("../health/snapshot.js");
      const { globalDependencyGraph } = await import("../health/dependency.js");
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify({
        snapshots: globalHealthCache.getDashboardSnapshots(),
        dependencies: globalDependencyGraph.getRawMap(),
        timestamp: new Date().toISOString(),
      }));
    } catch {
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "unknown", error: "Dashboard unavailable" }));
    }
    return true;
  }

  if (url === "/health/sweep") {
    if (env.nodeEnv === "production" && !resolveRole(req)) {
      res.writeHead(401, { "Content-Type": "application/json", "WWW-Authenticate": "Bearer" });
      res.end(JSON.stringify({ error: "Unauthorized" }));
      return true;
    }

    try {
      const { globalHealthEngine } = await import("../health/engine.js");
      const report = await globalHealthEngine.runFullSweep();
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify(report));
    } catch {
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "unknown", error: "Health sweep failed" }));
    }
    return true;
  }

  // Removed (wiring audit 2026-11-11): a duplicated /health/{summary,dashboard,sweep}
  // block that was unreachable — every URL is consumed by the specific handlers
  // above with unconditional returns. The dead copy also lacked the production
  // auth gates of the real handlers (auth-drift hazard if ever re-reached).

  if (url === "/health/ready") {
    try {
      const { globalHealthEngine } = await import("../health/engine.js");
      const report = await globalHealthEngine.runFullSweep();
      // 2026-11-24 fix: "unknown"/"unconfigured" must not hold readiness at
      // 503 (inconclusive ≠ impaired — same rationale as the /health aggregate).
      // বাংলা মন্তব্য: Kaggle অপশনাল/নন-ক্রিটিক্যাল; Kaggle ডাউন থাকলেও MCP readiness 200 থাকবে।
      const OPTIONAL_READINESS_SERVICES = new Set(["kaggle"]);
      const degraded = Object.entries(report.snapshots)
        .filter(([name, snapshot]) => !OPTIONAL_READINESS_SERVICES.has(name) && isImpairedHealthStatus(String(snapshot.status)))
        .map(([, snapshot]) => snapshot);
      res.writeHead(degraded.length ? 503 : 200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: degraded.length ? "degraded" : "ready", report }));
    } catch (error) {
      res.writeHead(503, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "unknown", error: "Readiness sweep failed" }));
    }
    return true;
  }
  return false;
}
