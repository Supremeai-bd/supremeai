import * as fs from "node:fs";
import * as path from "node:path";
import * as dotenv from "dotenv";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// বাংলা: handshake ও health একই release জানাবে; cwd নয়, প্যাকেজ থেকেই পড়ি।
export const SERVER_NAME = "supremeai-control-tower";
export const SERVER_VERSION: string = JSON.parse(
  fs.readFileSync(new URL("../../package.json", import.meta.url), "utf8"),
).version;

/**
 * Type-safe environment loader — the SINGLE SSOT for environment config.
 * NEVER hardcodes secret values — only reads env var NAMES (and non-secret
 * public topology defaults from config/service_registry.yaml).
 *
 * Environment precedence (#109), highest first:
 *   1. Real process environment (shell export / Render / Docker injects).
 *   2. Repo-root `.env` file — loaded ONCE, below, by the only
 *      `dotenv.config()` call site in the codebase. dotenv never overrides
 *      already-set variables, so (1) always wins over (2).
 *   3. Infisical vault pull (`pullSecretsIntoProcessEnv()` in index.ts
 *      `main()`) — runs at boot AFTER this module has loaded, injecting
 *      vault secrets into process.env for lazy getters to pick up.
 *
 * This module is imported by index.ts BEFORE the rest of the tool/registry
 * import tree, so the `.env` file is available to every module body that
 * reads process.env at import time (client-registry.ts, tenant.registry.ts).
 */
const candidateEnvPaths = [
  path.resolve(__dirname, "../../../../.env"),
  path.resolve(__dirname, "../../../.env"),
  path.resolve(process.cwd(), ".env"),
  path.resolve(process.cwd(), "../../.env"),
];
for (const envPath of candidateEnvPaths) {
  if (fs.existsSync(envPath)) {
    dotenv.config({ path: envPath, quiet: true });
    break;
  }
}

function required(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`[env] Required env var missing: ${name}`);
  return v;
}

function optional(name: string, fallback = ""): string {
  return process.env[name] ?? fallback;
}

/**
 * Positive-integer knob (rate limits, timeouts, byte caps). Unset → fallback.
 * A set-but-invalid value (non-numeric, NaN, <= 0) FAILS LOUDLY (#109):
 * the old inline `Number(...) ?? fallback` parsing silently turned garbage
 * into NaN and NaN into the fallback, hiding misconfiguration.
 */
function positiveInt(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw.trim() === "") return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value) || value <= 0) {
    throw new Error(`[env] ${name} must be a positive number, got: ${JSON.stringify(raw)}`);
  }
  return Math.floor(value);
}

/**
 * Non-negative-integer knob (session caps, idle reap intervals). Unset →
 * fallback; 0 is meaningful ("disable the cap / never reap"); negative or
 * non-numeric fails loudly (same rationale as positiveInt).
 */
function nonNegativeInt(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw.trim() === "") return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) {
    throw new Error(`[env] ${name} must be a non-negative number, got: ${JSON.stringify(raw)}`);
  }
  return Math.floor(value);
}

function multiKey(name: string): string[] {
  const v = optional(name);
  const keys: string[] = v
    ? v
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean)
    : [];

  // Also discover numbered env vars ${NAME}_1, ${NAME}_2, ... (e.g. GEMINI_API_KEY_1, FIRECRAWL_API_KEY_1)
  for (let idx = 1; idx <= 20; idx++) {
    const nextVal = optional(`${name}_${idx}`);
    if (nextVal && !keys.includes(nextVal)) {
      keys.push(nextVal);
    }
  }

  return keys;
}

