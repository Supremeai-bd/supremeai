import {
  DEFAULT_MCP_TOWER_ORIGIN,
  resolveMcpTowerAgentKey,
  resolveMcpTowerToken,
} from "./sharedTypes";
import { isPrivateOrReservedIpLiteral } from "./ipClassifier";
// বাংলা মন্তব্য (#2226 A4/A7): CORS origin/header ম্যাট্রিক্স ও restricted-host
// নাম/suffix এখন canonical contract থেকে (public ও Python রানটাইম একই JSON পড়ে)।
import networkPolicy from "../../../../public-mirror/packages/contracts/network-policy.json";
export { isPrivateOrReservedIpLiteral };

export interface PagesContext {
  request: Request;
  env?: Record<string, string | undefined>;
  params?: Record<string, string | string[] | undefined>;
  waitUntil?: (promise: Promise<unknown>) => void;
}

/**
 * বাংলা মন্তব্য: প্রাইভেট এজ গেটওয়ের কোর নিরাপত্তা, সেশন যাচাই, CORS, Turnstile এবং লগইন সেশন স্ট্যাম্পিং হেল্পার।
 * পাবলিক রিপোতে কোনো সার্ভিস-রোল কী বা সিক্রেট না রেখে সম্পূর্ণ এজ নিরাপত্তা প্রাইভেট রিপোতে সংরক্ষণ করে।
 */

export const DEFAULT_UPSTREAM_ORIGIN = 'https://supremeai-api-ulw0.onrender.com';
// বাংলা মন্তব্য: ৯ম Render অ্যাকাউন্টে (RENDER_API_KEY_9) নতুন supremeai-api-green।
export const FALLBACK_UPSTREAM_ORIGIN = 'https://supremeai-api-green.onrender.com';

const DEFAULT_ALLOWED_EDGE_ORIGINS: readonly string[] = networkPolicy.cors.allowedOrigins;

const CORS_ORIGIN_PREFIXES: readonly string[] = networkPolicy.cors.originPrefixes;
const CORS_LOCAL_HTTP_HOSTS: readonly string[] = networkPolicy.cors.localHttpHosts;
const CORS_LOCAL_HTTP_SUFFIXES: readonly string[] = networkPolicy.cors.localHttpSuffixes;
const CORS_TRUSTED_SUFFIXES: readonly string[] = networkPolicy.cors.trustedSuffixes;
const RESTRICTED_HOST_NAMES: readonly string[] = networkPolicy.trustedHost.restrictedNames;
const RESTRICTED_HOST_SUFFIXES: readonly string[] = networkPolicy.trustedHost.restrictedSuffixes;

const FORWARDED_REQUEST_HEADERS = [
  'accept',
  'accept-language',
  'authorization',
  'cache-control',
  'content-type',
  'cookie',
  'last-event-id',
  'user-agent',
  'x-admin-token',
  'x-request-id',
  'x-supremeai-key',
  'x-turnstile-token',
] as const;

export function resolveUpstreamOrigin(env?: Record<string, string | undefined>): string {
  const raw = env?.SUPREMEAI_BACKEND_URL || env?.BACKEND_API_URL || DEFAULT_UPSTREAM_ORIGIN;
  return raw.replace(/\/+$/, '');
}

export type BlueGreenBackendRole = 'api' | 'worker' | 'mcp';

const BLUE_GREEN_KV_KEYS: Record<BlueGreenBackendRole, string> = {
  api: 'ACTIVE_API_BACKEND',
  worker: 'ACTIVE_WORKER_BACKEND',
  mcp: 'ACTIVE_MCP_BACKEND',
};

const ALLOWED_RENDER_SUFFIX = `.${['onrender', 'com'].join('.')}`;

interface KvReaderLike {
  get(key: string): Promise<string | null>;
}

function isValidRenderOrigin(value: string): boolean {
  try {
    const parsed = new URL(value);
    return (
      parsed.protocol === 'https:' &&
      parsed.hostname.endsWith(ALLOWED_RENDER_SUFFIX) &&
      !parsed.username &&
      !parsed.password &&
      !parsed.port &&
      (parsed.pathname === '' || parsed.pathname === '/') &&
      !parsed.search &&
      !parsed.hash
    );
  } catch (err) {
    console.warn('[edgeRuntime] invalid Render origin URL:', err instanceof Error ? err.message : String(err));
    return false;
  }
}

/**
 * বাংলা মন্তব্য (P0-1): Cloudflare KV (`ACTIVE_API_BACKEND` / `ACTIVE_WORKER_BACKEND` / `ACTIVE_MCP_BACKEND`)
 * থেকে রোল-ভিত্তিক সক্রিয় Render origin সমাধান করে; KV না থাকলে স্ট্যাটিক env/default ফলব্যাক দেয়।
 */
export async function resolveActiveBackendOrigin(
  env: Record<string, unknown> | undefined,
  role: BlueGreenBackendRole = 'api'
): Promise<string> {
  const kv = (env?.SUPREMEAI_KV || env?.BLUE_GREEN_KV) as KvReaderLike | undefined;
  if (kv && typeof kv.get === 'function') {
    try {
      const val = await kv.get(BLUE_GREEN_KV_KEYS[role]);
      const trimmed = typeof val === 'string' ? val.trim().replace(/\/+$/, '') : '';
      if (trimmed && isValidRenderOrigin(trimmed)) {
        return trimmed;
      }
    } catch (err) {
      // KV unavailable: fall back to configured static origin
      console.warn('[edgeRuntime] KV lookup failed, falling back to static origin:', err instanceof Error ? err.message : String(err));
    }
  }
  const strEnv = env as Record<string, string | undefined> | undefined;
  if (role === 'worker') {
    return (strEnv?.SUPREMEAI_WORKER_URL || resolveUpstreamOrigin(strEnv)).trim().replace(/\/+$/, '');
  }
  if (role === 'mcp') {
    return (strEnv?.MCP_TOWER_URL || DEFAULT_MCP_TOWER_ORIGIN).trim().replace(/\/+$/, '');
  }
  return resolveUpstreamOrigin(strEnv);
}

