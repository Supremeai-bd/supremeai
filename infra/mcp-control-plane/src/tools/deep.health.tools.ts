import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { httpRequest } from "../lib/http.js";
import { env } from "../lib/env.js";
import { pingRedis } from "../adapters/redis/index.js";
import { getServiceHealth } from "../adapters/render/index.js";
import { resolveServiceTarget, toServiceRef } from "../diagnostics/service_manifest.js";
import { probeDevtoolsRunner } from "../adapters/devtools/cdp.js";

/** Probe the configured REST endpoint; success does not prove schema parity. */
export async function probeSupabaseRest(url: string, key: string) {
  if (!url || !key) {
    return { status: "unconfigured", note: "Missing SUPABASE_URL or key" };
  }
  const baseUrl = url.replace(/\/+$/, "");
  const headers = { apikey: key, Authorization: `Bearer ${key}` };
  try {
    const start = Date.now();
    const res = await httpRequest(`${baseUrl}/rest/v1/`, {
      headers,
      timeoutMs: 6000,
    });
    const rawBody = typeof res.data === "string" ? res.data : JSON.stringify(res.data ?? {});
    const isMetadataDisabled =
      res.status === 404 && /PGRST126|root endpoint metadata is disabled/i.test(rawBody);

    // বাংলা মন্তব্য (#1032): প্রোডাকশনে PostgREST রুট মেটাডেটা বন্ধ (`PGRST126`) থাকলে
    // `_health_check` টেবিল প্রোব করে প্রকৃত REST স্বাস্থ্য যাচাই করা হয়; কিন্তু সাধারণ `404 {}`
    // (ভুল পাথ/কনফিগ) আগের মতোই এক রিকোয়েস্টে `misconfigured` রিপোর্ট করবে।
    if (isMetadataDisabled) {
      const hcRes = await httpRequest(`${baseUrl}/rest/v1/_health_check?select=*&limit=1`, {
        headers,
        timeoutMs: 6000,
        retries: 0,
      });
      const latencyMs = Date.now() - start;
      const isCold = latencyMs > 4000;
      const hcStatus = hcRes.status >= 200 && hcRes.status < 300 ? "healthy"
        : hcRes.status === 401 || hcRes.status === 403 ? "unauthenticated"
        : hcRes.status === 404 ? "misconfigured"
        : hcRes.status >= 500 && hcRes.status < 600 ? "unhealthy"
        : "unknown";
      return {
        status: hcStatus,
        httpStatus: hcRes.status,
        latencyMs,
        coldStartDetected: isCold,
        rootMetadataDisabled: true,
        note: hcStatus === "healthy"
          ? "REST _health_check probe succeeded (root OpenAPI metadata disabled via PGRST126)"
          : `REST _health_check fallback returned HTTP ${hcRes.status}; endpoint health is not verified`,
      };
    }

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
 * বাংলা মন্তব্য (#1032): সাব-প্রোব ও ফ্রি-টিয়ার সীমার সৎ রোলআপ —
 * যেকোনো সাব-প্রোব `healthy` না হলে টপ-লেভেল `healthy: false`, `status: "degraded"`,
 * এবং `freeTierStatus.healthy = false` নিশ্চিত করা হয় যাতে মিথ্যা সবুজ সিগন্যাল না যায়।
 */
export function evaluateDeepHealthRollup(
  probes: Record<string, { status?: string; [k: string]: unknown }>,
  freeTierStatus: { healthy: boolean; warnings: string[]; breaches: string[] },
) {
  const degradedProbes: string[] = [];
  for (const [name, probe] of Object.entries(probes)) {
    const st = probe?.status ?? "unknown";
    if (st !== "healthy") {
      degradedProbes.push(`${name}:${st}`);
    }
  }
  if (degradedProbes.length > 0) {
    freeTierStatus.healthy = false;
    for (const dp of degradedProbes) {
      const msg = `Subsystem probe not healthy (${dp})`;
      if (!freeTierStatus.breaches.includes(msg)) {
        freeTierStatus.breaches.push(msg);
      }
    }
  }
  if (freeTierStatus.breaches.length > 0) {
    freeTierStatus.healthy = false;
  }
  const healthy = degradedProbes.length === 0 && freeTierStatus.healthy;
  return {
    healthy,
    status: healthy ? ("healthy" as const) : ("degraded" as const),
    degradedProbes,
  };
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

      // 4. Devtools runner-launch probe (#2760 — runbook ধাপ ৩)। ভাঙা/বাসি রানার
      //    নীরবে ২০০-টুল census ঢেকে রাখতে পারবে না: এই probe সৎ status
      //    (healthy/degraded/unhealthy) দেয় এবং #1032 rollup-এ গণনা হয়।
      //    সস্তা লঞ্চ-স্মোক (--version) — health কল-প্রতি পূর্ণ ব্রাউজার spawn নয়।
      try {
        results.probes.devtools = probeDevtoolsRunner();
      } catch (err) {
        results.probes.devtools = {
          status: "unhealthy",
          reason: `devtools runner probe threw: ${err instanceof Error ? err.message : String(err)}`,
        };
      }

      // 5. Overall System & Free Tier Health Rollup (#1032: sub-probe failure must set top-level healthy=false)
      const rollup = evaluateDeepHealthRollup(results.probes, results.freeTierStatus);
      results.healthy = rollup.healthy;
      results.status = rollup.status;
      results.degradedProbes = rollup.degradedProbes;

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
