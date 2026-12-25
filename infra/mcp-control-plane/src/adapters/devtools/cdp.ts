import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtempSync, rmSync, readFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { httpRequest } from "../../lib/http.js";
import { env } from "../../lib/env.js";

/**
 * #1673 — chrome-devtools-mcp as the tool backend for the devtools-audit skill.
 *
 * Zero-new-deps CDP (Chrome DevTools Protocol) client: speaks raw JSON over
 * the browser's remote-debugging WebSocket using Node's native WebSocket
 * (>= 21), after spawning a throwaway headless Chrome. This grounds the
 * loop's "human-eye FCP < 1.0s" mandate with lab data (performance trace,
 * console, network) instead of hand-rolled scraping.
 *
 * Graceful degradation is a hard requirement: the tower runs on hosts where
 * Chrome may not exist, so every failure surfaces as a structured
 * { available: false, reason } envelope — never a crash, never a hollow 200
 * (the silent-empty class, #2673: every success payload carries a non-empty
 * boundary assertion and an explicit truncated flag).
 */

// ─────────────────────────── pure helpers (unit-tested) ───────────────────────────

/** Chrome's DevToolsActivePort file: line 1 = port, line 2 = browser path. */
export function parseDevToolsActivePort(text: string): { port: number; browserPath: string } {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (lines.length === 0) throw new Error("DevToolsActivePort file is empty");
  const port = Number(lines[0]);
  if (!Number.isInteger(port) || port <= 0 || port > 65535) {
    throw new Error(`DevToolsActivePort: invalid port ${JSON.stringify(lines[0])}`);
  }
  return { port, browserPath: lines[1] ?? "" };
}

export function isObscuraBinary(bin: string): boolean {
  const base = bin.replace(/\\/g, "/").split("/").pop()?.toLowerCase() ?? "";
  return base === "obscura" || base === "obscura.exe";
}

export function buildObscuraArgs(port: number, readyFile: string): string[] {
  return ["serve", "--port", String(port), "--ready-file", readyFile, "--stealth", "--quiet"];
}