/**
 * বাংলা মন্তব্য (P0-1): সক্রিয় স্লট যদি Slot B হয় তবে ফলব্যাক হবে Slot A, আর Slot A হলে Slot B।
 */
export function resolveFallbackBackendOrigin(activeOrigin: string): string {
  const normalized = activeOrigin.trim().replace(/\/+$/, '');
  return normalized === FALLBACK_UPSTREAM_ORIGIN
    ? DEFAULT_UPSTREAM_ORIGIN
    : FALLBACK_UPSTREAM_ORIGIN;
}

/** বাংলা মন্তব্য: কেবল প্রাইভেট এজ এনভায়রনমেন্ট থেকে Supabase service_role কনফিগ সমাধান করা। */
export function resolveSupabaseAdmin(
  env?: Record<string, string | undefined>
): { url: string; key: string } | null {
  const url = String(env?.SUPABASE_URL || env?.VITE_SUPABASE_URL || '')
    .trim()
    .replace(/\/+$/, '');
  const key = String(env?.SUPABASE_SERVICE_ROLE_KEY || env?.SUPABASE_SECRET_KEY || '').trim();
  if (!url || !key) return null;
  return { url, key };
}

/**
 * বাংলা মন্তব্য: নতুন Supabase অপ্রতিসম কী (`sb_secret_*` / `sb_publishable_*`) ব্যবহারের সময়
 * `Authorization: Bearer sb_*` পাঠালে PostgREST JWS ডিকোড এররে 401 দেয়; তাই কেবল লিগ্যাসি JWT কী-তেই
 * `Authorization: Bearer` যোগ করা হয়, এবং `sb_*` কী-তে শুধু `apikey` পাঠানো হয় (#333 / #1030)।
 * পাবলিক এজের `functions/_lib/edge/auth.ts`-এর একই helper — এক আচরণ, দুই রানটাইম (#2230 A5)।
 */
export function isSupabaseOpaqueApiKey(key: string): boolean {
  const trimmed = key.trim();
  return trimmed.startsWith('sb_secret_') || trimmed.startsWith('sb_publishable_');
}

export function buildSupabaseEdgeHeaders(
  apiKey: string,
  extra?: Record<string, string>,
  explicitBearer?: string
): Record<string, string> {
  const cleanKey = apiKey.trim();
  const headers: Record<string, string> = {
    apikey: cleanKey,
    'Content-Type': 'application/json',
  };
  const bearerCandidate = (explicitBearer ?? cleanKey).trim();
  if (bearerCandidate && !isSupabaseOpaqueApiKey(bearerCandidate)) {
    headers.Authorization = `Bearer ${bearerCandidate}`;
  }
  if (extra) {
    Object.assign(headers, extra);
  }
  return headers;
}

export function timingSafeEqualStrings(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const aBytes = enc.encode(a);
  const bBytes = enc.encode(b);
  if (aBytes.length !== bBytes.length || aBytes.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < aBytes.length; i++) {
    diff |= aBytes[i] ^ bBytes[i];
  }
  return diff === 0;
}

export function isAllowedEdgeOrigin(
  requestOrigin: string | null | undefined,
  incomingOrigin: string,
  env?: Record<string, string | undefined>
): boolean {
  const clean = String(requestOrigin || '').trim();
  if (!clean) return true;
  if (clean === incomingOrigin) return true;
  if (DEFAULT_ALLOWED_EDGE_ORIGINS.includes(clean)) return true;
  if (CORS_ORIGIN_PREFIXES.some((prefix) => clean.startsWith(prefix))) return true;

  const extra = (env?.ALLOWED_ORIGINS || '')
    .split(',')
    .map((o) => o.trim())
    .filter(Boolean);
  if (extra.includes(clean)) return true;

  try {
    const parsed = new URL(clean);
    const host = parsed.hostname.toLowerCase();
    if (
      (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      (CORS_LOCAL_HTTP_HOSTS.includes(host) ||
        CORS_LOCAL_HTTP_SUFFIXES.some((suffix) => host.endsWith(suffix)))
    ) {
      return true;
    }
    if (parsed.protocol === 'https:' && CORS_TRUSTED_SUFFIXES.some((suffix) => host.endsWith(suffix))) {
      return true;
    }
  } catch (err) {
    console.debug('[edge-gateway] trusted-host URL check failed:', err);
    return false;
  }
  return false;
}

export function applyCorsHeaders(
  headers: Headers,
  requestOrigin: string | null | undefined,
  incomingOrigin?: string,
  env?: Record<string, string | undefined>
): void {
  const cleanOrigin = String(requestOrigin || '').trim();
  const baseOrigin = String(incomingOrigin || '').trim();
  const effectiveOrigin = cleanOrigin || baseOrigin;

  headers.set('Vary', 'Origin');
  headers.set('Access-Control-Allow-Methods', networkPolicy.cors.allowedMethods);
  headers.set('Access-Control-Allow-Headers', networkPolicy.cors.allowedHeaders.join(', '));
  headers.set('Access-Control-Expose-Headers', networkPolicy.cors.exposedHeaders.join(', '));

  if (effectiveOrigin && isAllowedEdgeOrigin(cleanOrigin, baseOrigin, env)) {
    headers.set('Access-Control-Allow-Origin', effectiveOrigin);
    headers.set('Access-Control-Allow-Credentials', 'true');
  } else {
    headers.delete('Access-Control-Allow-Origin');
    headers.delete('Access-Control-Allow-Credentials');
  }
}

/** বাংলা মন্তব্য: সমস্ত এজ রেসপন্সে বাধ্যতামূলক সিকিউরিটি হেডার প্রয়োগ। */
export function applySecurityHeaders(headers: Headers): void {
  if (!headers.has('X-Content-Type-Options')) headers.set('X-Content-Type-Options', 'nosniff');
  if (!headers.has('X-Frame-Options')) headers.set('X-Frame-Options', 'DENY');
  if (!headers.has('Referrer-Policy')) {
    headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
  }
  if (!headers.has('Strict-Transport-Security')) {
    headers.set('Strict-Transport-Security', 'max-age=31536000; includeSubDomains');
  }
}

export function buildUpstreamForwardHeaders(request: Request, incomingUrl: URL): Headers {
  const headers = new Headers();
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const val = request.headers.get(name);
    if (val) headers.set(name, val);
  }
  const clientIp = request.headers.get('cf-connecting-ip') || request.headers.get('x-forwarded-for');
  if (clientIp) headers.set('X-Forwarded-For', clientIp.split(',')[0].trim());
  headers.set('X-Forwarded-Host', incomingUrl.host);
  headers.set('X-Forwarded-Proto', incomingUrl.protocol.replace(':', ''));
  return headers;
}

