/** `infisical.verify_keys`: test vault credentials WITHOUT exposing them (owner 2026-12-04).
 *
 * The Tower reads each value from Infisical (env fallback), puts it ONLY into the auth header of a
 * non-billing metadata call (/models, tokens/verify, getMe, whoami …) and reports a verdict.
 *
 * Output contract — nothing derived from a secret leaves this module:
 *   - no value, prefix, suffix, length, hash or provider response body/error text;
 *   - `reason` is a fixed vocabulary; the whole report is scanned for every probed value and the
 *     call fails closed if one ever appears.
 * Verdicts are fail-honest: only 2xx (+ body check) is `valid`, only an explicit auth rejection
 * is `invalid`; 403/429/5xx/timeouts are `unknown` (403 is often WAF, see platform sweep #2625).
 */
import { readVaultSecretsForProbe } from "../adapters/infisical/index.js";

export type Verdict = "valid" | "invalid" | "unknown" | "missing" | "unsupported";
export type Reason =
  | "accepted" | "auth_rejected" | "forbidden_or_waf" | "rate_limited" | "provider_error"
  | "timeout_or_network" | "unexpected_status" | "unexpected_body" | "not_in_vault"
  | "companion_missing" | "companion_not_https" | "no_probe_for_key";

export interface KeyReport {
  name: string;
  provider: string | null;
  source: "vault" | "env" | "none";
  result: Verdict;
  reason: Reason;
  httpStatus?: number;
  latencyMs?: number;
}

interface Req { url: string; method?: string; headers?: Record<string, string> }
interface ProbeSpec {
  provider: string;
  /** Non-secret-ish partner values the request needs (URL, account email). Never reported. */
  companions?: string[];
  build(value: string, companions: string[]): Req;
  /** Statuses that mean "this credential is rejected" (default 401). */
  invalid?: number[];
  okBody?: (body: any) => boolean;
  /** Async pre-step that resolves the final probe URL before the main request (e.g. Neon org_id
   *  auto-discovery, #3148 pattern). Runs inside the probe's abort budget; the credential value
   *  may only travel in headers here, never in a URL, and any failure falls back to build()'s URL
   *  so the main probe classifies honestly (fail-honest, #3173). */
  resolveUrl?: (fetchImpl: typeof fetch, env: NodeJS.ProcessEnv, value: string, signal: AbortSignal) => Promise<string>;
}

const bearer = (url: string, extra: Record<string, string> = {}) =>
  (v: string): Req => ({ url, headers: { Authorization: `Bearer ${v}`, ...extra } });
const models = (provider: string, url: string): ProbeSpec => ({ provider, build: bearer(url) });
const cfSuccess = (b: any) => b?.success === true;