export function buildChromeArgs(port: number, userDataDir: string): string[] {
  return [
    "--headless=new",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${userDataDir}`,
    "--no-sandbox",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--window-size=1366,900",
    "about:blank",
  ];
}

/** বাংলা মন্তব্য (#2760 follow-up): SIGKILL-পরবর্তী chromium exit-flush race —
 * ফাইল-লেখা চলাকালীন rmSync এ ENOTEMPTY/EBUSY/EPERM হতে পারে (লাইভ-প্রমাণ:
 * devtools_network_failures চলার সময় rmSync জবাবে ঢুকে গিয়েছিল)। tmp-dir
 * পরিষ্কার best-effort: ক্রমবর্ধমান বিলম্বে সীমিত পুনঃচেষ্টা, চূড়ান্ত ব্যর্থতা
 * গিলে ফেলা — ক্লিনআপ কখনো টুল-জবাব ভাঙবে না। (export: test_devtools_adapter.ts) */
export function rmTempDirBestEffort(dir: string, retries = 3): void {
  for (let i = 0; i < retries; i++) {
    try {
      rmSync(dir, { recursive: true, force: true });
      return;
    } catch (err) {
      const code = (err as NodeJS.ErrnoException).code ?? "";
      // বাংলা: শুধু অস্থায়ী race-কোডে পুনঃচেষ্টা; অন্য ব্যর্থতা অর্থবহ — সোজা বাদ
      if (code !== "ENOTEMPTY" && code !== "EBUSY" && code !== "EPERM") return;
      if (i < retries - 1) {
        // বাংলা: সিঙ্ক-স্লিপ (Atomics.wait) — kill() সিঙ্ক-চুক্তি রক্ষা করতে
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 150 * (i + 1));
      }
    }
  }
}

export type NetworkFailure = {
  url: string;
  kind: "http_error" | "blocked" | "failed" | "slow";
  status?: number;
  method?: string;
  resourceType?: string;
  errorText?: string;
  durationMs?: number;
};

/**
 * Classify one finished/failed network exchange. Pure.
 * Precedence: blocked (CORS) > failed (net::ERR_*) > http_error (>= 400) > slow.
 */
export function classifyNetworkEntry(
  entry: {
    url: string;
    method?: string;
    resourceType?: string;
    status?: number;
    errorText?: string;
    blockedReason?: string;
    durationMs?: number;
  },
  slowMs: number
): NetworkFailure | null {
  const { url, method, resourceType, status, errorText, blockedReason, durationMs } = entry;
  if (blockedReason) {
    return { url, kind: "blocked", method, resourceType, status, errorText: blockedReason, durationMs };
  }
  if (errorText) {
    return { url, kind: "failed", method, resourceType, errorText, durationMs };
  }
  if (typeof status === "number" && status >= 400) {
    return { url, kind: "http_error", status, method, resourceType, durationMs };
  }
  if (typeof durationMs === "number" && durationMs > slowMs) {
    return { url, kind: "slow", status, method, resourceType, durationMs };
  }
  return null;
}

export type PerfSnapshot = {
  fcpMs: number | null;
  lcpMs: number | null;
  cls: number | null;
  ttfbMs: number | null;
  domContentLoadedMs: number | null;
  loadMs: number | null;
  scriptDurationMs: number | null;
  taskDurationMs: number | null;
  raw: Record<string, number>;
};

/**
 * Merge CDP Performance.getMetrics output with Navigation Timing v2 entries
 * into the flat lab-vitals snapshot the FCP < 1.0s mandate reads. Pure.
 */
export function mapPerformanceSnapshot(
  metrics: Array<{ name: string; value: number }>,
  navEntry: Record<string, number> | null,
  paintEntry?: { fcp: number | null; lcp: number | null }
): PerfSnapshot {
  const byName = new Map(metrics.map((m) => [m.name, m.value]));
  const nav = navEntry ?? {};
  const raw: Record<string, number> = {};
  for (const [k, v] of byName) {
    if (typeof v === "number" && Number.isFinite(v)) raw[k] = v;
  }
  for (const [k, v] of Object.entries(nav)) {
    if (typeof v === "number" && Number.isFinite(v)) raw[`nav.${k}`] = v;
  }
  const num = (x: unknown): number | null =>
    typeof x === "number" && Number.isFinite(x) && x >= 0 ? Math.round(x * 1000) / 1000 : null;
  return {
    // Chrome headless (>= 123) stopped emitting FirstContentfulPaint through
    // Performance.getMetrics; the page's paint-timing entries are the canonical
    // source. Prefer explicit paint values, fall back to CDP metrics.
    fcpMs: num(paintEntry?.fcp ?? byName.get("FirstContentfulPaint")),
    lcpMs: num(paintEntry?.lcp ?? byName.get("LargestContentfulPaint")),
    cls: num(byName.get("CumulativeLayoutShift")),
    taskDurationMs: num(byName.get("TaskDuration")),
    scriptDurationMs: num(byName.get("ScriptDuration")),
    ttfbMs: num(nav.responseStart),
    domContentLoadedMs: num(nav.domContentLoadedEventEnd),
    loadMs: num(nav.loadEventEnd),
    raw,
  };
}

/**
 * Honest truncation under a byte cap (silent-empty class guard, #2673).
 * Arrays: drop tail items until under cap — never silently drop; the
 * truncated flag always travels with the payload. Objects: returned as-is
 * with truncated=true (consumers read the flag and re-request narrower
 * arguments).
 */
export function truncateToCap<T>(payload: T, maxBytes: number): { payload: T; truncated: boolean } {
  const bytesOf = (x: unknown): number => Buffer.byteLength(JSON.stringify(x), "utf8");
  if (bytesOf(payload) <= maxBytes) return { payload, truncated: false };
  if (Array.isArray(payload)) {
    let kept = payload.slice();
    while (kept.length > 0) {
      kept = kept.slice(0, kept.length - 1);
      if (bytesOf(kept) <= maxBytes) return { payload: kept as unknown as T, truncated: true };
    }
    return { payload: [] as unknown as T, truncated: true };
  }
  return { payload, truncated: true };
}

// ─────────────────────────── live plumbing ───────────────────────────

type CdpEvent = { method: string; params: any };
type Pending = { resolve: (v: any) => void; reject: (e: Error) => void };

/** Minimal CDP-over-WebSocket session: id-matched commands + event tap. */
export class CdpSession {
  private ws: WebSocket;
  private nextId = 1;
  private pending = new Map<number, Pending>();
  private listeners = new Map<string, Array<(p: any) => void>>();
  readonly events: CdpEvent[] = [];

  private constructor(ws: WebSocket) {
    this.ws = ws;
    ws.addEventListener("message", (ev: MessageEvent) => {
      let msg: any;
      try {
        msg = JSON.parse(String(ev.data));
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return;
      }
      if (typeof msg.id === "number") {
        const p = this.pending.get(msg.id);
        if (!p) return;
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(`CDP ${msg.error.message ?? JSON.stringify(msg.error)}`));
        else p.resolve(msg.result);
        return;
      }
      if (typeof msg.method === "string") {
        this.events.push({ method: msg.method, params: msg.params });
        for (const fn of this.listeners.get(msg.method) ?? []) fn(msg.params);
        for (const fn of this.listeners.get("*") ?? []) fn(msg.params);
      }
    });
  }

  static connect(url: string, timeoutMs: number): Promise<CdpSession> {
    if (typeof WebSocket === "undefined") {
      return Promise.reject(new Error("devtools adapter requires Node >= 21 (native WebSocket)"));
    }
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(url);
      const timer = setTimeout(() => {
        try { ws.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
        reject(new Error(`CDP WebSocket connect timed out after ${timeoutMs}ms`));
      }, timeoutMs);
      ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve(new CdpSession(ws));
      });
      ws.addEventListener("error", () => {
        clearTimeout(timer);
        reject(new Error("CDP WebSocket connection failed"));
      });
    });
  }

  on(method: string, fn: (params: any) => void): void {
    const key = method === "*" ? "*" : method;
    const arr = this.listeners.get(key) ?? [];
    arr.push(fn);
    this.listeners.set(key, arr);
  }

  send(method: string, params: Record<string, unknown> = {}, sessionId?: string): Promise<any> {
    const id = this.nextId++;
    const msg: Record<string, unknown> = { id, method, params };
    if (sessionId) msg.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      try {
        this.ws.send(JSON.stringify(msg));
      } catch (err) {
        this.pending.delete(id);
        reject(err instanceof Error ? err : new Error(String(err)));
      }
    });
  }

  close(): void {
    try { this.ws.close(); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  }
}

export type ChromeHandle = {
  proc: ChildProcess;
  wsUrl: string;
  userDataDir: string;
  kill: () => void;
};

/** Spawn a throwaway headless Chrome and wait for its DevTools endpoint. */
export async function launchChrome(timeoutMs: number, chromePath?: string): Promise<ChromeHandle> {
  // বাংলা মন্তব্য (লাইভ-প্রমাণ 2026-12-11): রানটাইমে "spawn chrome ENOENT" — tower
  // কনটেইনারে Chrome বাইনারি বিভিন্ন নামে/পাথে থাকতে পারে (google-chrome,
  // chromium, /usr/bin/chromium …), কিন্তু আগে কেবল একটাই ক্যান্ডিডেট চেষ্টা হত,
  // তাই devtools_* টুলগুলো পুরোপুরি অকার্যকর হয়ে পড়ত। এখন ক্যান্ডিডেট তালিকা
  // ক্রমান্বয়ে চেষ্টা করা হয়: স্পষ্ট কনফিগ (param/env) সবার আগে, তারপর PATH-এ
  // যেসব কমন নাম আসলেই খুঁজে পাওয়া যায়। সব ব্যর্থ হলে আগের structured
  // degradation envelope ই (failureEnvelope-এর ENOENT hint) বজায় থাকে।
  const candidates = resolveChromeCandidates(chromePath);
  let lastFatal: Error | null = null;

  for (const bin of candidates) {
    try {
      return await launchSingleChrome(bin, timeoutMs);
    } catch (err) {
      lastFatal = err instanceof Error ? err : new Error(String(err));
      // পরের ক্যান্ডিডেট শুধু তখনই বোঝা যায় যখন এই বাইনারিটাই অনুপস্থিত/অচল —
      // ENOENT বা exited-immediately; DevTools-endpoint timeout হলে Chrome তো
      // চলেছে, পরের ক্যান্ডিডেটে চেষ্টা পুনরাবৃত্তি মাত্র — তাই সেখানেই থামি।
      if (!/ENOENT|exited immediately/i.test(lastFatal.message)) throw lastFatal;
    }
  }
  throw lastFatal ?? new Error(`no usable Chrome candidate found (tried: ${candidates.join(", ")})`);
}

/**
 * বাংলা মন্তব্য: ক্যান্ডিডেট তালিকা — স্পষ্ট কনফিগ আগে, তারপর `which` দিয়ে
 * যাচাই করা কমন বাইনারি-নাম/পাথ। ডুপ্লিকেট বাদ; একটাও না পেলে মূল কনফিগ-মানই
 * ফেরত (আগের ত্রুটি-বার্তা অর্থবহ থাকে)। (export: test_devtools_adapter.ts)
 */
export function resolveChromeCandidates(explicit?: string): string[] {
  // বাংলা মন্তব্য: কলার স্পষ্ট পাথ দিলে সেটাই একমাত্র ক্যান্ডিডেট — env/PATH
  // অনুমান ঢুকিয়ে চুপচাপ অন্য বাইনারি ব্যবহার করা হবে না।
  if (explicit) return [explicit];
  const seen = new Set<string>();
  const out: string[] = [];
  const push = (p?: string) => {
    if (p && !seen.has(p)) { seen.add(p); out.push(p); }
  };
  push(env.devtools.chromePath);
  for (const name of ["obscura", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"]) {
    const resolved = whichBinary(name);
    if (resolved) push(resolved);
  }
  // বাংলা মন্তব্য (#2760): Dockerfile এখন CDP-capable chromium বসায় এবং
  // /usr/local/bin/cdp-chrome symlink দেয় — ENV ড্রিফট হলেও এই বেক-করা পাথ
  // candidate-chain-এ ধরা পড়বে। obscura আগের মতো fallback হিসেবে থাকছে
  // (serve-mode আর্গে চেষ্টা হয়), কারণ লাইভ-প্রমাণ (exit 127) অনুযায়ী এটি
  // একমাত্র রানার হিসেবে অনির্ভরযোগ্য।
  for (const p of ["/usr/local/bin/cdp-chrome", "/usr/local/bin/obscura", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"]) {
    if (existsSync(p)) push(p);
  }
  if (out.length === 0) push(env.devtools.chromePath);
  return out;
}

/** বাংলা মন্তব্য: PATH-এ বাইনারি আছে কি না সস্তা `which` চেক — না পেলে null। */
function whichBinary(name: string): string | null {
  try {
    const res = spawnSync("which", [name], { encoding: "utf8", timeout: 3000 });
    if (res.status === 0 && res.stdout && res.stdout.trim()) return res.stdout.trim();
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  return null;
}

/** বাংলা মন্তব্য: আগের এক-বাইনারি launchChrome লজিক — এক ক্যান্ডিডেটের সম্পূর্ণ চেষ্টা। */
async function launchSingleChrome(bin: string, timeoutMs: number): Promise<ChromeHandle> {
  const userDataDir = mkdtempSync(join(tmpdir(), "cdp-audit-"));
  const obscuraMode = isObscuraBinary(bin);
  const readyFile = join(userDataDir, "obscura-ready.txt");
  const obscuraToken = obscuraMode ? randomBytes(24).toString("hex") : "";
  const proc = obscuraMode
    ? spawn(bin, buildObscuraArgs(0, readyFile), {
        stdio: "ignore",
        env: { ...process.env, OBSCURA_CDP_TOKEN: obscuraToken },
      })
    : spawn(bin, buildChromeArgs(0, userDataDir), { stdio: "ignore" });
  // spawn() failures (ENOENT — no Chrome installed) arrive ASYNC as an 'error'
  // event; without this listener the whole tower process crashes. Capture and
  // surface through the structured degradation envelope instead. (Holder object:
  // TS cannot see callback assignments to a bare let, which narrows it to never.)
  const spawnState: { error: Error | null } = { error: null };
  proc.on("error", (e) => {
    spawnState.error = e;
  });

  const deadline = Date.now() + timeoutMs;
  const portFile = join(userDataDir, "DevToolsActivePort");
  let lastErr: Error | null = null;

  while (Date.now() < deadline) {
    if (spawnState.error) {
      rmTempDirBestEffort(userDataDir);
      throw new Error(`failed to spawn headless Chrome ('${bin}'): ${spawnState.error.message}`);
    }
    if (proc.exitCode !== null) {
      rmTempDirBestEffort(userDataDir);
      throw new Error(`headless Chrome exited immediately (code ${proc.exitCode}) — is '${bin}' a Chrome binary?`);
    }
    if (existsSync(portFile)) {
      try {
        const { port } = parseDevToolsActivePort(readFileSync(portFile, "utf8"));
        const ver = await httpRequest(`http://127.0.0.1:${port}/json/version`, {
          method: "GET",
          timeoutMs: 2000,
        });
        const wsUrl = (ver.data as any)?.webSocketDebuggerUrl;
        if (ver.ok && typeof wsUrl === "string" && wsUrl.length > 0) {
          return {
            proc,
            wsUrl,
            userDataDir,
            kill: () => {
              try { proc.kill("SIGKILL"); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
              rmTempDirBestEffort(userDataDir);
            },
          };
        }
        lastErr = new Error(`DevTools endpoint answered but no webSocketDebuggerUrl (${ver.status})`);
      } catch (err) {
        lastErr = err instanceof Error ? err : new Error(String(err));
      }
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  try { proc.kill("SIGKILL"); } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  rmTempDirBestEffort(userDataDir);
  throw new Error(`headless Chrome did not expose a DevTools endpoint within ${timeoutMs}ms${lastErr ? ` (last: ${lastErr.message})` : ""}`);
}