export async function fetchWithTimeout(
  url: string,
  init: RequestInit = {},
  timeoutMs: number = 8000,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchImpl(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export async function supabaseAdminRest(
  cfg: { url: string; key: string },
  path: string,
  init: { method?: string; body?: unknown; prefer?: string } = {},
  fetchImpl: typeof fetch = fetch,
  timeoutMs: number = 8000
): Promise<{ ok: boolean; status: number; data: unknown }> {
  // বাংলা মন্তব্য (#2230 A5): হেডার এখন একক helper থেকে — opaque কী-তে Authorization যায় না।
  const headers = buildSupabaseEdgeHeaders(cfg.key, {
    Accept: 'application/json',
    ...(init.prefer ? { Prefer: init.prefer } : {}),
  });
  try {
    const res = await fetchWithTimeout(`${cfg.url}/rest/v1/${path}`, {
      method: init.method || 'GET',
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
    }, timeoutMs, fetchImpl);
    return { ok: res.ok, status: res.status, data: await res.json().catch(() => null) };
  } catch {
    return { ok: false, status: 504, data: null };
  }
}

export interface UpstreamSessionVerification {
  valid: boolean;
  email?: string;
  isGuest: boolean;
  role?: string;
  /** #2292/#2374: `/auth/me` plan (forward-compatible — ফিল্ড এখন নেই → undefined). */
  plan?: string;
  user_id?: string;
  permissions?: string[];
  status?: number;
  unavailable?: boolean;
}

const SESSION_VERIFY_CACHE_TTL_MS = 60_000;
const sessionVerifyCache = new Map<
  string,
  {
    ok: boolean;
    email?: string;
    isGuest: boolean;
    role?: string;
    plan?: string;
    userId?: string;
    permissions?: string[];
    expires: number;
  }
>();

export function resetSessionVerifyCache(): void {
  sessionVerifyCache.clear();
}

async function hashTokenForCache(token: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token));
  return Array.from(new Uint8Array(digest))
    .slice(0, 16)
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

/**
 * বাংলা মন্তব্য: আপস্ট্রিম `/api/v1/auth/me` থেকে টোকেন যাচাই ও বাউন্ডেড ৬০-সেকেন্ড ক্যাশ।
 * আপস্ট্রিম টাইমআউট বা 5xx হলে `unavailable: true` ফেরানো হয় যাতে ইউজার ভুলবশত লগআউট না হয়।
 */
export async function verifyUpstreamSession(
  request: Request,
  upstreamOrigin: string,
  timeoutMs: number = 4500,
  fetchImpl: typeof fetch = fetch
): Promise<UpstreamSessionVerification> {
  const auth = (request.headers.get('Authorization') || '').trim();
  const key = (request.headers.get('X-SupremeAI-Key') || '').trim();
  const cookie = request.headers.get('Cookie') || '';
  const bearer = auth.startsWith('Bearer ') ? auth.slice(7).trim() : '';
  const token = bearer || key;
  if (!token && !cookie) {
    return { valid: false, isGuest: false };
  }

  const cacheKey = await hashTokenForCache(JSON.stringify([upstreamOrigin, token, cookie]));
  const cached = sessionVerifyCache.get(cacheKey);
  if (cached && cached.expires > Date.now()) {
    return {
      valid: cached.ok,
      email: cached.email,
      isGuest: cached.isGuest,
      role: cached.role,
      plan: cached.plan,
      user_id: cached.userId,
      permissions: cached.permissions,
      status: cached.ok ? 200 : 401,
    };
  }

  let ok = false;
  let email: string | undefined;
  let isGuest = false;
  let role: string | undefined;
  let plan: string | undefined;
  let userId: string | undefined;
  let permissions: string[] | undefined;
  let unavailable = false;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
    headers['X-SupremeAI-Key'] = token;
  }
  if (cookie) headers.Cookie = cookie;

  try {
    const res = await fetchWithTimeout(
      `${upstreamOrigin}/api/v1/auth/me`,
      { method: 'GET', headers },
      timeoutMs,
      fetchImpl
    );
    if (res.ok) {
      const data = (await res.json().catch(() => null)) as {
        email?: string;
        is_guest?: boolean;
        plan?: string;
        role?: string;
        user_id?: string;
        permissions?: string[];
      } | null;
      ok = Boolean(data) && typeof data === 'object';
      const lowerEmail = String(data?.email || '').trim().toLowerCase();
      email = lowerEmail || undefined;
      role = String(data?.role || '').trim().toLowerCase() || undefined;
      // #2292/#2374: plan propagate (সাধারণত /auth/me-তে নেই → undefined; এলে cache-সহ ফ্লো হবে)।
      plan = String(data?.plan || '').trim().toLowerCase() || undefined;
      userId = String(data?.user_id || '').trim() || undefined;
      permissions = Array.isArray(data?.permissions) ? data.permissions : undefined;
      isGuest =
        (!lowerEmail && role !== 'admin') ||
        lowerEmail === 'guest' ||
        Boolean(data?.is_guest) ||
        String(data?.plan || '').toLowerCase() === 'guest';
    } else if (res.status !== 401 && res.status !== 403) {
      unavailable = true;
    }
  } catch {
    ok = false;
    unavailable = true;
  }

  if (unavailable) {
    return { valid: false, isGuest: false, status: 503, unavailable: true };
  }

  if (sessionVerifyCache.size >= 5000) {
    for (const stale of Array.from(sessionVerifyCache.keys()).slice(0, 2500)) {
      sessionVerifyCache.delete(stale);
    }
  }
  sessionVerifyCache.set(cacheKey, {
    ok,
    email,
    isGuest,
    role,
    plan,
    userId,
    permissions,
    expires: Date.now() + SESSION_VERIFY_CACHE_TTL_MS,
  });
  return {
    valid: ok,
    email,
    isGuest,
    role,
    plan,
    user_id: userId,
    permissions,
    status: ok ? 200 : 401,
  };
}

