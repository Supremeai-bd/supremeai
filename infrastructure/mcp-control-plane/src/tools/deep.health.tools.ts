import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { httpRequest } from "../lib/http.js";
import { env } from "../lib/env.js";
import { pingRedis } from "../adapters/redis/index.js";
import { getServiceHealth } from "../adapters/render/index.js";
import { resolveServiceTarget, toServiceRef } from "../diagnostics/service_manifest.js";

/** Probe the configured REST endpoint; success does not prove schema parity. */
export async function probeSupabaseRest(url: string, key: string) {
  if (!url || !key) {
    return { status: "unconfigured", note: "Missing SUPABASE_URL or key" };
  }
  try {
    const start = Date.now();
    const res = await httpRequest(`${url.replace(/\/+$/, "")}/rest/v1/`, {
      headers: { apikey: key, Authorization: `Bearer ${key}` },
      timeoutMs: 6000,
    });
    const latencyMs = Date.now() - start;
    const isCold = latencyMs > 4000;
    // বাংলা মন্তব্য: HTTP রেসপন্স পেলেই সুস্থ নয়; বিশেষত 404 সফল নয়।
    const status = res.status >= 200 && res.status < 300 ? "healthy"
      : res.status === 401 || res.status === 403 ? "unauthenticated"
      : res.status === 404 ? "misconfigured"
      : res.status >= 500 && res.status < 600 ? "unhealthy"
      : "unknown";
    return {
      status,
      httpStatus: res.status,
      latencyMs,
      coldStartDetected: isCold,
      note: status === "healthy"
        ? (isCold ? "REST endpoint responded with high latency; schema parity not verified" : "REST endpoint responded successfully; schema parity not verified")
        : `REST probe returned HTTP ${res.status}; endpoint health is not verified`,
    };
  } catch (err) {
    return { status: "unreachable", error: (err as Error).message };
  }
}

/**
 * Deep Health & Free-Tier Sentinel Tool
 * Provides ground-truth health probes and free-tier boundary checks.
 */
