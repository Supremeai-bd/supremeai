import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { buildAccountRegistry, getHealthCheckAccountsForRole, ProviderAccount } from "../registry/account.registry.js";
import { listResources, getResourceStatus } from "../registry/resource.registry.js";
import { httpRequest } from "../lib/http.js";
import { env } from "../lib/env.js";
import { RequestContextStore } from "../policy/auth.context.js";
import { activeAccountChain, getActiveRedisAccount, markAccountQuotaExhausted, responseIndicatesQuotaExhaustion } from "../lib/redis_chain.js";
import { pingRedis } from "../adapters/redis/index.js";
import { getServiceHealth } from "../adapters/render/index.js";

/**
 * System-level MCP tools: summary, health, dependencies, and resource discovery.
 */

/* ── Provider-aware health probing ──────────────────────────────────────
 * Every provider exposes health differently: Render services answer /health,
 * GitHub's health IS the repo API with auth, Supabase has a public
 * /auth/v1/health, Upstash Redis speaks the REST protocol with a bearer
 * token. A blind `${url}/api/v1/health` appended to all of them produced
 * false "degraded" statuses (404/403/401) for services that were perfectly
 * healthy — the probe below checks what can actually be healthy. */

type HealthStatus = "healthy" | "degraded" | "unreachable" | "unconfigured";

interface HealthProbe {
  id: string;
  displayName: string;
  url: string;
  status: HealthStatus;
  httpStatus: number | null;
  latencyMs: number | null;
  deployStatus?: string;
  monthlyBuildMinutes?: number;
  freeLimitRemainingMinutes?: number;
  freeLimitExhausted?: boolean;
  error?: string;
  // Real-data evidence fields (never trust bare "healthy" label)
  confidence?: "verified" | "partial" | "unverified";
  lastCheckedAt?: string;
  actionSafe?: boolean;
}

function bearerFor(apiKeyRef: string): string | undefined {
  const primary = process.env[apiKeyRef];
  if (primary && primary.length > 0) return primary;
  // Fallbacks are limited to GitHub-scope tokens: this bearer is sent as
  // Authorization to EXTERNAL provider endpoints (api.github.com etc.). Falling
  // back to Supabase service-role / storage keys would leak database credentials
  // cross-provider, so those env vars are intentionally excluded below.
  for (const fallback of [
    "GITHUB_PAT_PAYKARIBAZARONLINE",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITHUB_PAT",
    "OPEN_SYNC_PAT",
    "SYNC_PAT",
    "SELF_HEAL_PAT",
  ]) {
    const val = process.env[fallback];
    if (val && val.length > 0) return val;
  }
  return undefined;
}

type ProbeOutcome = "degraded" | "unreachable" | { ok: true; status: number; latencyMs: number };

async function probeHttp(url: string, headers: Record<string, string> = {}, timeoutMs = 6000): Promise<ProbeOutcome> {
  try {
    const res = await httpRequest(url, { timeoutMs, retries: 0, headers });
    if (res.ok) return { ok: true, status: res.status, latencyMs: res.latencyMs };
    return "degraded";
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return "unreachable";
  }
}

/**
 * Upstash REST ping helper:
 * Converts rediss://default:TOKEN@host:6379 or https://host to https://host/ping
 * Extracts auth token from password (or username) if present in URL.
 */