export const TURNSTILE_TOKEN_HEADER = 'X-Turnstile-Token';
export const TURNSTILE_VERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify';

const CAPTCHA_PROTECTED_PATHS = new Set([
  '/api/v1/auth/login',
  '/api/v1/auth/register',
  '/api/auth/login',
  '/api/auth/register',
]);

export function isCaptchaProtectedAuthRoute(method: string, pathname: string): boolean {
  if (method.toUpperCase() !== 'POST') return false;
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  return CAPTCHA_PROTECTED_PATHS.has(normalized);
}

export function isEmbeddedClientOrigin(origin: string | null | undefined): boolean {
  if (!origin) return false;
  try {
    const parsed = new URL(origin);
    const protocol = parsed.protocol.toLowerCase();
    if (
      protocol === 'tauri:' ||
      protocol === 'vscode-webview:' ||
      protocol === 'capacitor:' ||
      protocol === 'ionic:'
    ) {
      return true;
    }
    const hostname = parsed.hostname.toLowerCase();
    // বাংলা মন্তব্য: Studio Pages-এর তালিকার সাথে হুবহু মিল (#1034) — Android APK WebView
    // (`appassets.androidplatform.net`) ও Tauri IPC (`ipc.localhost`) Turnstile রেন্ডার করতে পারে না।
    return (
      hostname === 'tauri.localhost' ||
      hostname.endsWith('.tauri.localhost') ||
      hostname === 'appassets.androidplatform.net' ||
      hostname === 'ipc.localhost'
    );
  } catch (err) {
    console.debug('[edge-gateway] tauri URL check failed:', err);
    return false;
  }
}

/** Login/register bodies are tiny; anything larger is never parsed for a token. */
export const MAX_CAPTCHA_BODY_BYTES = 16 * 1024;

/**
 * Reads `captcha_token` from a JSON request body without consuming the original stream.
 *
 * বাংলা মন্তব্য (#1034): Studio Pages প্রক্সি (`functions/api/[[path]].ts`) সবসময়
 * `X-Turnstile-Token` হেডার মুছে core-edge-এ পাঠায়, কিন্তু বডি অক্ষত রাখে — আর Studio
 * হেডার ও বডি দুটোতেই একই টোকেন পাঠায়। হেডার না পেলে বডি থেকে পড়লে যাচাই ঠিক একবারই
 * (core-edge-এ) হয়; নইলে সিক্রেট বসানোমাত্র প্রতিটি ওয়েব লগইন 403 পেত।
 */
export async function readBodyCaptchaToken(request: Request): Promise<string> {
  const contentType = (request.headers.get('Content-Type') || '').toLowerCase();
  if (!contentType.includes('application/json')) return '';
  const declared = Number(request.headers.get('Content-Length') || '0');
  if (Number.isFinite(declared) && declared > MAX_CAPTCHA_BODY_BYTES) return '';
  try {
    const text = await request.clone().text();
    if (text.length > MAX_CAPTCHA_BODY_BYTES) return '';
    const data: unknown = JSON.parse(text);
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      const value = (data as Record<string, unknown>).captcha_token;
      if (typeof value === 'string') return value.trim();
    }
  } catch (err) {
    // বাংলা মন্তব্য: ভাঙা JSON = টোকেন নেই → নিচে fail-closed 403; কারণ লগে থাকে, টোকেন/বডি নয়।
    console.warn('[edge-gateway] captcha body parse failed:', err instanceof Error ? err.name : 'unknown');
  }
  return '';
}

export async function enforceAuthCaptcha(
  request: Request,
  pathname: string,
  env: Record<string, string | undefined>,
  forwardHeaders: Headers,
  fetchImpl: typeof fetch = fetch
): Promise<Response | null> {
  const headerToken = (request.headers.get(TURNSTILE_TOKEN_HEADER) || '').trim();
  forwardHeaders.delete(TURNSTILE_TOKEN_HEADER);

  const secret = (env.TURNSTILE_SECRET_KEY || '').trim();
  if (!secret || !isCaptchaProtectedAuthRoute(request.method, pathname)) return null;
  const token = headerToken || (await readBodyCaptchaToken(request));
  if (!token && isEmbeddedClientOrigin(request.headers.get('Origin'))) return null;

  let ok = false;
  if (token) {
    const form = new URLSearchParams();
    form.set('secret', secret);
    form.set('response', token);
    const remoteIp = request.headers.get('cf-connecting-ip');
    if (remoteIp) form.set('remoteip', remoteIp);
    try {
      const res = await fetchImpl(TURNSTILE_VERIFY_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: form.toString(),
      });
      if (res.ok) {
        const data = (await res.json().catch(() => null)) as { success?: unknown } | null;
        ok = data?.success === true;
      }
    } catch {
      ok = false;
    }
  }
  if (ok) return null;

  return new Response(
    JSON.stringify({
      error: 'Captcha verification failed. Please retry.',
      detail: 'Captcha verification failed. Please retry.',
      code: 'CAPTCHA_FAILED',
    }),
    {
      status: 403,
      headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
    }
  );
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isLoginSessionRoute(method: string, pathname: string): boolean {
  return isCaptchaProtectedAuthRoute(method, pathname);
}