// ─────────────────────────── runner-launch probe (#2760) ───────────────────────────

export type RunnerProbeResult = {
  /** healthy = CDP-capable runner launch-verified · degraded = নির্ভরযোগ্য রানার নেই (obscura-only/অনুপস্থিত) · unhealthy = বাইনারি আছে কিন্তু চালু হয় না */
  status: "healthy" | "degraded" | "unhealthy";
  candidates: string[];
  probedBinary: string | null;
  version: string | null;
  latencyMs: number | null;
  reason: string;
};

/**
 * বাংলা মন্তব্য (#2760 — runbook ধাপ ৩): devtools রানার-লঞ্চ smoke probe।
 * বাসি/ভাঙা রানার আর নীরবে ২০০-টুল census ঢেকে রাখতে পারবে না —
 * system_deep_health এই probe-এর status-কে rollup-এ দেখাবে (#1032 সত্য-রোলআপ)।
 *
 * নীতি: obscura বাদ (CDP-সামঞ্জস্য লাইভে অপ্রমাণিত — exit 127); প্রথম
 * non-obscura ক্যান্ডিডেটে সস্তা `--version` লঞ্চ যাচাই (পূর্ণ CDP লঞ্চ নয় —
 * health কল-প্রতি ব্রাউজার spawn অযৌক্তিক)। ক্যান্ডিডেট না থাকলে বা শুধু
 * obscura থাকলে degraded; বাইনারি আছে অথচ চালু হয় না — unhealthy।
 */