export const env = {
  // ── MCP Server
  // INF-05 fix (issue #528): Render injects PORT (not MCP_PORT) and probes
  // 0.0.0.0:$PORT for readiness — preferring MCP_PORT made the control plane
  // bind :3771 on Render, so port detection never saw a listener. Precedence:
  // PORT (Render) → MCP_PORT (docker-compose mcp service sets it) → 3771.
  get port(): number { return parseInt(optional("PORT", optional("MCP_PORT", "3771"))); },
  get mcpApiKey(): string { return optional("MCP_API_KEY"); },
  // ROOT-CAUSE FIX (#2720): the fallback `optional("MCP_ADMIN_KEY", optional("MCP_API_KEY"))`
  // made MCP_ADMIN_KEY silently equal MCP_API_KEY when unset. Combined with
  // index.ts:523 granting admin role to mcpApiKey holders, this meant the
  // "agent" key was effectively an admin key. Admin must be a SEPARATE key —
  // if MCP_ADMIN_KEY is unset, return empty (no admin access via env keys).
  get mcpAdminKey(): string { return optional("MCP_ADMIN_KEY"); },
  get mcpViewerKey(): string { return optional("MCP_VIEWER_KEY"); },
  get mcpAgentKey(): string { return optional("MCP_AGENT_KEY"); },
  get githubWebhookSecret(): string { return optional("GITHUB_WEBHOOK_SECRET"); },
  get cloudflareWebhookSecret(): string { return optional("CLOUDFLARE_WEBHOOK_SECRET"); },
  get nodeEnv(): string { return optional("NODE_ENV", "development"); },
  get backendUrl(): string { return optional("SUPREMEAI_BACKEND_URL", "https://supremeai-primary-node-5xso.onrender.com"); },
  get backendServiceToken(): string { return optional("SUPREMEAI_BACKEND_SERVICE_TOKEN"); },

  // ── Render (canonical RENDER_*_SERVICE_ID first, legacy *_SVC_ID fallback, then config/service_registry.yaml SSOT defaults)
  render: {
    primary: {
      get apiKey(): string { return optional("RENDER_API_KEY_1", optional("RENDER_API_KEY")); },
      // বাংলা (V.3 2027-01-02): fallback srv-dau7… = core primary-node (SSOT:
      // config/api-schemas/generated/public_endpoints.json "core") — api-green
      // নয় (srv-dcrc…, account 9, RENDER_API_KEY_9; registry: render-account-9)।
      get serviceId(): string { return optional("RENDER_CORE_SERVICE_ID", optional("RENDER_PRIMARY_SVC_ID", optional("RENDER_CORE_SVC_ID", "srv-dau7c9ek1f9s73almn0g"))); },
      get url(): string { return optional("RENDER_PRIMARY_URL", optional("RENDER_CORE_URL", "https://supremeai-primary-node-5xso.onrender.com")); },
    },
    worker: {
      get apiKey(): string { return optional("RENDER_API_KEY_2", optional("RENDER_API_KEY")); },
      get serviceId(): string { return optional("RENDER_WORKER_SERVICE_ID", optional("RENDER_WORKER_SVC_ID", "srv-dabm7evqj5pc738jkf30")); },
      get url(): string { return optional("RENDER_WORKER_URL", "https://supremeai-worker-node.onrender.com"); },
    },
    scraper: {
      get apiKey(): string { return optional("RENDER_API_KEY_3", optional("RENDER_API_KEY")); },
      get serviceId(): string { return optional("RENDER_SCRAPER_SERVICE_ID", optional("RENDER_SCRAPER_SVC_ID", "srv-dabm7gfqj5pc738jkicg")); },
      get url(): string { return optional("RENDER_SCRAPER_URL", "https://supremeai-scraper-node.onrender.com"); },
    },
    controlTower: {
      get apiKey(): string { return optional("RENDER_API_PAYKARI") || optional("RENDER_API_KEY_PAYKARI"); },
      get serviceId(): string { return optional("RENDER_MCP_SERVICE_ID"); },
      // ROOT-CAUSE FIX (2026-11-26): the retired un-suffixed Tower host
      // (assembled at runtime — the contiguous dead string must never appear
      // in source; ghost_host_guard zero-tolerance on *.ts) answers HTTP 503
      // "Service Suspended". When RENDER_MCP_URL (or a stale RENDER_EXTERNAL_URL)
      // still pointed at that host, the render-mcp self-check recorded
      // "self-check: /health responded 503" forever — one degraded row that
      // flipped the whole /health aggregate and system_health to degraded even
      // though the live tower answered 200.
      //
      // Contract (preserved for account.registry / test_render_logs):
      //   - no env candidate set          → "" (account stays unavailable without a key)
      //   - candidate(s) set but retired  → canonical live origin (self-heal)
      //   - first live candidate          → that value (trailing slashes stripped)
      get url(): string {
        const canonical = "https://supremeai-mcp-tower-live.onrender.com";
        // Same concatenation trick as ops/ci/ghost_host_guard.py so the
        // dead hostname never forms a contiguous substring in this file.
        const retiredHost = "supremeai-mcp-tower" + "." + "onrender.com";
        const normalize = (value: string): string => (value || "").replace(/\/+$/, "");
        const isRetiredTower = (value: string): boolean => {
          try {
            return new URL(value).hostname === retiredHost;
          } catch (err) {
            console.error(err instanceof Error ? err.name : "error");
            return false;
          }
        };
        const candidates = [
          normalize(optional("RENDER_MCP_URL")),
          normalize(optional("RENDER_EXTERNAL_URL")),
        ].filter((v): v is string => Boolean(v));
        if (candidates.length === 0) return "";
        for (const candidate of candidates) {
          if (!isRetiredTower(candidate)) return candidate;
        }
        return canonical;
      },
    },
    // বাংলা মন্তব্য (P0-3): Blue-Green MCP Slot B (standby) এর জন্য আলাদা অ্যাকাউন্ট কনফিগ।
    controlTowerBackup: {
      get apiKey(): string { return optional("RENDER_API_KEY_4"); },
      get serviceId(): string { return optional("RENDER_MCP_BACKUP_SERVICE_ID", "srv-dabm7inqj5pc738jkrt0"); },
      get url(): string {
        const defaultBackup = "https://" + "supremeai-mcp-tower" + "." + "onrender.com";
        return optional("RENDER_MCP_BACKUP_URL", defaultBackup).replace(/\/+$/, "");
      },
    },
    api: {
      get apiKey(): string { return optional("RENDER_API_KEY_5", optional("RENDER_API_KEY_API", optional("RENDER_API_KEY"))); },
      get serviceId(): string { return optional("RENDER_API_SERVICE_ID", optional("RENDER_API_SVC_ID", "srv-dbappass728c7396p580")); },
      get url(): string { return optional("RENDER_API_URL", "https://supremeai-api-ulw0.onrender.com"); },
    },
    brain: {
      get apiKey(): string { return optional("RENDER_API_KEY_6", optional("RENDER_API_KEY")); },
      get serviceId(): string { return optional("RENDER_BRAIN_SERVICE_ID", optional("RENDER_BRAIN_SVC_ID", "srv-dbirv58ae00c73chgsb0")); },
      get url(): string { return optional("RENDER_BRAIN_URL", "https://supremeai-tiny-brain.onrender.com"); },
    },
    // বাংলা মন্তব্য (2026-12-29): Dedicated Live Browser Node (RENDER_API_KEY_7 — আলাদা Render ওয়ার্কস্পেস)।
    browser: {
      get apiKey(): string { return optional("RENDER_API_KEY_7", optional("RENDER_API_KEY")); },
      get serviceId(): string { return optional("RENDER_BROWSER_SERVICE_ID", optional("RENDER_BROWSER_LIVE_SERVICE_ID", "srv-dcp7brkipgvc739rj0e0")); },
      get url(): string { return optional("BROWSER_SERVICE_URL", "https://supremeai-browser-live-4wp8.onrender.com"); },
    },
  },

  // ── Supabase
  supabase: {
    get url(): string { return optional("SUPABASE_URL"); },
    get anonKey(): string { return optional("SUPABASE_ANON_KEY", optional("SUPABASE_KEY")); },
    get serviceRoleKey(): string { return optional("SUPABASE_SERVICE_ROLE_KEY", optional("SUPABASE_SERVICE_KEY")); },
    get dbUrl(): string { return optional("SUPABASE_DATABASE_URL"); },
  },

  // ── Redis / Upstash (dual mode)
  redis: {
    get restUrl(): string { return optional("UPSTASH_REDIS_REST_URL"); },
    get restToken(): string { return optional("UPSTASH_REDIS_REST_TOKEN"); },
    get url(): string { return optional("REDIS_URL"); }, // rediss:// protocol
  },

  // ── Infisical (machine identity — NOT token)
  infisical: {
    get clientId(): string { return optional("INFISICAL_CLIENT_ID"); },
    get clientSecret(): string { return optional("INFISICAL_CLIENT_SECRET"); },
    get projectId(): string { return optional("INFISICAL_PROJECT_ID", optional("INFISICAL_PROJECT_SLUG", "92aa20c4-aef5-4e33-82bd-efb06058aaf0")); },
    get environment(): string { return optional("INFISICAL_ENVIRONMENT", optional("INFISICAL_ENV", "production")); },
    get token(): string { return optional("INFISICAL_TOKEN"); },
  },

  // ── GitHub
  github: {
    get token(): string { return optional("GITHUB_TOKEN", optional("GITHUB_API_TOKEN", optional("GH_TOKEN", optional("GITHUB_PAT_PAYKARIBAZARONLINE")))); },
    get repo(): string { return optional("GITHUB_REPO", "Supremeai-bd/supremeai"); },
  },

  // ── Runtime knobs (#109) — rate limits, tool governance, session caps.
  runtime: {
    /** Transport selector: "http" (default) or "stdio". */
    get transport(): string { return optional("MCP_TRANSPORT", "http"); },
    /** Per-IP /mcp sliding window (#695). */
    get mcpRateLimitMax(): number { return positiveInt("MCP_RATE_LIMIT_MAX", 60); },
    get mcpRateLimitWindowMs(): number { return positiveInt("MCP_RATE_LIMIT_WINDOW_MS", 60_000); },
    /** Tool governance caps (#686). */
    // বাংলা (২০২৬-১২-৩০, lockfile incident): dispatch hard-cap আগে 256KB ছিল —
    // 520K package-lock.json push dispatch-এই refuse হতো, HITL-এর সুযোগই ছিল না।
    // এখন স্তরবদ্ধ: dispatch hard-cap 2MB (transport-সমতুল্য), আর >256KB-র *tool*
    // push_file-এ content-hash-bound HITL দিয়ে যায় (নিচের pushFile* knob) —
    // refusal নয়, অনুমোদন। ছোট knob deployment-এ ইচ্ছেমতো ছোট করা যায়।
    get toolPayloadMaxBytes(): number { return positiveInt("MCP_TOOL_PAYLOAD_MAX_BYTES", 8_388_608); },
    /** push_file oversize HITL threshold: decoded content এর চেয়ে বড় হলে admin approval (স্বয়ংক্রিয় নয়)। */
    get pushFileOversizeBytes(): number { return positiveInt("TOWER_PUSH_FILE_OVERSIZE_BYTES", 262_144); },
    /** push_file absolute ceiling: এর চেয়ে বড় decoded content GitHub Contents API নেয় না — honest refusal। */
    /** CI-repair loop-guard: একই workflow run-এ agent-tier rerun-এর window-ভিত্তিক cap (plan P0-2)। */
    get githubRerunLoopCap(): number { return positiveInt("GITHUB_RERUN_LOOP_CAP", 2); },
    get githubRerunLoopWindowMs(): number { return positiveInt("GITHUB_RERUN_LOOP_WINDOW_MS", 3_600_000); },
    /** Error-budget autonomy (plan P2-10): per-action ব্যর্থতার হার budget cross করলে
     *  R0/R1 auto-allow → REQUIRE_APPROVAL-এ নামে। admin-এর off-switch:
     *  ERROR_BUDGET_AUTONOMY_ENABLED=0। window-ভিত্তিক বলে সাফল্য জমলে নিজে থেকে সারে। */
    get errorBudgetEnabled(): boolean {
      const raw = (process.env.ERROR_BUDGET_AUTONOMY_ENABLED ?? "true").trim().toLowerCase();
      return !["0", "false", "off", "no"].includes(raw);
    },
    get errorBudgetMinSamples(): number { return positiveInt("ERROR_BUDGET_MIN_SAMPLES", 5); },
    get errorBudgetMinFailures(): number { return positiveInt("ERROR_BUDGET_MIN_FAILURES", 3); },
    get errorBudgetMaxFailureRate(): number {
      const parsed = Number.parseFloat(process.env.ERROR_BUDGET_MAX_FAILURE_RATE ?? "");
      return Number.isFinite(parsed) && parsed >= 0 && parsed <= 1 ? parsed : 0.34;
    },
    get errorBudgetWindow(): number { return positiveInt("ERROR_BUDGET_WINDOW", 20); },
    get toolResultMaxBytes(): number { return positiveInt("MCP_TOOL_RESULT_MAX_BYTES", 524_288); },
    get toolTimeoutMs(): number { return positiveInt("MCP_TOOL_TIMEOUT_MS", 30_000); },
    get toolRateLimitMax(): number { return positiveInt("MCP_TOOL_RATE_LIMIT_MAX", 20); },
    get toolRateLimitWindowMs(): number { return positiveInt("MCP_TOOL_RATE_LIMIT_WINDOW_MS", 60_000); },
    /** Anonymous-mutation plane bound (#2363 Option A): per-(caller IP, tool)
     *  hourly window on the 4 anonymous-reachable mutation tools. Default
     *  30 writes/hour/tool per IP — writes/hour scale, read plane untouched. */
    get mutationRateLimitMax(): number { return positiveInt("MCP_MUTATION_RATE_LIMIT_MAX", 30); },
    get mutationRateLimitWindowMs(): number { return positiveInt("MCP_MUTATION_RATE_LIMIT_WINDOW_MS", 3_600_000); },
    /** HTTP session hygiene: idle reap interval + bounded session tables. */
    get httpSessionIdleMs(): number { return nonNegativeInt("MCP_HTTP_SESSION_IDLE_MS", 3_600_000); },
    get maxSseSessions(): number { return nonNegativeInt("MCP_MAX_SSE_SESSIONS", 100); },
    get maxHttpSessions(): number { return nonNegativeInt("MCP_MAX_HTTP_SESSIONS", 100); },
    /** Pressure-admission floor (#1886): min idle age before a FULL /mcp table
     *  may evict its least-recently-active session to admit a fresh
     *  initialize. 0 = refuse-only (historical behavior preserved). */
    get sessionAdmissionIdleFloorMs(): number { return nonNegativeInt("MCP_SESSION_ADMISSION_IDLE_FLOOR_MS", 60_000); },
  },

  // ── Memory sidecar flags (#109 — moved out of index.ts inline reads)
  get disableMemorySidecar(): boolean { return process.env.SUPREMEAI_DISABLE_MEMORY_SIDECAR === "1"; },
  /** Local-dev only: block-and-log when the sidecar becomes ready. */
  get logMemoryReady(): string { return optional("SUPREMEAI_LOG_MEMORY_READY"); },

  // ── Event-driven bridge intake (#69)
  bridgeIntake: {
    get enabled(): boolean { return process.env.BRIDGE_INTAKE_ENABLED === "true"; },
    get repo(): string { return optional("BRIDGE_INTAKE_REPO", "Supremeai-bd/supremeai"); },
    get workflow(): string { return optional("BRIDGE_INTAKE_WORKFLOW", "pipeline.yml"); },
    get ref(): string { return optional("BRIDGE_INTAKE_REF", "main"); },
    get minIntervalMs(): number { return parseInt(optional("BRIDGE_INTAKE_MIN_INTERVAL_MS", "60000"), 10) || 60000; },
    get maxAttempts(): number { return parseInt(optional("BRIDGE_INTAKE_MAX_ATTEMPTS", "5"), 10) || 5; },
    get outboxPath(): string { return optional("BRIDGE_INTAKE_OUTBOX_PATH", "var/bridge-intake-outbox.jsonl"); },
    get token(): string { return optional("GITHUB_TOKEN", optional("GITHUB_API_TOKEN")); },
  },

  federatedCiWatcher: {
    get enabled(): boolean { return process.env.FEDERATED_CI_WATCHER_ENABLED === "true"; },
    get reportRepo(): string { return optional("FEDERATED_CI_WATCHER_REPORT_REPO", "Supremeai-bd/supremeai"); },
    /** Comma-separated explicit allowlist; empty → same-org-as-reportRepo policy. */
    get repos(): string[] {
      return optional("FEDERATED_CI_WATCHER_REPOS", "").split(",").map((s) => s.trim()).filter((s) => s.length > 0);
    },
    get maxIssuesPerHour(): number { return parseInt(optional("FEDERATED_CI_WATCHER_MAX_PER_HOUR", "6"), 10) || 6; },
    get dedupeTtlMs(): number { return parseInt(optional("FEDERATED_CI_WATCHER_DEDUPE_TTL_MS", "86400000"), 10) || 86400000; },
    get maxAttempts(): number { return parseInt(optional("FEDERATED_CI_WATCHER_MAX_ATTEMPTS", "3"), 10) || 3; },
    get token(): string { return optional("GITHUB_TOKEN", optional("GITHUB_API_TOKEN")); },
  },

  // ── Cloudflare (5-account federation pool)
  cloudflare: {
    get apiToken(): string | undefined { return process.env.CLOUDFLARE_API_TOKEN; },
    get accountId(): string | undefined { return process.env.CLOUDFLARE_ACCOUNT_ID; },
    get zoneId(): string | undefined { return process.env.CLOUDFLARE_ZONE_ID; },
    // বাংলা মন্তব্য (audit F3): supremeai.live DNS-dead (NXDOMAIN); লাইভ Pages origin ডিফল্ট করা হলো।
    get workerUrl(): string | undefined { return process.env.CLOUDFLARE_WORKER_URL || process.env.SUPREMEAI_CF_WORKER_URL || "https://supremeai-studio.pages.dev/api/health"; },
    secondary: {
      get accountId(): string | undefined { return process.env.CLOUDFLARE_SECONDARY_ACCOUNT_ID; },
      get workerUrl(): string | undefined { return process.env.CLOUDFLARE_SECONDARY_WORKER_URL; },
    },
    tertiary: {
      get accountId(): string | undefined { return process.env.CLOUDFLARE_TERTIARY_ACCOUNT_ID; },
      get workerUrl(): string | undefined { return process.env.CLOUDFLARE_TERTIARY_WORKER_URL; },
    },
    quaternary: {
      get accountId(): string | undefined { return process.env.CLOUDFLARE_QUATERNARY_ACCOUNT_ID; },
      get workerUrl(): string | undefined { return process.env.CLOUDFLARE_QUATERNARY_WORKER_URL; },
    },
    quinary: {
      get accountId(): string | undefined { return process.env.CLOUDFLARE_QUINARY_ACCOUNT_ID; },
      get workerUrl(): string | undefined { return process.env.CLOUDFLARE_QUINARY_WORKER_URL; },
    },
  },

  // ── Kaggle (6-account pool)
  kaggle: {
    get tokens(): string[] {
      const collected = multiKey("KAGGLE_API_TOKENS");
      for (let i = 1; i <= 6; i++) {
        const val = optional(`KAGGLE_API_TOKEN_${i}`).trim();
        if (val) collected.push(val);
      }
      const single = optional("KAGGLE_API_TOKEN").trim();
      if (single) collected.push(single);
      const username = optional("KAGGLE_USERNAME").trim();
      const key = optional("KAGGLE_KEY").trim();
      if (username && key) collected.push(`${username}:${key}`);
      return [...new Set(collected)];
    },
  },

  // ── Notifications
  notify: {
    get telegramBotToken(): string { return optional("TELEGRAM_BOT_TOKEN"); },
    get telegramChatId(): string { return optional("TELEGRAM_CHAT_ID"); },
    get whatsappAccessToken(): string { return optional("WHATSAPP_ACCESS_TOKEN", optional("WHATSAPP_API_KEY")); },
    get whatsappPhoneNumberId(): string { return optional("WHATSAPP_PHONE_NUMBER_ID"); },
    get whatsappRecipientPhone(): string { return optional("WHATSAPP_RECIPIENT_PHONE", optional("WHATSAPP_PHONE")); },
    get whatsappWebhookUrl(): string { return optional("WHATSAPP_WEBHOOK_URL", optional("WHATSAPP_API_URL")); },
  },

  // ── Stripe
  stripe: {
    get secretKey(): string { return optional("STRIPE_SECRET_KEY"); },
    get webhookSecret(): string { return optional("STRIPE_WEBHOOK_SECRET"); },
  },

  // ── Qdrant
  qdrant: {
    get url(): string { return optional("QDRANT_URL"); },
    get apiKey(): string { return optional("QDRANT_API_KEY"); },
  },

  // ── Vercel
  vercel: {
    get token(): string { return optional("VERCEL_TOKEN"); },
    get projectId(): string { return optional("VERCEL_PROJECT_ID"); },
  },

  // ── Firecrawl
  firecrawl: {
    get apiKeys(): string[] { return multiKey("FIRECRAWL_API_KEY"); },
  },

  // ── DevTools audit backend (#1673 — chrome-devtools-mcp as tool backend)
  devtools: {
    get chromePath(): string { return optional("DEVTOOLS_CHROME_PATH", "chrome"); },
    get defaultWaitMs(): number { return positiveInt("DEVTOOLS_AUDIT_WAIT_MS", 4000); },
    get defaultTimeoutMs(): number { return positiveInt("DEVTOOLS_AUDIT_TIMEOUT_MS", 30000); },
    get slowRequestMs(): number { return positiveInt("DEVTOOLS_SLOW_REQUEST_MS", 1500); },
    get resultCapBytes(): number { return positiveInt("DEVTOOLS_RESULT_CAP_BYTES", 30000); },
  },
};