export async function stampLoginSession(
  env: Record<string, string | undefined> | undefined,
  request: Request,
  upstreamResponse: Response,
  fetchImpl: typeof fetch = fetch
): Promise<boolean> {
  try {
    const cfg = resolveSupabaseAdmin(env);
    if (!cfg || !upstreamResponse.ok) return false;
    const raw = (await upstreamResponse.json().catch(() => null)) as Record<string, unknown> | null;
    const userObj = (raw?.user && typeof raw.user === 'object' ? raw.user : {}) as Record<
      string,
      unknown
    >;
    const userId = String(raw?.user_id || userObj.id || '');
    if (!UUID_RE.test(userId)) return false;
    const userAgent = (request.headers.get('user-agent') || '').slice(0, 512);
    const ip = request.headers.get('cf-connecting-ip') || '';
    if (!userAgent && !ip) return false;
    const res = await fetchWithTimeout(
      `${cfg.url}/rest/v1/rpc/stamp_login_session`,
      {
        method: 'POST',
        headers: buildSupabaseEdgeHeaders(cfg.key, { Accept: 'application/json' }),
        body: JSON.stringify({ p_user: userId, p_user_agent: userAgent, p_ip: ip }),
      },
      5000,
      fetchImpl
    );
    return res.ok;
  } catch (err) {
    console.warn('[edge-gateway] user-agent ping failed:', err);
    return false;
  }
}


export function jsonEdgeResponse(
  data: unknown,
  status: number,
  request: Request,
  extraHeaders?: Record<string, string>,
  env?: Record<string, string | undefined>
): Response {
  const incomingUrl = new URL(request.url);
  const requestOrigin = request.headers.get("Origin");
  const headers = new Headers({ "Content-Type": "application/json; charset=utf-8" });
  if (extraHeaders) {
    for (const [k, v] of Object.entries(extraHeaders)) headers.set(k, v);
  }
  applyCorsHeaders(headers, requestOrigin, incomingUrl.origin, env);
  applySecurityHeaders(headers);
  return new Response(JSON.stringify(data), { status, headers });
}

export interface AdminAuthorization {
  hasToken: boolean;
  isAdmin: boolean;
  actor?: string;
}

/**
 * বাংলা মন্তব্য: সব এজ অ্যাডমিন রাউটের একীভূত অ্যাডমিন যাচাই (timing-safe অ্যাডমিন কী/পাসকি অথবা যাচাইকৃত অ্যাডমিন সেশন)।
 */
export async function authorizeAdminRequest(
  request: Request,
  env: Record<string, string | undefined> | undefined,
  upstreamOrigin: string = resolveUpstreamOrigin(env),
  fetchImpl: typeof fetch = fetch
): Promise<AdminAuthorization> {
  const authHeader = (request.headers.get("Authorization") || "").trim();
  const bearerToken = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
  const adminToken = (request.headers.get("X-Admin-Token") || "").trim();
  const effectiveToken = adminToken || bearerToken;
  if (!effectiveToken) return { hasToken: false, isAdmin: false };

  const configuredKeys = [
    env?.ADMIN_KEY,
    env?.ADMIN_PASSKEY,
    env?.SUPREMEAI_ADMIN_KEY,
    env?.MCP_ADMIN_KEY,
    env?.SUPERADMIN_KEY,
  ]
    .filter(Boolean)
    .map((k) => String(k).trim())
    .filter(Boolean);
  if (configuredKeys.some((configured) => timingSafeEqualStrings(effectiveToken, configured))) {
    return { hasToken: true, isAdmin: true, actor: "admin-key" };
  }

  const authorizedAdmins = [
    ...(env?.ADMIN_EMAIL ? [String(env.ADMIN_EMAIL)] : []),
    ...(env?.ADMIN_EMAILS ? String(env.ADMIN_EMAILS).split(",") : []),
  ]
    .map((e) => e.trim().toLowerCase())
    .filter(Boolean);

  const session = await verifyUpstreamSession(request, upstreamOrigin, 4500, fetchImpl).catch(
    () => ({ valid: false } as UpstreamSessionVerification)
  );
  const isAdmin = Boolean(
    session.valid &&
      ((session.email && authorizedAdmins.includes(session.email.toLowerCase())) ||
        session.role === "admin" ||
        (Array.isArray(session.permissions) && session.permissions.includes("admin")))
  );
  const actor = session.valid ? session.email || session.user_id || undefined : undefined;
  return { hasToken: true, isAdmin, actor };
}


export function handleCorsPreflight(
  request: Request,
  env?: Record<string, string | undefined>
): Response {
  const incomingUrl = new URL(request.url);
  const requestOrigin = request.headers.get("Origin");
  const headers = new Headers({ "Access-Control-Max-Age": String(networkPolicy.cors.maxAgeSeconds) });
  applyCorsHeaders(headers, requestOrigin, incomingUrl.origin, env);
  applySecurityHeaders(headers);
  return new Response(null, { status: 204, headers });
}

export function isRestrictedEdgeHost(hostname: string): boolean {
  const host = hostname
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.$/, "");
  if (!host) return true;
  if (
    RESTRICTED_HOST_NAMES.includes(host) ||
    RESTRICTED_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix))
  ) {
    return true;
  }
  const literal = isPrivateOrReservedIpLiteral(host);
  if (literal !== null) return literal;
  return false;
}

export async function forwardRawUpstream(
  request: Request,
  upstreamOrigin: string,
  targetPathAndSearch: string,
  timeoutMs: number = 9000,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  const headers = new Headers();
  const forwardKeys = ["authorization", "x-supremeai-key", "cookie", "content-type", "accept"];
  for (const k of forwardKeys) {
    const val = request.headers.get(k);
    if (val) headers.set(k, val);
  }
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const body = hasBody ? await request.arrayBuffer().catch(() => undefined) : undefined;
  return fetchWithTimeout(
    `${upstreamOrigin}${targetPathAndSearch}`,
    {
      method: request.method,
      headers,
      body: hasBody ? body : undefined,
    },
    timeoutMs,
    fetchImpl
  );
}