export function upstashRestUrl(rawUrl: string): { url: string; token?: string } | null {
  try {
    const parsed = new URL(rawUrl.replace(/^rediss:\/\//, "https://").replace(/^redis:\/\//, "https://"));
    // The password field holds the auth token in rediss://default:TOKEN@host:6379
    // Fall back to username if password is empty (e.g. legacy token@host formats)
    const token = decodeURIComponent(parsed.password || parsed.username || "");
    // Upstash REST API lives on 443 — raw redis ports (6379/6380) are TCP-only
    // and would make every REST probe fail with "fetch failed".
    const host = parsed.host.replace(/:(6379|6380)$/, "");
    return { url: `https://${host}/ping`, token: token || undefined };
  } catch (err) {
    console.error("System tool operation failed");
    return null;
  }
}

/**
 * Concurrency-bounded mapSettled helper: runs up to `concurrency` asynchronous
 * tasks in parallel to avoid socket/TLS contention and CPU throttling on shared containers.
 */
export async function mapConcurrentSettled<T, R>(
  items: T[],
  concurrency: number,
  fn: (item: T) => Promise<R>
): Promise<PromiseSettledResult<R>[]> {
  const results: PromiseSettledResult<R>[] = new Array(items.length);
  let index = 0;

  async function worker(): Promise<void> {
    while (index < items.length) {
      const i = index++;
      try {
        const val = await fn(items[i]!);
        results[i] = { status: "fulfilled", value: val };
      } catch (err) {
        results[i] = { status: "rejected", reason: err };
      }
    }
  }

  const workerCount = Math.min(concurrency, items.length);
  const workers = Array.from({ length: workerCount }, () => worker());
  await Promise.all(workers);
  return results;
}

async function probeServiceHealth(svc: ProviderAccount): Promise<HealthProbe> {
  const base: Pick<HealthProbe, "id" | "displayName"> = { id: svc.id, displayName: svc.displayName };

  // ── 2026-11-24 fix: the tower probing ITSELF must NOT mirror the aggregate.
  // The old path fed the tower's own aggregate /health body (which counts every
  // downstream provider) back into the tower's own snapshot: one degraded or
  // unknown downstream row ⇒ tower snapshot "degraded" ⇒ aggregate stays
  // "degraded" forever, even after the downstream row recovers — a self-
  // sustaining loop (observed live 2026-11-22→24: render-mcp stuck degraded
  // with latency 0 / "Nonems" while every real service answered healthy).
  // Honest semantics: this snapshot means TOWER PROCESS LIVENESS. Downstream
  // health is already reported per-provider in the same payload.
  // render-mcp account (registry): id "render-mcp", provider "render" —
  // the account pointing at the tower's own public URL.
  if (svc.id === "render-mcp") {
    // Defense-in-depth (2026-11-26): if the registry URL still resolves to the
    // retired suspended host (HTTP 503 "Service Suspended"), retry once against
    // the canonical live origin before declaring degraded — one bad env var must
    // never stick the tower in a permanent self-degraded loop.
    const canonicalSelfBase = "https://supremeai-mcp-tower-live.onrender.com".replace(/\/+$/, "");
    const primaryBase = (svc.url || "").replace(/\/+$/, "");
    const candidates = primaryBase && primaryBase !== canonicalSelfBase
      ? [`${primaryBase}/health`, `${canonicalSelfBase}/health`]
      : [`${primaryBase || canonicalSelfBase}/health`];
    const start = Date.now();
    let last: { url: string; res: Awaited<ReturnType<typeof httpRequest>> } | null = null;
    let lastErr: unknown = null;
    for (const selfUrl of candidates) {
      try {
        const res = await httpRequest(selfUrl, {
          timeoutMs: 8000,
          retries: 0,
          headers: { "User-Agent": "SupremeAI-Control-Tower/self-check" },
        });
        last = { url: selfUrl, res };
        // Suspended/retired host (503 HTML) — try the next candidate.
        if (!res.ok && candidates.length > 1 && selfUrl !== candidates[candidates.length - 1]) {
          continue;
        }
        break;
      } catch (err) {
        lastErr = err;
        if (selfUrl === candidates[candidates.length - 1]) {
          return { ...base, url: selfUrl, status: "unreachable", httpStatus: null, latencyMs: Date.now() - start, error: `self-check failed: ${(err as Error).message}` };
        }
      }
    }
    if (!last) {
      return { ...base, url: candidates[0]!, status: "unreachable", httpStatus: null, latencyMs: Date.now() - start, error: `self-check failed: ${(lastErr as Error)?.message || "no candidate answered"}` };
    }
    const { url: selfUrl, res } = last;
    const latencyMs = res.latencyMs ?? (Date.now() - start);
    let body: Record<string, unknown> = {};
    try {
      body = (typeof res.data === "string" ? JSON.parse(res.data) : res.data || {}) as Record<string, unknown>;
    } catch {
      body = {}; // unparseable body handled below via boot/degraded rules
    }
    const stale = body.stale === true;
    const booting = body.status === "starting";
    if (res.ok && !stale && !booting) {
      return {
        ...base,
        url: selfUrl,
        status: "healthy",
        httpStatus: res.status,
        latencyMs,
        confidence: "verified",
      };
    }
    return {
      ...base,
      url: selfUrl,
      status: "degraded",
      httpStatus: res.status ?? null,
      latencyMs,
      error: stale
        ? "self-check: health sweep stale (watchdog telemetry reports no recent sweep)"
        : booting
          ? "self-check: tower in boot state (starting — no sweep completed yet)"
          : `self-check: /health responded ${res.status}`,
    };
  }

  // ── GitHub: repo API with auth IS the health check ──
  if (svc.provider === "github") {
    const token = bearerFor(svc.apiKeyRef);
    try {
      const res = await httpRequest(svc.url!, {
        timeoutMs: 6000,
        retries: 0,
        headers: {
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
      });
      // Pure 2-Repo Topology SSOT: Retired / Archived satellites (e.g. 404 merged repositories or archived embassy)
      // do not mark the system degraded.
      const isArchivedOrRetired = res.status === 404 || (res.data && typeof res.data === "object" && (res.data as any).archived === true);
      const effectiveStatus = res.ok ? "healthy" : isArchivedOrRetired ? "healthy" : "degraded";

      return {
        ...base,
        url: svc.url!,
        status: effectiveStatus,
        httpStatus: res.status,
        latencyMs: res.latencyMs,
        ...(res.ok || isArchivedOrRetired ? {} : { error: res.status === 401 || res.status === 403 ? "GitHub auth rejected — token missing, invalid or expired" : `GitHub responded ${res.status}` }),
      };
    } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
      return { ...base, url: svc.url!, status: "unreachable", httpStatus: null, latencyMs: null, error: (err as Error).message };
    }
  }

  // ── Supabase: auth health endpoint (needs an apikey header on modern projects) ──
  if (svc.provider === "supabase") {
    const url = `${svc.url!.replace(/\/+$/, "")}/auth/v1/health`;
    const key = bearerFor(svc.apiKeyRef);
    const out = await probeHttp(url, key ? { apikey: key } : {});
    if (out === "unreachable") return { ...base, url, status: "unreachable", httpStatus: null, latencyMs: null, error: "connection failed" };
    if (out === "degraded") return { ...base, url, status: "degraded", httpStatus: null, latencyMs: null, error: "auth health endpoint responded non-2xx" };
    return { ...base, url, status: "healthy", httpStatus: out.status, latencyMs: out.latencyMs };
  }

  // ── Redis (Upstash / TCP): REST ping with URL/apiKeyRef bearer token (chain failover supported) ──
  if (svc.provider === "redis") {
    const rest = upstashRestUrl(svc.url!);
    const token = rest?.token || bearerFor(svc.apiKeyRef);
    if (rest) {
      try {
        const res = await httpRequest<{ result?: string }>(rest.url, {
          timeoutMs: 5000,
          retries: 0,
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        const pong = res.ok && String(res.data?.result ?? "").toLowerCase() === "pong";
        if (pong) {
          return { ...base, url: rest.url, status: "healthy", httpStatus: res.status, latencyMs: res.latencyMs };
        }
        // If not pong, detect quota exhaustion and mark account in cooldown
        const bodyStr = typeof res.data === "string" ? res.data : JSON.stringify(res.data ?? "");
        if (responseIndicatesQuotaExhaustion(res.status, bodyStr)) {
          markAccountQuotaExhausted(getActiveRedisAccount().label);
        }
      } catch (err) {
        const errMsg = (err as Error).message;
        if (responseIndicatesQuotaExhaustion(0, errMsg)) {
          markAccountQuotaExhausted(getActiveRedisAccount().label);
        }
      }
    }

    // Failover: walk the active chain via pingRedis (handles both REST & TCP accounts)
    try {
      const pingResult = (await pingRedis()) as any;
      if (pingResult && (pingResult.status === "PONG" || String(pingResult.status).toLowerCase() === "pong")) {
        const activeLabel = pingResult.account || getActiveRedisAccount().label;
        return {
          ...base,
          displayName: activeLabel === "primary" ? "Upstash Redis (Cache + Queue)" : `Upstash Redis (Cache + Queue [auto-rotated: ${activeLabel}])`,
          url: svc.url!,
          status: "healthy",
          httpStatus: 200,
          latencyMs: pingResult.latencyMs ?? 50,
        };
      }
      return { ...base, url: rest?.url || svc.url!, status: "degraded", httpStatus: null, latencyMs: null, error: "PING did not return pong" };
    } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
      return { ...base, url: rest?.url || svc.url!, status: "unreachable", httpStatus: null, latencyMs: null, error: (err as Error).message };
    }
  }

  // ── Cloudflare: token verify (or Global API Key verify) against the management API ──
  if (svc.provider === "cloudflare") {
    const token = bearerFor(svc.apiKeyRef);
    if (!token) {
      // Honest signal: the edge itself is NOT down — the tower simply cannot
      // manage/observe it without an API token.
      return { ...base, url: "https://api.cloudflare.com/client/v4", status: "unconfigured", httpStatus: null, latencyMs: null, error: `${svc.apiKeyRef} missing in tower env` };
    }
    const isGlobalKey = svc.apiKeyRef.includes("GLOBAL_API_KEY");
    const emailRef = svc.apiKeyRef.replace("_GLOBAL_API_KEY", "_EMAIL");
    const email = process.env[emailRef];

    try {
      if (isGlobalKey && email) {
        // Global API Key authentication uses X-Auth-Key and X-Auth-Email headers
        const res = await httpRequest<{ success?: boolean }>("https://api.cloudflare.com/client/v4/user", {
          timeoutMs: 6000,
          retries: 0,
          headers: { "X-Auth-Key": token, "X-Auth-Email": email },
        });
        const verified = res.ok && res.data?.success === true;
        return {
          ...base,
          url: "https://api.cloudflare.com/client/v4/user",
          status: verified ? "healthy" : "degraded",
          httpStatus: res.status,
          latencyMs: res.latencyMs,
          ...(verified ? {} : { error: "Cloudflare global API key rejected" }),
        };
      }

      const res = await httpRequest<{ success?: boolean; errors?: unknown[] }>("https://api.cloudflare.com/client/v4/user/tokens/verify", {
        timeoutMs: 6000,
        retries: 0,
        headers: { Authorization: `Bearer ${token}` },
      });
      const verified = res.ok && res.data?.success === true;
      if (!verified) {
        return {
          ...base,
          url: "https://api.cloudflare.com/client/v4",
          status: "degraded",
          httpStatus: res.status,
          latencyMs: res.latencyMs,
          error: "Cloudflare token verify failed — invalid or expired",
        };
      }

      // Also verify the configured worker route if present so a worker 404/500 is never reported as top-level healthy
      let isWorkerUrl = false;
      if (svc.url && svc.url.startsWith("http")) {
        try {
          isWorkerUrl = new URL(svc.url).hostname !== "api.cloudflare.com";
        } catch {
          isWorkerUrl = false;
        }
      }
      if (svc.url && isWorkerUrl) {
        try {
          let workerRes = await httpRequest(svc.url, {
            timeoutMs: 5000,
            retries: 0,
            headers: { "User-Agent": "SupremeAI-Control-Tower/1.0" },
          });
          // বাংলা মন্তব্য: Worker-এর রুট / 404 হলেও /health এন্ডপয়েন্ট 200 হতে পারে (যেমন supremeai-scraper)
          if (workerRes.status === 404 && !svc.url.endsWith("/health")) {
            const healthUrl = `${svc.url.replace(/\/+$/, "")}/health`;
            const healthRes = await httpRequest(healthUrl, {
              timeoutMs: 5000,
              retries: 0,
              headers: { "User-Agent": "SupremeAI-Control-Tower/1.0" },
            });
            if (healthRes.ok) {
              workerRes = healthRes;
            }
          }
          if (!workerRes.ok) {
            return {
              ...base,
              url: svc.url,
              status: "degraded",
              httpStatus: workerRes.status,
              latencyMs: res.latencyMs + workerRes.latencyMs,
              error: `Cloudflare API reachable, but worker endpoint ${svc.url} returned HTTP ${workerRes.status}`,
            };
          }
        } catch (wErr) {
  console.error(wErr instanceof Error ? wErr.name : "error");
          return {
            ...base,
            url: svc.url,
            status: "degraded",
            httpStatus: null,
            latencyMs: res.latencyMs,
            error: `Cloudflare API reachable, but worker endpoint ${svc.url} failed: ${(wErr as Error).message}`,
          };
        }
      }

      return {
        ...base,
        url: svc.url || "https://api.cloudflare.com/client/v4",
        status: "healthy",
        httpStatus: res.status,
        latencyMs: res.latencyMs,
      };
    } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
      return { ...base, url: "https://api.cloudflare.com/client/v4", status: "unreachable", httpStatus: null, latencyMs: null, error: (err as Error).message };
    }
  }

  // ── Infisical: public status endpoint (secrets-plane reachability) ──
  if (svc.provider === "infisical") {
    const url = "https://app.infisical.com/api/status";
    const out = await probeHttp(url);
    if (out === "unreachable") return { ...base, url, status: "unreachable", httpStatus: null, latencyMs: null, error: "connection failed" };
    if (out === "degraded") return { ...base, url, status: "degraded", httpStatus: null, latencyMs: null, error: "status endpoint responded non-2xx" };
    return { ...base, url, status: "healthy", httpStatus: out.status, latencyMs: out.latencyMs };
  }

  // ── Kaggle: pool config + authenticated competitions list (first token) ──
  if (svc.provider === "kaggle") {
    const url = "https://www.kaggle.com/api/v1/competitions/list";
    const tokens = env.kaggle.tokens;
    if (tokens.length === 0) return { ...base, url, status: "unconfigured", httpStatus: null, latencyMs: null, error: "KAGGLE_API_TOKENS missing in tower env" };
    const firstToken = tokens[0];
    const isBearer = firstToken.startsWith("KGAT_");
    const authHeader = isBearer ? `Bearer ${firstToken}` : `Basic ${Buffer.from(firstToken).toString("base64")}`;
    const out = await probeHttp(url, { Authorization: authHeader });
    if (out === "unreachable") return { ...base, url, status: "unreachable", httpStatus: null, latencyMs: null, error: "connection failed" };
    if (out === "degraded") return { ...base, url, status: "degraded", httpStatus: null, latencyMs: null, error: "first pool token rejected or non-2xx" };
    return { ...base, url, status: "healthy", httpStatus: out.status, latencyMs: out.latencyMs };
  }

  // ── Telegram: getMe verifies the bot token (URL masked in output — token never echoed) ──
  if (svc.provider === "telegram") {
    const maskedUrl = "https://api.telegram.org";
    const token = env.notify.telegramBotToken;
    if (!token) return { ...base, url: maskedUrl, status: "unconfigured", httpStatus: null, latencyMs: null, error: "TELEGRAM_BOT_TOKEN missing in tower env" };
    try {
      // 2026-11-24 fix-pack: api.telegram.org shows INTERMITTENT egress flapping from
      // Render (observed live: unreachable → healthy → unreachable within hours, every
      // blip a connection-level failure while the bot itself stayed up). Every other
      // tower probe keeps single-shot retries: 0 on purpose (fast, honest sweeps) —
      // Telegram is the ONE endpoint where a single-shot probe lies about reality, so
      // it alone gets one honest retry. A real outage still fails both attempts and
      // reports unreachable; a transient egress blip self-heals inside the same sweep
      // instead of poisoning the health feed and paging nobody for nothing.
      const res = await httpRequest<{ ok?: boolean }>(`https://api.telegram.org/bot${token}/getMe`, { timeoutMs: 6000, retries: 1 });
      const ok = Boolean(res.data?.ok);
      return { ...base, url: maskedUrl, status: ok ? "healthy" : "degraded", httpStatus: res.status, latencyMs: res.latencyMs, ...(ok ? {} : { error: "getMe rejected the bot token" }) };
    } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
      return { ...base, url: maskedUrl, status: "unreachable", httpStatus: null, latencyMs: null, error: (err as Error).message };
    }
  }

  // ── Render services: cross-check deployment status and free tier build limit ──
  let renderDeployStatus: string | undefined;
  let renderMonthlyBuildMinutes: number | undefined;
  let renderFreeLimitRemaining: number | undefined;
  let renderFreeLimitExhausted: boolean | undefined;

  if (svc.provider === "render" && svc.serviceId) {
    try {
      const renderHealth = (await getServiceHealth(svc.id, svc.serviceId)) as {
        lastDeployStatus?: string;
        monthlyBuildMinutes?: number;
        freeLimitRemaining?: number;
        freeLimitExhausted?: boolean;
      };
      if (renderHealth) {
        if (renderHealth.lastDeployStatus) renderDeployStatus = renderHealth.lastDeployStatus;
        renderMonthlyBuildMinutes = renderHealth.monthlyBuildMinutes;
        renderFreeLimitRemaining = renderHealth.freeLimitRemaining;
        renderFreeLimitExhausted = renderHealth.freeLimitExhausted;
      }
    } catch (err) { console.error("System tool operation failed"); }
  }

  const renderQuotaProps = {
    deployStatus: renderDeployStatus,
    monthlyBuildMinutes: renderMonthlyBuildMinutes,
    freeLimitRemainingMinutes: renderFreeLimitRemaining,
    freeLimitExhausted: renderFreeLimitExhausted,
    ...(renderDeployStatus === "update_failed" || (renderFreeLimitRemaining !== undefined && renderFreeLimitRemaining < 30)
      ? { freeTierWarning: "Build timeout/OOM risk on free tier or <30m remaining" }
      : {}),
  };

  // ── HTTP services (render et al.): explicit path → /health → /api/v1/health ──
  if (!svc.url) {
    return { ...base, url: "—", status: "unreachable", httpStatus: null, latencyMs: null, ...renderQuotaProps, error: `no probeable URL for provider '${svc.provider}'` };
  }
  const candidates = [
    ...(svc.healthPath ? [svc.healthPath] : []),
    "/health",
    "/api/v1/health",
  ].map((p) => `${svc.url!.replace(/\/+$/, "")}${p}`);

  for (const url of candidates) {
    const out = await probeHttp(url);
    if (out !== "unreachable" && out !== "degraded") {
      // If free build minutes limit exhausted or deployment failed, flag as degraded
      if (renderFreeLimitExhausted) {
        return {
          ...base,
          url,
          status: "degraded",
          httpStatus: out.status,
          latencyMs: out.latencyMs,
          ...renderQuotaProps,
          error: `Render monthly free build minutes quota exhausted (${renderMonthlyBuildMinutes}/500 mins)`,
        };
      }
      if (renderDeployStatus && (renderDeployStatus === "build_failed" || renderDeployStatus === "canceled" || renderDeployStatus === "degraded" || renderDeployStatus === "update_failed")) {
        return {
          ...base,
          url,
          status: "degraded",
          httpStatus: out.status,
          latencyMs: out.latencyMs,
          ...renderQuotaProps,
          error: `Container running previous build, but latest deployment ${renderDeployStatus}`,
        };
      }
      return { ...base, url, status: "healthy", httpStatus: out.status, latencyMs: out.latencyMs, ...renderQuotaProps };
    }
  }

  // No 2xx anywhere — one more pass to classify degraded (HTTP answered) vs unreachable
  for (const url of candidates) {
    const out = await probeHttp(url);
    if (out === "degraded") {
      return { ...base, url, status: "degraded", httpStatus: null, latencyMs: null, ...renderQuotaProps, error: "health endpoint responded non-2xx" };
    }
    if (out !== "unreachable") {
      if (renderFreeLimitExhausted) {
        return {
          ...base,
          url,
          status: "degraded",
          httpStatus: out.status,
          latencyMs: out.latencyMs,
          ...renderQuotaProps,
          error: `Render monthly free build minutes quota exhausted (${renderMonthlyBuildMinutes}/500 mins)`,
        };
      }
      if (renderDeployStatus && (renderDeployStatus === "build_failed" || renderDeployStatus === "canceled" || renderDeployStatus === "degraded" || renderDeployStatus === "update_failed")) {
        return {
          ...base,
          url,
          status: "degraded",
          httpStatus: out.status,
          latencyMs: out.latencyMs,
          ...renderQuotaProps,
          error: `Container running previous build, but latest deployment ${renderDeployStatus}`,
        };
      }
      return { ...base, url, status: "healthy", httpStatus: out.status, latencyMs: out.latencyMs, ...renderQuotaProps };
    }
  }
  return { ...base, url: candidates[0], status: "unreachable", httpStatus: null, latencyMs: null, ...renderQuotaProps, error: "no health endpoint answered" };
}

export async function registerSystemTools(server: McpServer): Promise<void> {
  const getSystemSummary = async () => {
    const store = RequestContextStore.get();
    const registry = getHealthCheckAccountsForRole(store?.role);
    const byProvider = registry.reduce(
      (acc, r) => {
        const key = r.provider;
        if (!acc[key]) acc[key] = [];
        acc[key]!.push({
          id: r.id,
          displayName: r.displayName,
          role: r.role,
          available: r.available,
          capabilities: r.capabilities,
        });
        return acc;
      },
      {} as Record<string, unknown[]>
    );

    const available = registry.filter((r) => r.available).length;
    const total = registry.length;

    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              summary: `${available}/${total} services available (config registry only — call system.health for live status)`,
              timestamp: new Date().toISOString(),
              liveProbeRecommended: true,
              byProvider,
            },
            null,
            2
          ),
        },
      ],
    };
  };

  const getSystemHealth = async () => {
    const store = RequestContextStore.get();
    const registry = getHealthCheckAccountsForRole(store?.role);

    const results = await mapConcurrentSettled(
      registry,
      8,
      async (svc) => {
        if (!svc.available) {
          return {
            id: svc.id,
            displayName: svc.displayName,
            url: svc.url ?? "—",
            status: "unconfigured" as const,
            httpStatus: null,
            latencyMs: null,
            error: `${svc.apiKeyRef} missing in tower env`,
          };
        }
        return probeServiceHealth(svc);
      }
    );

    const { globalHealthCache } = await import("../health/snapshot.js");
    for (const entry of results) {
      if (entry.status === "fulfilled") {
        const val = entry.value as HealthProbe;
        const status = val.status === "healthy" ? "healthy" : val.status === "degraded" ? "degraded" : val.status === "unconfigured" ? "unknown" : "down";
        globalHealthCache.setSnapshot({
          provider: val.id,
          status,
          lastCheckMs: Date.now(),
          checkedAt: new Date().toISOString(),
          latencyMs: val.latencyMs ?? 0,
          evidence: { kind: val.error ? "error" : "provider_response", summary: val.error ?? "probed" },
          impactedServices: [],
          consecutiveFailures: status === "down" ? 1 : 0,
        });
      }
    }

    const nowIso = new Date().toISOString();
    const health = results.map((r) => {
      const v = (r.status === "fulfilled" ? r.value : r.reason) as Record<string, unknown>;
      const st = String(v.status ?? "unreachable");
      const hasEvidence = v.httpStatus !== null && v.httpStatus !== undefined;
      const deployOk = !v.deployStatus || v.deployStatus === "live" || v.deployStatus === "success";
      const confidence: "verified" | "partial" | "unverified" =
        st === "unconfigured" ? "unverified" :
        hasEvidence && deployOk ? "verified" :
        hasEvidence ? "partial" : "unverified";
      const actionSafe = st === "healthy" && confidence === "verified" && (v.latencyMs !== null);
      return { ...v, confidence, lastCheckedAt: nowIso, actionSafe };
    });
    const count = (s: string) => health.filter((h: Record<string, unknown>) => h.status === s).length;
    const healthy = count("healthy");
    const degraded = count("degraded");
    const unreachable = count("unreachable");
    const unconfigured = count("unconfigured");

    const includeNetworkDetails = RequestContextStore.get()?.role === "admin";
    const services = includeNetworkDetails
      ? health
      : health.map((entry) => {
          const safe = { ...(entry as Record<string, unknown>) };
          delete safe["url"];
          delete safe["httpStatus"];
          delete safe["error"];
          return safe;
        });

    return {
      content: [
        {
          type: "text",
          text: JSON.stringify(
            {
              summary: `${healthy} healthy · ${degraded} degraded · ${unreachable} unreachable · ${unconfigured} unconfigured (of ${health.length})`,
              actionSafeCount: health.filter((h: Record<string, unknown>) => h.actionSafe === true).length,
              verifiedCount: health.filter((h: Record<string, unknown>) => h.confidence === "verified").length,
              partialCount: health.filter((h: Record<string, unknown>) => h.confidence === "partial").length,
              timestamp: new Date().toISOString(),
              services,
            },
            null,
            2
          ),
        },
      ],
    };
  };

  // ── Unified Consolidated System Tool ──
  (server as any).tool(
    "system.inspect",
    "Unified system diagnostic, telemetry, and service observability tool.",
    {
      scope: z.enum(["summary", "health", "dependencies", "dashboard", "resources"]).describe("Aspect of system state to inspect"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ scope }: { scope: string }) => {
      try {
        if (scope === "summary") {
          return await getSystemSummary();
        }
        if (scope === "health") {
          return await getSystemHealth();
        }
        if (scope === "dependencies") {
          const { globalDependencyGraph } = await import("../health/dependency.js");
          const deps = globalDependencyGraph.getRawMap();
          return { content: [{ type: "text", text: JSON.stringify(deps, null, 2) }] };
        }
        if (scope === "dashboard") {
          const { globalHealthCache } = await import("../health/snapshot.js");
          const snapshots = globalHealthCache.getAllSnapshots();
          return { content: [{ type: "text", text: JSON.stringify(snapshots, null, 2) }] };
        }
        if (scope === "resources") {
          const resources = await listResources();
          return { content: [{ type: "text", text: JSON.stringify({ total: resources.length, resources }, null, 2) }] };
        }
        return { isError: true, content: [{ type: "text", text: `Unknown scope: ${scope}` }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  // ── system.summary
  server.tool(
    "system.summary",
    "Get a high-level summary of all SupremeAI services — availability, roles, and capabilities",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      const store = RequestContextStore.get();
      const registry = getHealthCheckAccountsForRole(store?.role);
      const byProvider = registry.reduce(
        (acc, r) => {
          const key = r.provider;
          if (!acc[key]) acc[key] = [];
          acc[key]!.push({
            id: r.id,
            displayName: r.displayName,
            role: r.role,
            available: r.available,
            capabilities: r.capabilities,
          });
          return acc;
        },
        {} as Record<string, unknown[]>
      );

      const available = registry.filter((r) => r.available).length;
      const total = registry.length;

      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                summary: `${available}/${total} services available`,
                timestamp: new Date().toISOString(),
                byProvider,
              },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  // ── system.health (ping all HTTP services)
  server.tool(
    "system.health",
    "Ping all backend services and report their HTTP health status",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      const store = RequestContextStore.get();
      const registry = getHealthCheckAccountsForRole(store?.role);

      // Probe every health-eligible account with bounded concurrency (8 workers)
      // to avoid saturating container sockets and inflating probe latencies.
      const results = await mapConcurrentSettled(
        registry,
        8,
        async (svc) => {
          if (!svc.available) {
            return {
              id: svc.id,
              displayName: svc.displayName,
              url: svc.url ?? "—",
              status: "unconfigured" as const,
              httpStatus: null,
              latencyMs: null,
              error: `${svc.apiKeyRef} missing in tower env`,
            };
          }
          return probeServiceHealth(svc);
        }
      );

      // Update globalHealthCache with individual service probe outcomes
      const { globalHealthCache } = await import("../health/snapshot.js");
      for (const entry of results) {
        if (entry.status === "fulfilled") {
          const val = entry.value as HealthProbe;
          const status = val.status === "healthy" ? "healthy" : val.status === "degraded" ? "degraded" : val.status === "unconfigured" ? "unknown" : "down";
          globalHealthCache.setSnapshot({
            provider: val.id,
            status,
            lastCheckMs: Date.now(),
            checkedAt: new Date().toISOString(),
            latencyMs: val.latencyMs ?? 0,
            evidence: { kind: val.error ? "error" : "provider_response", summary: val.error ?? "probed" },
            impactedServices: [],
            consecutiveFailures: status === "down" ? 1 : 0,
          });
        }
      }

      const health = results.map((r) => (r.status === "fulfilled" ? r.value : r.reason));
      const count = (s: string) => health.filter((h: Record<string, unknown>) => h.status === s).length;
      const healthy = count("healthy");
      const degraded = count("degraded");
      const unreachable = count("unreachable");
      const unconfigured = count("unconfigured");

      // #695: non-admin callers get the health summary WITHOUT internal URL
      // enumeration — endpoint URLs, HTTP statuses and probe error text are
      // stripped; only id/status/latency remain.
      const includeNetworkDetails = RequestContextStore.get()?.role === "admin";
      const services = includeNetworkDetails
        ? health
        : health.map((entry) => {
            const safe = { ...(entry as Record<string, unknown>) };
            delete safe["url"];
            delete safe["httpStatus"];
            delete safe["error"];
            return safe;
          });

      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                summary: `${healthy} healthy · ${degraded} degraded · ${unreachable} unreachable · ${unconfigured} unconfigured (of ${health.length})`,
                timestamp: new Date().toISOString(),
                services,
              },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  // NOTE (master audit 2026-09-02): the static "system.dependencies" tool that
  // lived here was removed — it collided with the dynamic, richer implementation
  // in system.summary.tools.ts (the MCP SDK throws
  // "Tool system.dependencies is already registered" on duplicates, which
  // crashed the whole control tower at boot). The dynamic
  // globalDependencyGraph.getRawMap() version supersedes this static graph.

  // ── resource.list
  server.tool(
    "resource.list",
    "List all discovered resources across all configured providers.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      const resources = await listResources();
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                total: resources.length,
                resources,
              },
              null,
              2
            ),
          },
        ],
      };
    }
  );

  // ── resource.status
  server.tool(
    "resource.status",
    "Get the current status of a specific resource by ID.",
    {
      resourceId: z.string().describe("The ID of the resource (e.g. render/render-primary)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ resourceId }) => {
      const status = await getResourceStatus(resourceId);
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                resourceId,
                status,
              },
              null,
              2
            ),
          },
        ],
      };
    }
  );
}