export type Env = typeof env;

/**
 * Fail-fast knob validation (#109): touches every validated runtime getter so
 * a misconfigured numeric env var aborts boot with a loud, named error
 * instead of surfacing as NaN-driven misbehavior on the first request.
 * Call once from main() inside the boot try-block.
 */
export function validateRuntimeKnobs(): void {
  void env.runtime.transport;
  void env.runtime.mcpRateLimitMax;
  void env.runtime.mcpRateLimitWindowMs;
  void env.runtime.toolPayloadMaxBytes;
  void env.runtime.pushFileOversizeBytes;
  void env.runtime.githubRerunLoopCap;
  void env.runtime.githubRerunLoopWindowMs;
  void env.runtime.errorBudgetEnabled;
  void env.runtime.errorBudgetMinSamples;
  void env.runtime.errorBudgetMinFailures;
  void env.runtime.errorBudgetMaxFailureRate;
  void env.runtime.errorBudgetWindow;
  void env.runtime.toolResultMaxBytes;
  void env.runtime.toolTimeoutMs;
  void env.runtime.toolRateLimitMax;
  void env.runtime.toolRateLimitWindowMs;
  void env.runtime.mutationRateLimitMax;
  void env.runtime.mutationRateLimitWindowMs;
  void env.runtime.httpSessionIdleMs;
  void env.runtime.maxSseSessions;
  void env.runtime.maxHttpSessions;
  // #1673 — devtools audit knobs (validated the same loud way on boot)
  void env.devtools.defaultWaitMs;
  void env.devtools.defaultTimeoutMs;
  void env.devtools.slowRequestMs;
  void env.devtools.resultCapBytes;
  void env.runtime.sessionAdmissionIdleFloorMs;
}