export function isSafeGitHubRepoSlug(repo: string): boolean {
  const trimmed = String(repo || "").trim();
  if (!trimmed || trimmed.includes("..")) return false;
  return /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(trimmed);
}

/** বাংলা মন্তব্য: ওয়ার্কস্পেসের সংবেদনশীল ফাইল (.env, .git, প্রাইভেট কী) এজেন্ট এডিট থেকে রক্ষা করা (শূন্য node:* নির্ভরতা)। */
export function isProtectedWorkspaceFile(targetRel: string): boolean {
  const normalized = targetRel.replace(/\\/g, "/").trim();
  if (!normalized) return true;
  const segments = normalized.split("/").filter(Boolean);
  const lowerSegments = segments.map((s) => s.toLowerCase());
  const baseName = (lowerSegments[lowerSegments.length - 1] || "").toLowerCase();
  if (baseName.startsWith(".env")) return true;
  if (
    lowerSegments.some(
      (seg) =>
        seg === ".git" ||
        seg === "node_modules" ||
        seg === ".studio-data" ||
        seg === ".aistudio" ||
        seg === ".ssh"
    )
  ) {
    return true;
  }
  if (baseName.startsWith(".supremeai-") || baseName.includes("totp-vault")) return true;
  if (/firebase-adminsdk.*\.json$/i.test(baseName)) return true;
  if (/\.(pem|key|p12|pfx|jks|kdbx|keystore|crt|der)$/i.test(baseName)) return true;
  if (/^id_(rsa|ed25519|ecdsa|dsa)(\.pub)?$/i.test(baseName)) return true;
  return false;
}

export function resolveMcpTowerOrigin(env?: Record<string, string | undefined>): string {
  return (env?.SUPREMEAI_MCP_TOWER_ORIGIN || DEFAULT_MCP_TOWER_ORIGIN).replace(/\/+$/, "");
}

export function resolveMcpRpcCandidates(env?: Record<string, string | undefined>): string[] {
  // বাংলা মন্তব্য: #1068 ফিক্স — হার্ডকোডেড ডিফল্ট এজেন্ট কী সরিয়ে কেবল বৈধ কনফিগারেশন ব্যবহার
  const origin = resolveMcpTowerOrigin(env);
  const agentKey = resolveMcpTowerAgentKey(env);
  if (env?.SUPREMEAI_MCP_TOWER_URL?.trim()) {
    const custom = env.SUPREMEAI_MCP_TOWER_URL.trim().replace(/\/+$/, "");
    if (custom.endsWith("/mcp") && !custom.includes("/agents/")) {
      return agentKey ? [custom, `${origin}/agents/${agentKey}/mcp`] : [custom];
    }
    return [custom, `${origin}/mcp`];
  }
  return agentKey ? [`${origin}/agents/${agentKey}/mcp`, `${origin}/mcp`] : [`${origin}/mcp`];
}

export function resolveMcpRpcUrl(env?: Record<string, string | undefined>): string {
  return resolveMcpRpcCandidates(env)[0];
}

const SENSITIVE_REDIRECT_HEADERS = new Set([
  "authorization",
  "cookie",
  "x-supremeai-key",
  "x-admin-token",
  "x-vault-cookie",
  "proxy-authorization",
]);

function stripSensitiveHeadersOnCrossOriginRedirect(
  init: RequestInit,
  fromOrigin: string,
  toOrigin: string
): RequestInit {
  if (!init.headers || fromOrigin === toOrigin) return init;
  const source =
    init.headers instanceof Headers ? init.headers : new Headers(init.headers as HeadersInit);
  const cleaned = new Headers();
  source.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (SENSITIVE_REDIRECT_HEADERS.has(lower) || lower.includes("token")) return;
    cleaned.set(key, value);
  });
  return { ...init, headers: cleaned };
}

export async function safeEdgeFetch(
  initialUrl: string | URL,
  init: RequestInit = {},
  timeoutMs: number = 10000,
  maxRedirects: number = 5,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  let currentUrl = typeof initialUrl === "string" ? new URL(initialUrl) : initialUrl;
  let currentInit: RequestInit = { ...init, redirect: "manual" };

  for (let hop = 0; hop <= maxRedirects; hop++) {
    if (currentUrl.protocol !== "http:" && currentUrl.protocol !== "https:") {
      throw new Error("Only http:// and https:// URLs are permitted.");
    }
    if (isRestrictedEdgeHost(currentUrl.hostname)) {
      throw new Error("Access to private network or metadata addresses is restricted.");
    }
    const res = await fetchWithTimeout(currentUrl.toString(), currentInit, timeoutMs, fetchImpl);
    if ([301, 302, 303, 307, 308].includes(res.status)) {
      const location = res.headers.get("location");
      if (!location) return res;
      // #2700 N1: maxRedirects=0 হলে কোনো hop অনুসরণ করা হয় না — MCP tools/call-এর
      // body (tool arguments) কখনো untrusted destination-এ পৌঁছাবে না।
      if (maxRedirects <= 0) throw new Error("Redirects are not permitted for this request.");
      if (hop === maxRedirects) throw new Error("Too many redirects.");
      const previousOrigin = currentUrl.origin;
      currentUrl = new URL(location, currentUrl);
      currentInit = stripSensitiveHeadersOnCrossOriginRedirect(
        currentInit,
        previousOrigin,
        currentUrl.origin
      );
      if (
        res.status === 303 ||
        ((res.status === 301 || res.status === 302) &&
          currentInit.method &&
          currentInit.method.toUpperCase() === "POST")
      ) {
        currentInit = { ...currentInit, method: "GET", body: undefined };
      }
      continue;
    }
    return res;
  }
  throw new Error("Redirect limit exceeded.");
}