/** Exact key names → probe. Endpoints are the same metadata calls the nightly platform sweep uses. */
const EXACT: Record<string, ProbeSpec> = {
  GROQ_API_KEY: models("groq", "https://api.groq.com/openai/v1/models"),
  OPENAI_API_KEY: models("openai", "https://api.openai.com/v1/models"),
  CEREBRAS_API_KEY: models("cerebras", "https://api.cerebras.ai/v1/models"),
  MISTRAL_API_KEY: models("mistral", "https://api.mistral.ai/v1/models"),
  SAMBANOVA_API_KEY: models("sambanova", "https://api.sambanova.ai/v1/models"),
  DEEPSEEK_API_KEY: models("deepseek", "https://api.deepseek.com/models"),
  TOGETHER_API_KEY: models("together", "https://api.together.xyz/v1/models"),
  COHERE_API_KEY: models("cohere", "https://api.cohere.com/v1/models"),
  OPENROUTER_API_KEY: models("openrouter", "https://openrouter.ai/api/v1/auth/key"),
  FIRECRAWL_API_KEY: models("firecrawl", "https://api.firecrawl.dev/v2/team/credit-usage"),
  HF_TOKEN: models("huggingface", "https://huggingface.co/api/whoami-v2"),
  HUGGINGFACE_API_KEY: models("huggingface", "https://huggingface.co/api/whoami-v2"),
  NEON_API_KEY: {
    // বাংলা মন্তব্য (#3173): Neon API v2 /projects org_id ছাড়া HTTP 400 দেয় ("org_id is required"),
    // ফলে বৈধ key-ও `unknown/unexpected_status 400` হত — প্রোব-নিদান ব্যর্থতা, আসল সমস্যা নয়।
    // রুট-ফিক্স PR #3148 (neon_list_projects)-এর একই প্যাটার্ন: NEON_ORG_ID env →
    // /users/me/organizations-এর প্রথম org। ডিসকভারি নিজেই ব্যর্থ হলে মূল প্রোব সৎ ভার্ডিক্ট দেয়।
    // org_id কোনো ক্রেডেনশিয়াল নয় — রিপোর্টে যায় না, শুধু ফেচ-URL-এ যায় (লিক-স্ক্যান অক্ষত)।
    provider: "neon",
    build: bearer("https://console.neon.tech/api/v2/projects?limit=1"),
    resolveUrl: async (fetchImpl, env, value, signal) => {
      const base = "https://console.neon.tech/api/v2/projects?limit=1";
      const fromEnv = (env.NEON_ORG_ID || "").trim();
      if (fromEnv) return `${base}&org_id=${encodeURIComponent(fromEnv)}`;
      try {
        const res = await fetchImpl("https://console.neon.tech/api/v2/users/me/organizations", {
          headers: { Authorization: `Bearer ${value}` }, signal, redirect: "manual",
        });
        if (!res.ok) { await res.body?.cancel().catch(() => undefined); return base; }
        const body = (await res.json().catch(() => null)) as { organizations?: Array<{ id?: string }> } | null;
        const orgId = (body?.organizations ?? []).find((o) => o.id)?.id;
        await res.body?.cancel().catch(() => undefined);
        return orgId ? `${base}&org_id=${encodeURIComponent(orgId)}` : base;
      } catch {
        return base; // fail-honest: মূল প্রোবই 401/400 ইত্যাদি সৎভাবে শ্রেণিবদ্ধ করবে
      }
    },
  },
  VERCEL_TOKEN: models("vercel", "https://api.vercel.com/v2/user"),
  STRIPE_SECRET_KEY: models("stripe", "https://api.stripe.com/v1/balance"),
  SUPABASE_ACCESS_TOKEN: models("supabase-mgmt", "https://api.supabase.com/v1/projects"),
  GEMINI_API_KEY: {
    // Header, not ?key= — the value must never sit in a URL that could reach a log.
    provider: "gemini",
    build: (v) => ({ url: "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers: { "x-goog-api-key": v } }),
    invalid: [400, 401],
  },
  ANTHROPIC_API_KEY: {
    provider: "anthropic",
    build: (v) => ({ url: "https://api.anthropic.com/v1/models", headers: { "x-api-key": v, "anthropic-version": "2023-06-01" } }),
  },
  CLOUDFLARE_API_TOKEN: {
    provider: "cloudflare",
    build: bearer("https://api.cloudflare.com/client/v4/user/tokens/verify"),
    okBody: cfSuccess,
  },
  TELEGRAM_BOT_TOKEN: {
    provider: "telegram",
    build: (v) => ({ url: `https://api.telegram.org/bot${v}/getMe` }),
    invalid: [401, 404],
    okBody: (b) => b?.ok === true,
  },
};

const httpsBase = (u: string) => u.replace(/\/+$/, "");

/** Pattern families (multi-account keys) → probe. */
function patternSpec(name: string): ProbeSpec | null {
  if (/^RENDER_API_(KEY(_\d+|_PAYKARI)?|PAYKARI)$/.test(name)) {
    return { provider: "render", build: bearer("https://api.render.com/v1/owners?limit=1") };
  }
  let m = name.match(/^CLOUDFLARE_((?:SECONDARY|TERTIARY|QUATERNARY|QUINARY)_)?GLOBAL_API_KEY$/);
  if (m) {
    return {
      provider: "cloudflare", companions: [`CLOUDFLARE_${m[1] ?? ""}EMAIL`],
      build: (v, [email]) => ({ url: "https://api.cloudflare.com/client/v4/user", headers: { "X-Auth-Email": email, "X-Auth-Key": v } }),
      invalid: [400, 401, 403], okBody: cfSuccess,
    };
  }
  m = name.match(/^UPSTASH_REDIS_((?:[A-Z]+_)?)REST_TOKEN$/);
  if (m) {
    return {
      provider: "upstash", companions: [`UPSTASH_REDIS_${m[1]}REST_URL`],
      build: (v, [url]) => ({ url: `${httpsBase(url)}/ping`, method: "POST", headers: { Authorization: `Bearer ${v}` } }),
    };
  }
  if (name === "SUPABASE_SERVICE_ROLE_KEY" || name === "SUPABASE_SERVICE_KEY" || name === "SUPABASE_KEY" || name === "SUPABASE_ANON_KEY") {
    return {
      provider: "supabase", companions: ["SUPABASE_URL"],
      build: (v, [url]) => ({ url: `${httpsBase(url)}/auth/v1/settings`, headers: { apikey: v } }),
    };
  }
  if (/(^|_)PAT$/.test(name) || name === "GITHUB_TOKEN" || name === "GH_TOKEN") {
    return { provider: "github", build: bearer("https://api.github.com/rate_limit", { "User-Agent": "supremeai-key-probe" }) };
  }
  return null;
}

export function specFor(name: string): ProbeSpec | null {
  return EXACT[name] ?? patternSpec(name);
}

export const MAX_KEYS_PER_CALL = 60;
const TIMEOUT_MS = 8_000;
const CONCURRENCY = 4;
const CACHE_MS = 60_000;
const cache = new Map<string, { at: number; report: KeyReport }>();

function classify(status: number, spec: ProbeSpec): { result: Verdict; reason: Reason } {
  if (status >= 200 && status < 300) return { result: "valid", reason: "accepted" };
  if ((spec.invalid ?? [401]).includes(status)) return { result: "invalid", reason: "auth_rejected" };
  if (status === 403) return { result: "unknown", reason: "forbidden_or_waf" };
  if (status === 429) return { result: "unknown", reason: "rate_limited" };
  if (status >= 500) return { result: "unknown", reason: "provider_error" };
  return { result: "unknown", reason: "unexpected_status" };
}

async function probeOne(name: string, value: string, spec: ProbeSpec, companions: string[], fetchImpl: typeof fetch, env: NodeJS.ProcessEnv): Promise<Pick<KeyReport, "result" | "reason" | "httpStatus" | "latencyMs">> {
  const req = spec.build(value, companions);
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    // বাংলা মন্তব্য (#3173): resolveUrl প্রি-ফ্লাইট একই abort-বাজেটের ভেতরে — হ্যাং করলে
    // পুরো প্রোব timeout_or_network। ব্যর্থ হলে spec.build()-এর URL-ই থাকে (fail-honest)।
    const url = spec.resolveUrl ? await spec.resolveUrl(fetchImpl, env, value, controller.signal) : req.url;
    const res = await fetchImpl(url, { method: req.method ?? "GET", headers: req.headers, signal: controller.signal, redirect: "manual" });
    const latencyMs = Date.now() - started;
    let { result, reason } = classify(res.status, spec);
    if (result === "valid" && spec.okBody) {
      let body: unknown = null;
      try { body = await res.json(); } catch { body = null; }
      if (!spec.okBody(body)) ({ result, reason } = { result: "unknown", reason: "unexpected_body" });
    } else {
      // Drain without reading into anything that is returned.
      await res.body?.cancel().catch(() => undefined);
    }
    return { result, reason, httpStatus: res.status, latencyMs };
  } catch {
    // The error text is discarded on purpose: fetch errors can carry the URL (Telegram puts the token in it).
    return { result: "unknown", reason: "timeout_or_network", latencyMs: Date.now() - started };
  } finally {
    clearTimeout(timer);
  }
}

/** Fail closed if any probed value (or companion) shows up anywhere in the outgoing report. */
export function assertNoValueLeak(payload: unknown, values: Iterable<string>): void {
  const text = JSON.stringify(payload);
  for (const v of values) {
    if (v && v.length >= 6 && text.includes(v)) throw new Error("verify_keys aborted: a credential value reached the report");
  }
}

export interface VerifyOptions {
  fetchImpl?: typeof fetch;
  readVault?: () => Promise<Map<string, string> | null>;
  env?: NodeJS.ProcessEnv;
  now?: () => number;
}

export async function verifyKeys(requested: string[] | undefined, opts: VerifyOptions = {}): Promise<{
  checkedAt: string; vault: "reachable" | "unavailable_env_fallback"; summary: Record<Verdict, number>; keys: KeyReport[];
}> {
  const fetchImpl = opts.fetchImpl ?? fetch;
  const env = opts.env ?? process.env;
  const now = opts.now ?? Date.now;
  const vault = await (opts.readVault ?? readVaultSecretsForProbe)();
  const lookup = (name: string): { value: string; source: "vault" | "env" } | null => {
    const fromVault = vault?.get(name);
    if (fromVault) return { value: fromVault, source: "vault" };
    const fromEnv = env[name];
    return fromEnv ? { value: fromEnv, source: "env" } : null;
  };

  const names = requested && requested.length
    ? [...new Set(requested.map((n) => n.trim().toUpperCase()))]
    : [...new Set([...(vault?.keys() ?? []), ...Object.keys(env)])].filter((n) => specFor(n)).sort();
  if (names.length > MAX_KEYS_PER_CALL) throw new Error(`verify_keys: at most ${MAX_KEYS_PER_CALL} keys per call (got ${names.length})`);

  const used: string[] = [];
  const reports: KeyReport[] = new Array(names.length);
  let next = 0;
  const worker = async () => {
    while (next < names.length) {
      const i = next++;
      const name = names[i];
      const spec = specFor(name);
      const found = lookup(name);
      const base = { name, provider: spec?.provider ?? null, source: found?.source ?? "none" } as const;
      if (!spec) { reports[i] = { ...base, result: "unsupported", reason: "no_probe_for_key" }; continue; }
      if (!found) { reports[i] = { ...base, result: "missing", reason: "not_in_vault" }; continue; }
      used.push(found.value);
      const companions: string[] = [];
      let blocked: Reason | null = null;
      for (const c of spec.companions ?? []) {
        const cv = lookup(c)?.value;
        if (!cv) { blocked = "companion_missing"; break; }
        if (c.endsWith("_URL") && !/^https:\/\//i.test(cv)) { blocked = "companion_not_https"; break; }
        companions.push(cv);
        used.push(cv);
      }
      if (blocked) { reports[i] = { ...base, result: "unknown", reason: blocked }; continue; }
      const cacheKey = `${name}\u0000${found.source}`;
      const hit = cache.get(cacheKey);
      if (hit && now() - hit.at < CACHE_MS) { reports[i] = hit.report; continue; }
      const report: KeyReport = { ...base, ...(await probeOne(name, found.value, spec, companions, fetchImpl, env)) };
      cache.set(cacheKey, { at: now(), report });
      reports[i] = report;
    }
  };
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, names.length) }, worker));

  const summary: Record<Verdict, number> = { valid: 0, invalid: 0, unknown: 0, missing: 0, unsupported: 0 };
  for (const r of reports) summary[r.result]++;
  const out = { checkedAt: new Date(now()).toISOString(), vault: vault ? "reachable" as const : "unavailable_env_fallback" as const, summary, keys: reports };
  assertNoValueLeak(out, used);
  return out;
}

export function _resetKeyProbeCache(): void { cache.clear(); }

/** `infisical.get_secret` → metadata only (owner policy: the Tower never returns a vault value). */
export function secretMetadataOnly(data: unknown, secretName: string, environment: string, secretPath: string): Record<string, unknown> {
  const s = ((data as any)?.secret ?? {}) as Record<string, unknown>;
  return {
    secretKey: (s.secretKey as string) ?? secretName,
    exists: Boolean(s.secretKey ?? s.id ?? s._id),
    hasValue: typeof s.secretValue === "string" && s.secretValue.length > 0,
    version: s.version ?? null,
    type: s.type ?? null,
    createdAt: s.createdAt ?? null,
    updatedAt: s.updatedAt ?? null,
    environment,
    secretPath,
    valuePolicy: "values are never returned by the Tower; use infisical.verify_keys to test a credential",
  };
}
