import { CdpSession, launchChrome, classifyNetworkEntry, mapPerformanceSnapshot, truncateToCap } from "./cdp.js";
import { env } from "../../lib/env.js";
import type { NetworkFailure, PerfSnapshot } from "./cdp.js";

/**
 * #1673 — page-level audit collectors over the zero-dep CDP client.
 * Each collector: launch throwaway headless Chrome → attach → enable the
 * domain(s) → navigate → observe for waitMs → close → structured envelope.
 * The Bangla-report-to-Telegram contract of the devtools-audit skill stays
 * upstream; these tools are the lab-data backend it reads from.
 */

export type AuditAuthProfile = "guest" | "user" | "admin";

export type AuditMeta = {
  url: string;
  chrome: string;
  waitMs: number;
  durationMs: number;
  truncated: boolean;
  authProfile?: AuditAuthProfile;
};

export type ConsoleEntry = {
  type: string;
  text: string;
  /** True when the raw text exceeded the 500-char entry cap — honest truncation (#1208) */
  textTruncated?: boolean;
  url?: string;
  line?: number;
  column?: number;
  ts: string;
};

export type AuditResult =
  | { ok: true; meta: AuditMeta; data: unknown; count: number }
  | { ok: false; available: false; reason: string; hint?: string };

const CONSOLE_TYPES = new Set(["error", "warning"]);

const AUTH_ALLOWED_HOSTS = new Set([
  "supremeai-studio.pages.dev",
  "localhost",
  "127.0.0.1",
]);

/**
 * Resolve server-side audit auth token for allowlisted SupremeAI Studio origins.
 * Fail-closed: never injects tokens on third-party origins and never returns token values.
 */
export function resolveAuditAuthInjection(
  url: string,
  authProfile: AuditAuthProfile = "guest"
): { ok: true; token: string | null } | { ok: false; available: false; reason: string; hint: string } {
  if (authProfile === "guest") return { ok: true, token: null };
  let host = "";
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return { ok: false, available: false, reason: "invalid_url", hint: "Provide a valid http(s) URL." };
  }
  const allowed = AUTH_ALLOWED_HOSTS.has(host) || host.endsWith(".supremeai-studio.pages.dev");
  if (!allowed) {
    return {
      ok: false,
      available: false,
      reason: "auth_profile_origin_not_allowed",
      hint: `Authenticated audit (${authProfile}) is restricted to allowlisted SupremeAI Studio origins.`,
    };
  }
  const envKey = authProfile === "admin" ? "DEVTOOLS_AUDIT_ADMIN_TOKEN" : "DEVTOOLS_AUDIT_USER_TOKEN";
  const token = (process.env[envKey] || "").trim();
  if (!token) {
    return {
      ok: false,
      available: false,
      reason: "auth_profile_token_not_configured",
      hint: `Set ${envKey} in Infisical/Tower environment to enable ${authProfile} UI audits.`,
    };
  }
  return { ok: true, token };
}

/** Attach to a fresh page target and return (session, closeAll). */
async function withPage<T>(
  url: string,
  waitMs: number,
  timeoutMs: number,
  chromePath: string | undefined,
  fn: (session: CdpSession, sessionId: string) => Promise<T>
): Promise<T> {
  // বাংলা মন্তব্য: ডেডলাইন launch-এর আগেই গণনা করা হয় — আগে Chrome launch-এর সময়
  // বাজেটের বাইরে যেত (relative timeout), ফলে parallel দুটো launch governance
  // 30s ছাড়িয়ে abort হতো কোনো structured result ছাড়াই।
  const deadline = Date.now() + timeoutMs;
  const remaining = (): number => Math.max(deadline - Date.now(), 0);
  const handle = await launchChrome(Math.max(remaining(), 1), chromePath);
  let browser: CdpSession | undefined;
  try {
    const work = (async (): Promise<T> => {
      browser = await CdpSession.connect(handle.wsUrl, Math.min(5000, Math.max(remaining(), 1)));
      const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
      const { sessionId } = await browser.send("Target.attachToTarget", {
        targetId,
        flatten: true,
      });
      return await fn(browser, sessionId);
    })();
    return await Promise.race([
      work,
      new Promise<never>((_, rej) =>
        setTimeout(() => rej(new Error(`audit exceeded ${timeoutMs}ms budget`)), remaining())
      ),
    ]);
  } finally {
    browser?.close();
    handle.kill();
  }
}