export async function mintOrExtractAuthHeaders(
  request: Request,
  upstreamOrigin: string,
  fetchImpl: typeof fetch = fetch
): Promise<Record<string, string>> {
  const out: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const auth = request.headers.get("Authorization");
  const key = request.headers.get("X-SupremeAI-Key");
  const cookie = request.headers.get("Cookie");
  if (auth) out.Authorization = auth;
  if (key) out["X-SupremeAI-Key"] = key;
  if (cookie) out.Cookie = cookie;

  if (!auth && !key) {
    try {
      const guestRes = await fetchWithTimeout(
        `${upstreamOrigin}/api/v1/auth/guest`,
        { method: "POST", headers: { Accept: "application/json" } },
        4500,
        fetchImpl
      );
      if (guestRes.ok) {
        const guestJson = (await guestRes.json().catch(() => null)) as {
          access_token?: string;
          token?: string;
        } | null;
        const token = guestJson?.access_token || guestJson?.token;
        if (token) {
          out.Authorization = `Bearer ${token}`;
          out["X-SupremeAI-Key"] = token;
        }
      }
    } catch (err) {
      console.debug('[edge-gateway] guest token fallback failed:', err);
      // Guest fallback optional
    }
  }
  return out;
}

export interface McpJsonRpcEnvelope {
  error?: { message?: string } | string;
  result?: Record<string, unknown>;
}

/** #2700 N2: invoke path-ও এই parser ব্যবহার করে — HTTP 200 ≠ tool success। */
export function parseMcpSseOrJson(raw: string): McpJsonRpcEnvelope | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) return JSON.parse(trimmed);
  const dataLines = trimmed
    .split(/\r?\n/)
    .filter((l) => l.startsWith("data:"))
    .map((l) => l.slice(5).trim())
    .filter(Boolean);
  for (let i = dataLines.length - 1; i >= 0; i--) {
    try {
      return JSON.parse(dataLines[i]);
    } catch (err) {
      console.debug('[edge-gateway] SSE frame parse failed:', err);
      // try prior frame
    }
  }
  return null;
}

export async function callMcpTowerRpc(
  env: Record<string, string | undefined> | undefined,
  method: "tools/list" | "tools/call" | "resources/list" | "resources/read",
  params: Record<string, unknown> = {},
  timeoutMs: number = 8500,
  fetchImpl: typeof fetch = fetch
): Promise<Record<string, unknown>> {
  const towerToken = resolveMcpTowerToken(env);
  const customHasEmbeddedAgent = /\/agents\/[^/]+\/mcp$/i.test(
    env?.SUPREMEAI_MCP_TOWER_URL?.trim() || ""
  );
  if (!towerToken && !customHasEmbeddedAgent) {
    throw new Error(
      "MCP Tower authentication token missing (configure SUPREMEAI_TOWER_TOKEN, MCP_TOWER_AGENT_KEY, or MCP_AGENT_KEY)"
    );
  }
  const candidates = resolveMcpRpcCandidates(env);
  const baseHeaders: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json, text/event-stream",
  };
  if (towerToken) {
    baseHeaders.Authorization = `Bearer ${towerToken}`;
  }
  let lastError: Error | null = null;
  for (const rpcUrl of candidates) {
    try {
      const initRes = await fetchWithTimeout(
        rpcUrl,
        {
          method: "POST",
          headers: baseHeaders,
          body: JSON.stringify({
            jsonrpc: "2.0",
            id: 1,
            method: "initialize",
            params: {
              protocolVersion: "2024-11-05",
              capabilities: {},
              clientInfo: { name: "supremeai-private-edge-gateway", version: "2.5.4" },
            },
          }),
        },
        6500,
        fetchImpl
      );
      if (!initRes.ok) {
        if (initRes.status === 404 || initRes.status === 403) {
          lastError = new Error(`MCP initialize returned HTTP ${initRes.status}`);
          continue;
        }
        throw new Error(`MCP initialize returned HTTP ${initRes.status}`);
      }
      const sid = initRes.headers.get("mcp-session-id");
      const callHeaders: Record<string, string> = {
        ...baseHeaders,
        ...(sid ? { "mcp-session-id": sid } : {}),
      };
      await fetchWithTimeout(
        rpcUrl,
        {
          method: "POST",
          headers: callHeaders,
          body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }),
        },
        3000,
        fetchImpl
      ).catch(() => undefined);
      const rpcRes = await fetchWithTimeout(
        rpcUrl,
        {
          method: "POST",
          headers: callHeaders,
          body: JSON.stringify({ jsonrpc: "2.0", id: Date.now(), method, params }),
        },
        timeoutMs,
        fetchImpl
      );
      if (!rpcRes.ok) throw new Error(`MCP ${method} failed with HTTP ${rpcRes.status}`);
      const parsed = parseMcpSseOrJson(await rpcRes.text());
      if (!parsed) throw new Error(`Unparseable MCP payload for ${method}`);
      if (parsed.error) {
        const errMsg =
          typeof parsed.error === "object" && parsed.error
            ? parsed.error.message || JSON.stringify(parsed.error)
            : String(parsed.error);
        throw new Error(errMsg);
      }
      return parsed.result ?? {};
    } catch (err) {
      lastError = err instanceof Error ? err : new Error(String(err));
    }
  }
  throw lastError || new Error("All MCP Tower RPC endpoints unreachable");
}

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export function generateEdgeBase32Secret(byteLength: number = 20): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  let bits = 0;
  let value = 0;
  let output = "";
  for (let i = 0; i < bytes.length; i++) {
    value = (value << 8) | bytes[i];
    bits += 8;
    while (bits >= 5) {
      output += BASE32_ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) output += BASE32_ALPHABET[(value << (5 - bits)) & 31];
  return output;
}