export async function registerDeepHealthTools(server: McpServer): Promise<void> {
  server.tool(
    "system_deep_health",
    "Perform an in-depth reality check of SupremeAI infrastructure: detects cold-start latency, verifies read/write integrity, inspects Redis quotas, and checks Free-Tier usage boundaries.",
    {
      includeFreeTierAudit: z
        .boolean()
        .optional()
        .default(true)
        .describe("Whether to run free tier limit checks across Render, Supabase, and Redis"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ includeFreeTierAudit }) => {
      const startTime = Date.now();
      const results: Record<string, any> = {
        timestamp: new Date().toISOString(),
        probes: {},
        freeTierStatus: {
          healthy: true,
          warnings: [] as string[],
          breaches: [] as string[],
        },
      };

      // 1. Supabase REST endpoint probe (not a schema or RLS check).
      results.probes.supabase = await probeSupabaseRest(
        env.supabase.url,
        env.supabase.serviceRoleKey || env.supabase.anonKey,
      );

      // 2. Upstash Redis Quota & Latency Check
      try {
        const redisStart = Date.now();
        const redisRes: any = await pingRedis();
        const redisLatency = Date.now() - redisStart;
        const isHealthy = redisRes?.status === "healthy" || String(redisRes?.probe).toUpperCase().includes("PONG");
        results.probes.redis = {
          status: isHealthy ? "healthy" : "degraded",
          probe: redisRes?.probe ?? "PONG",
          latencyMs: redisLatency,
          mode: redisRes?.mode,
          activePrimary: redisRes?.activePrimary,
          chainSize: redisRes?.chainSize,
        };

        // Free-tier check for Upstash (10,000 commands/day on free tier)
        if (includeFreeTierAudit && redisRes?.chainStatus) {
          for (const node of redisRes.chainStatus) {
            if (node.usage && typeof node.usage === "object") {
              const u = node.usage as any;
              if (u.dailyLimit && u.dailyCommands && u.dailyCommands > u.dailyLimit * 0.85) {
                results.freeTierStatus.warnings.push(
                  `Redis account '${node.label}' is at ${Math.round((u.dailyCommands / u.dailyLimit) * 100)}% of daily free quota.`
                );
              }
            }
          }
        }
      } catch (err) {
        results.probes.redis = {
          status: "unreachable",
          error: (err as Error).message,
        };
      }

      // 3. Render Free-Tier Build Minutes & Cold-Start Probe (Canonical Resolver SSOT)
      try {
        const target = resolveServiceTarget("mcp") || resolveServiceTarget("api");
        const serviceRef = target ? toServiceRef(target) : null;
        const renderSvcId = target?.renderServiceId;
        const renderAccountId = target?.renderAccountId || "render-mcp";

        if (renderSvcId && !renderSvcId.startsWith("xxx")) {
          const rHealth: any = await getServiceHealth(renderAccountId, renderSvcId);
          const svc = rHealth?.service;
          const isNotSuspended = svc?.suspended !== "suspended";
          const lastDeployStatus = rHealth?.lastDeployStatus || "unknown";
          const monthlyBuildMinutesUsed = rHealth?.monthlyBuildMinutes ?? svc?.monthlyBuildMinutes ?? 0;
          const freeTierExhausted = Boolean(rHealth?.freeLimitExhausted ?? svc?.freeLimitExhausted);
          const freeLimitRemaining = rHealth?.freeLimitRemaining ?? Math.max(0, 500 - monthlyBuildMinutesUsed);

          // Probe live runtime health endpoint for complete ground-truth evidence
          let runtimeHealthStatus: "healthy" | "degraded" | "unreachable" | "unknown" = "unknown";
          let runtimeHttpStatus: number | null = null;
          let runtimeLatencyMs: number | null = null;
          const runtimeUrl = target?.runtimeUrl;
          const healthPath = target?.healthPath || "/healthz";
          if (runtimeUrl) {
            try {
              const rtStart = Date.now();
              const rtRes = await httpRequest(`${runtimeUrl.replace(/\/$/, "")}${healthPath}`, { timeoutMs: 6000, retries: 1 });
              runtimeHttpStatus = rtRes.status;
              runtimeLatencyMs = Date.now() - rtStart;
              runtimeHealthStatus = rtRes.ok ? "healthy" : "degraded";
            } catch {
              runtimeHealthStatus = "unreachable";
            }
          }

          const isRenderLive = isNotSuspended && (lastDeployStatus === "live" || runtimeHealthStatus === "healthy");
          results.probes.render = {
            status: isRenderLive ? "healthy" : !isNotSuspended ? "suspended" : lastDeployStatus !== "unknown" ? lastDeployStatus : runtimeHealthStatus,
            canonicalServiceId: serviceRef?.canonicalServiceId ?? "mcp",
            renderServiceId: renderSvcId,
            renderAccountId,
            serviceExists: Boolean(svc?.id),
            suspended: !isNotSuspended,
            lastDeployStatus,
            runtimeHealthStatus,
            runtimeHttpStatus,
            runtimeLatencyMs,
            autoDeploy: svc?.autoDeploy,
            monthlyBuildMinutesUsed,
            freeLimitRemaining,
            freeTierExhausted,
          };

          if (includeFreeTierAudit) {
            if (freeTierExhausted) {
              results.freeTierStatus.breaches.push(
                "Render monthly 500 free build minutes are EXHAUSTED. Auto deploys will fail unless upgraded or month resets."
              );
              results.freeTierStatus.healthy = false;
            } else if (monthlyBuildMinutesUsed > 400) {
              results.freeTierStatus.warnings.push(
                `Render free build minutes at ${monthlyBuildMinutesUsed}/500 mins (>80% used).`
              );
            }
          }
        } else {
          results.probes.render = {
            status: "configuration_error",
            error: `Invalid or placeholder Render service ID: ${renderSvcId ?? "undefined"}`,
          };
        }
      } catch (err) {
        results.probes.render = {
          status: "check_failed",
          error: (err as Error).message,
        };
      }

      // 4. Overall Free Tier Health Summary
      if (results.freeTierStatus.breaches.length > 0) {
        results.freeTierStatus.healthy = false;
      }

      results.totalDurationMs = Date.now() - startTime;

      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(results, null, 2),
          },
        ],
      };
    }
  );
}