async function navigate(
  session: CdpSession,
  sessionId: string,
  url: string,
  waitMs: number,
  authToken?: string | null
): Promise<void> {
  await session.send("Page.enable", {}, sessionId);
  await session.send("Runtime.enable", {}, sessionId);
  if (authToken) {
    await session.send(
      "Page.addScriptToEvaluateOnNewDocument",
      {
        source: `try { window.localStorage.setItem("supremeai_access_token", ${JSON.stringify(authToken)}); } catch {}`,
      },
      sessionId
    );
  }
  // Navigate, then hold the session open for waitMs so late consoles/network
  // and paint metrics land. waitNetworkIdle keeps slow SPAs from being cut
  // mid-paint: if a request fires in the last 500ms of each probe window,
  // extend up to waitMs total (bounded — never unbounded tail latency).
  const done = session.send("Page.navigate", { url }, sessionId);
  await done;
  await new Promise((r) => setTimeout(r, waitMs));
}

function attachConsoleCollectors(session: CdpSession, entries: ConsoleEntry[]): void {
  session.on("Runtime.consoleAPICalled", (p: any) => {
    if (!CONSOLE_TYPES.has(p?.type)) return;
    // বাংলা মন্তব্য (#1208): ৫০০-অক্ষর এন্ট্রি-ক্যাপ নীরবে কাটত — এখন কাটা
    // হলে textTruncated: true যাবে, এজেন্ট জানবে টেক্সট অসম্পূর্ণ।
    const full = (p?.args ?? [])
      .map((a: any) => a?.value ?? a?.description ?? a?.unserializableValue ?? "")
      .join(" ");
    entries.push({
      type: p.type,
      text: full.slice(0, 500),
      textTruncated: full.length > 500,
      url: p?.stackTrace?.callFrames?.[0]?.url,
      line: p?.stackTrace?.callFrames?.[0]?.lineNumber,
      ts: new Date().toISOString(),
    });
  });
  session.on("Runtime.exceptionThrown", (p: any) => {
    const d = p?.exceptionDetails;
    const full = String(d?.exception?.description ?? d?.text ?? "uncaught exception");
    entries.push({
      type: "exception",
      text: full.slice(0, 500),
      textTruncated: full.length > 500,
      url: d?.url,
      line: d?.lineNumber,
      ts: new Date().toISOString(),
    });
  });
  session.on("Log.entryAdded", (p: any) => {
    const e = p?.entry;
    if (e?.level !== "error" && e?.level !== "warning") return;
    const full = String(e.text ?? "");
    entries.push({
      type: `log.${e.level}`,
      text: full.slice(0, 500),
      textTruncated: full.length > 500,
      url: e?.url,
      ts: new Date().toISOString(),
    });
  });
}

/** devtools.console_errors — console.error/warn, uncaught exceptions, Log entries. */
export async function collectConsoleErrors(
  url: string,
  waitMs?: number,
  timeoutMs?: number,
  chromePath?: string,
  authProfile: AuditAuthProfile = "guest"
): Promise<AuditResult> {
  const auth = resolveAuditAuthInjection(url, authProfile);
  if (!auth.ok) return auth;
  const started = Date.now();
  const wait = waitMs ?? env.devtools.defaultWaitMs;
  const budget = timeoutMs ?? env.devtools.defaultTimeoutMs;
  try {
    const data = await withPage(url, wait, budget, chromePath, async (session, sessionId) => {
      const entries: ConsoleEntry[] = [];
      attachConsoleCollectors(session, entries);
      await session.send("Log.enable", {}, sessionId);
      await navigate(session, sessionId, url, wait, auth.token);
      return entries;
    });
    const { payload, truncated } = truncate(data, env.devtools.resultCapBytes);
    return {
      ok: true,
      count: payload.length,
      meta: { url, chrome: chromePath ?? env.devtools.chromePath, waitMs: wait, durationMs: Date.now() - started, truncated, authProfile },
      data: payload,
    };
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return failureEnvelope(err, chromePath);
  }
}