export function decodeBase32ToBytes(input: string): Uint8Array {
  const normalized = String(input || "")
    .toUpperCase()
    .replace(/[\s-]+/g, "")
    .replace(/=+$/, "");
  let bits = 0;
  let value = 0;
  const bytes: number[] = [];
  for (let i = 0; i < normalized.length; i++) {
    const idx = BASE32_ALPHABET.indexOf(normalized[i]);
    if (idx === -1) continue;
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return new Uint8Array(bytes);
}

export async function generateEdgeHotp(
  secretBytes: Uint8Array,
  counter: number,
  digits: number = 6
): Promise<string> {
  const msg = new Uint8Array(8);
  let rem = BigInt(counter);
  for (let i = 7; i >= 0; i--) {
    msg[i] = Number(rem & 0xffn);
    rem >>= 8n;
  }
  const cryptoKey = await crypto.subtle.importKey(
    "raw",
    new Uint8Array(secretBytes),
    { name: "HMAC", hash: "SHA-1" },
    false,
    ["sign"]
  );
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", cryptoKey, msg));
  const offset = sig[sig.length - 1] & 0x0f;
  const binary =
    ((sig[offset] & 0x7f) << 24) |
    ((sig[offset + 1] & 0xff) << 16) |
    ((sig[offset + 2] & 0xff) << 8) |
    (sig[offset + 3] & 0xff);
  return String(binary % 10 ** digits).padStart(digits, "0");
}

const edgeTotpReplayStepMap = new Map<string, number>();

export interface EdgeTotpVerificationResult {
  valid: boolean;
  matchedStep: number | null;
  reason?: "invalid_format" | "invalid_secret" | "replayed_step" | "invalid_code";
}

export function getEdgeTotpLastAcceptedStep(replayKey: string): number | null {
  const val = edgeTotpReplayStepMap.get(replayKey);
  return typeof val === "number" ? val : null;
}

export function recordEdgeTotpAcceptedStep(replayKey: string, step: number): void {
  const prev = edgeTotpReplayStepMap.get(replayKey);
  if (typeof prev !== "number" || step > prev) edgeTotpReplayStepMap.set(replayKey, step);
}

export function resetEdgeTotpReplayCache(): void {
  edgeTotpReplayStepMap.clear();
}

export async function verifyEdgeTotpTokenDetailed(
  base32Secret: string,
  code: string,
  windowSteps: number = 1,
  options?: { lastAcceptedStep?: number | null; replayKey?: string }
): Promise<EdgeTotpVerificationResult> {
  const cleanCode = String(code || "").replace(/\s+/g, "");
  if (!/^\d{6}$/.test(cleanCode)) {
    return { valid: false, matchedStep: null, reason: "invalid_format" };
  }
  const keyBytes = decodeBase32ToBytes(base32Secret);
  if (keyBytes.length === 0) {
    return { valid: false, matchedStep: null, reason: "invalid_secret" };
  }
  const replayKey = options?.replayKey || base32Secret.trim().toUpperCase();
  const cachedStep = getEdgeTotpLastAcceptedStep(replayKey);
  const effectiveLastStep =
    typeof options?.lastAcceptedStep === "number" && typeof cachedStep === "number"
      ? Math.max(options.lastAcceptedStep, cachedStep)
      : typeof options?.lastAcceptedStep === "number"
        ? options.lastAcceptedStep
        : cachedStep;
  const currentStep = Math.floor(Date.now() / 1000 / 30);
  for (let offset = -windowSteps; offset <= windowSteps; offset++) {
    const candidateStep = currentStep + offset;
    const candidate = await generateEdgeHotp(keyBytes, candidateStep, 6);
    if (candidate === cleanCode) {
      if (typeof effectiveLastStep === "number" && candidateStep <= effectiveLastStep) {
        return { valid: false, matchedStep: candidateStep, reason: "replayed_step" };
      }
      recordEdgeTotpAcceptedStep(replayKey, candidateStep);
      return { valid: true, matchedStep: candidateStep };
    }
  }
  return { valid: false, matchedStep: null, reason: "invalid_code" };
}

export async function verifyEdgeTotpToken(
  base32Secret: string,
  code: string,
  windowSteps: number = 1,
  options?: { lastAcceptedStep?: number | null; replayKey?: string }
): Promise<boolean> {
  return (await verifyEdgeTotpTokenDetailed(base32Secret, code, windowSteps, options)).valid;
}

export async function extractLlmCompletionText(
  upstreamOrigin: string,
  authHeaders: Record<string, string>,
  payload: Record<string, unknown>,
  timeoutMs: number = 14000,
  fetchImpl: typeof fetch = fetch
): Promise<string> {
  const nonStreamRes = await fetchWithTimeout(
    `${upstreamOrigin}/v1/chat/completions`,
    {
      method: "POST",
      headers: authHeaders,
      body: JSON.stringify({ ...payload, stream: false }),
    },
    timeoutMs,
    fetchImpl
  ).catch(() => null);

  if (nonStreamRes?.ok) {
    const json = (await nonStreamRes.json().catch(() => null)) as {
      choices?: Array<{ message?: { content?: string }; text?: string }>;
      text?: string;
    } | null;
    const text =
      json?.choices?.[0]?.message?.content ?? json?.choices?.[0]?.text ?? json?.text ?? "";
    if (typeof text === "string" && text.trim()) return text.trim();
  }

  const streamRes = await fetchWithTimeout(
    `${upstreamOrigin}/api/v1/stream/chat`,
    {
      method: "POST",
      headers: { ...authHeaders, Accept: "text/event-stream" },
      body: JSON.stringify({ ...payload, stream: true }),
    },
    timeoutMs,
    fetchImpl
  ).catch(() => null);

  if (!streamRes?.ok || !streamRes.body) return "";
  const reader = streamRes.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let collected = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) continue;
      const dataStr = trimmed.slice(5).trim();
      if (dataStr === "[DONE]") break;
      try {
        const parsed = JSON.parse(dataStr);
        const chunk = parsed?.choices?.[0]?.delta?.content ?? parsed?.text ?? "";
        if (typeof chunk === "string") collected += chunk;
      } catch (err) {
        console.debug('[edge-gateway] SSE partial frame parse failed:', err);
        // ignore partial frame
      }
    }
  }
  return collected.trim();
}