export function probeDevtoolsRunner(timeoutMs = 8000, explicit?: string): RunnerProbeResult {
  const candidates = resolveChromeCandidates(explicit);
  const chromeLike = candidates.filter((c) => !isObscuraBinary(c));
  if (chromeLike.length === 0) {
    return {
      status: "degraded",
      candidates,
      probedBinary: null,
      version: null,
      latencyMs: null,
      reason: candidates.length === 0
        ? "no Chrome/CDP candidate found on this host — devtools_* tools will return structured unavailable envelopes"
        : "only obscura candidates found — obscura CDP compatibility is unproven in production (live exit 127 evidence, #2760)",
    };
  }
  const bin = chromeLike[0];
  const started = Date.now();
  try {
    const res = spawnSync(bin, ["--version"], { encoding: "utf8", timeout: timeoutMs });
    const latencyMs = Date.now() - started;
    const version = (res.stdout ?? "").split("\n").map((l) => l.trim()).filter(Boolean)[0] ?? null;
    if (res.error && (res.error as NodeJS.ErrnoException).code === "ENOENT") {
      return { status: "degraded", candidates, probedBinary: bin, version: null, latencyMs, reason: `candidate binary not found on PATH: ${bin} (${(res.error as NodeJS.ErrnoException).code})` };
    }
    if (res.error) {
      return { status: "unhealthy", candidates, probedBinary: bin, version: null, latencyMs, reason: `runner probe failed to execute: ${(res.error as Error).message}` };
    }
    if (res.status !== 0) {
      return { status: "unhealthy", candidates, probedBinary: bin, version: null, latencyMs, reason: `runner binary exited with code ${res.status} on --version (broken install / loader mismatch — the #2760 exit-127 class)` };
    }
    if (!version) {
      return { status: "unhealthy", candidates, probedBinary: bin, version: null, latencyMs, reason: "runner binary produced empty --version output" };
    }
    return { status: "healthy", candidates, probedBinary: bin, version, latencyMs, reason: "CDP-capable runner launch-verified (--version)" };
  } catch (err) {
    return { status: "unhealthy", candidates, probedBinary: bin, version: null, latencyMs: Date.now() - started, reason: `runner probe threw: ${err instanceof Error ? err.message : String(err)}` };
  }
}