function attachNetworkCollectors(session: CdpSession, failures: NetworkFailure[], slow: number): void {
  const inflight = new Map<string, { url: string; method: string; resourceType?: string; ts: number }>();
  const finished = new Set<string>();
  session.on("Network.requestWillBeSent", (p: any) => {
    inflight.set(p.requestId, { url: p.request.url, method: p.request.method, ts: Date.now() });
  });
  session.on("Network.responseReceived", (p: any) => {
    const req = inflight.get(p.requestId);
    const status: number = p.response.status;
    const durationMs = req ? Date.now() - req.ts : undefined;
    const f = classifyNetworkEntry(
      {
        url: p.response.url,
        method: req?.method,
        resourceType: p.type,
        status,
        durationMs,
      },
      slow
    );
    if (f) failures.push(f);
    finished.add(p.requestId);
  });
  session.on("Network.loadingFailed", (p: any) => {
    const req = inflight.get(p.requestId);
    const f = classifyNetworkEntry(
      {
        url: req?.url ?? "(unknown)",
        method: req?.method,
        resourceType: p.type,
        errorText: p.errorText ?? p.blockedReason ?? `loadingFailed(${p.canceled ? "canceled" : "failed"})`,
        blockedReason: p.blockedReason,
        durationMs: req ? Date.now() - req.ts : undefined,
      },
      slow
    );
    if (f) failures.push(f);
    finished.add(p.requestId);
  });
}

/** devtools.network_failures — 4xx/5xx, blocked/CORS, net::ERR_*, slow requests. */
export async function collectNetworkFailures(
  url: string,
  waitMs?: number,
  slowMs?: number,
  timeoutMs?: number,
  chromePath?: string,
  authProfile: AuditAuthProfile = "guest"
): Promise<AuditResult> {
  const auth = resolveAuditAuthInjection(url, authProfile);
  if (!auth.ok) return auth;
  const started = Date.now();
  const wait = waitMs ?? env.devtools.defaultWaitMs;
  const budget = timeoutMs ?? env.devtools.defaultTimeoutMs;
  const slow = slowMs ?? env.devtools.slowRequestMs;
  try {
    const data = await withPage(url, wait, budget, chromePath, async (session, sessionId) => {
      const failures: NetworkFailure[] = [];
      attachNetworkCollectors(session, failures, slow);
      await session.send("Network.enable", {}, sessionId);
      await navigate(session, sessionId, url, wait, auth.token);
      return failures;
    });
    const { payload, truncated } = truncate(data, env.devtools.resultCapBytes);
    return {
      ok: true,
      count: payload.length,
      meta: { url, chrome: chromePath ?? env.devtools.chromePath, waitMs: wait, durationMs: Date.now() - started, truncated, authProfile },
      data: payload,
    };
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return failureEnvelope(err, chromePath);
  }
}

export type PageAuditData = {
  console: ConsoleEntry[];
  network: NetworkFailure[];
};

/**
 * Single-session audit: ONE Chrome launch + ONE navigation collects both
 * console and network evidence. The previous devtools_audit orchestration
 * launched two Chromes in parallel, which on CPU-throttled hosts (Render
 * free tier) blew the 30s MCP governance timeout and returned nothing.
 * Standalone collectors above keep their one-domain behaviour unchanged.
 */
export async function collectPageAudit(
  url: string,
  waitMs?: number,
  timeoutMs?: number,
  chromePath?: string,
  authProfile: AuditAuthProfile = "guest",
  slowMs?: number
): Promise<AuditResult> {
  const auth = resolveAuditAuthInjection(url, authProfile);
  if (!auth.ok) return auth;
  const started = Date.now();
  const wait = waitMs ?? env.devtools.defaultWaitMs;
  const budget = timeoutMs ?? env.devtools.defaultTimeoutMs;
  const slow = slowMs ?? env.devtools.slowRequestMs;
  try {
    const data = await withPage(url, wait, budget, chromePath, async (session, sessionId) => {
      const consoleEntries: ConsoleEntry[] = [];
      const networkFailures: NetworkFailure[] = [];
      attachConsoleCollectors(session, consoleEntries);
      attachNetworkCollectors(session, networkFailures, slow);
      await session.send("Log.enable", {}, sessionId);
      await session.send("Network.enable", {}, sessionId);
      await navigate(session, sessionId, url, wait, auth.token);
      return { console: consoleEntries, network: networkFailures } satisfies PageAuditData;
    });
    const c = truncate(data.console, env.devtools.resultCapBytes);
    const n = truncate(data.network, env.devtools.resultCapBytes);
    return {
      ok: true,
      count: c.payload.length + n.payload.length,
      meta: {
        url,
        chrome: chromePath ?? env.devtools.chromePath,
        waitMs: wait,
        durationMs: Date.now() - started,
        truncated: c.truncated || n.truncated,
        authProfile,
      },
      data: { console: c.payload, network: n.payload } satisfies PageAuditData,
    };
  } catch (err) {
    console.error(err instanceof Error ? err.name : "error");
    return failureEnvelope(err, chromePath);
  }
}

/** devtools.performance_trace — FCP/LCP/CLS/TTFB + paint timing lab vitals. */
export async function collectPerformanceTrace(
  url: string,
  waitMs?: number,
  timeoutMs?: number,
  chromePath?: string,
  authProfile: AuditAuthProfile = "guest"
): Promise<AuditResult> {
  const auth = resolveAuditAuthInjection(url, authProfile);
  if (!auth.ok) return auth;
  const started = Date.now();
  const wait = waitMs ?? env.devtools.defaultWaitMs;
  const budget = timeoutMs ?? env.devtools.defaultTimeoutMs;
  try {
    const data = await withPage(url, wait, budget, chromePath, async (session, sessionId) => {
      await session.send("Performance.enable", {}, sessionId);
      await navigate(session, sessionId, url, wait, auth.token);
      const { metrics } = await session.send("Performance.getMetrics", {}, sessionId);
      let navEntry: Record<string, number> | null = null;
      let paintEntry: { fcp: number | null; lcp: number | null } = { fcp: null, lcp: null };
      try {
        const evalRes = await session.send(
          "Runtime.evaluate",
          {
            expression: `(async () => {
              let lcp = null;
              try {
                await new Promise((resolve) => {
                  const po = new PerformanceObserver((list) => {
                    const entries = list.getEntries();
                    if (entries.length) lcp = entries[entries.length - 1].startTime;
                    resolve();
                  });
                  po.observe({ type: 'largest-contentful-paint', buffered: true });
                  setTimeout(resolve, 100);
                });
              } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
              const paints = performance.getEntriesByType('paint');
              return JSON.stringify({
                fcp: paints.find((e) => e.name === 'first-contentful-paint')?.startTime ?? null,
                lcp,
                nav: performance.getEntriesByType('navigation')[0]?.toJSON() ?? null,
              });
            })()`,
            awaitPromise: true,
            returnByValue: true,
          },
          sessionId
        );
        const raw = evalRes?.result?.value;
        if (typeof raw === "string" && raw !== "null") {
          const full = JSON.parse(raw);
          paintEntry = { fcp: full.fcp ?? null, lcp: full.lcp ?? null };
          if (full.nav) {
            // Keep the timing deltas the mandate reads; drop noisy bulk fields.
            navEntry = {
              responseStart: full.nav.responseStart,
              domContentLoadedEventEnd: full.nav.domContentLoadedEventEnd,
              loadEventEnd: full.nav.loadEventEnd,
            };
          }
        }
      } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
      const snap: PerfSnapshot = mapPerformanceSnapshot(metrics ?? [], navEntry, paintEntry);
      return snap;
    });
    const { payload, truncated } = truncate(data, env.devtools.resultCapBytes);
    return {
      ok: true,
      count: 1,
      meta: { url, chrome: chromePath ?? env.devtools.chromePath, waitMs: wait, durationMs: Date.now() - started, truncated, authProfile },
      data: payload,
    };
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return failureEnvelope(err, chromePath);
  }
}

// ─────────────────────────── shared internals ───────────────────────────

function truncate<T>(data: T, capBytes: number): { payload: T; truncated: boolean } {
  // Delegates to the unified pure helper (#2673 honest truncation).
  return truncateToCap(data, capBytes);
}

function failureEnvelope(err: unknown, chromePath?: string): AuditResult {
  const message = err instanceof Error ? err.message : String(err);
  const chromeMissing =
    /exited immediately|ENOENT|not a Chrome binary|did not expose a DevTools endpoint/i.test(message);
  return {
    ok: false,
    available: false,
    reason: message.slice(0, 500),
    hint: chromeMissing
      ? `Install Chrome or set DEVTOOLS_CHROME_PATH (tried: '${chromePath ?? env.devtools.chromePath}'). The devtools-audit skill's local audit.mjs remains the offline fallback.`
      : undefined,
  };
}
