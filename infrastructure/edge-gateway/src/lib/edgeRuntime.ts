import { isPrivateOrReservedIpLiteral } from "./ipClassifier";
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
export const FALLBACK_UPSTREAM_ORIGIN = 'https://supremeai-primary-node-5xso.onrender.com';

const DEFAULT_ALLOWED_EDGE_ORIGINS = [
  'https://supremeai-studio.pages.dev',
  'https://supremeai.studio',
  'https://app.supremeai.bd',
  'https://tauri.localhost',
  'http://tauri.localhost',
  'tauri://localhost',
];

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
  if (clean.startsWith('vscode-webview://')) return true;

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
      (host === 'localhost' || host === '127.0.0.1')
    ) {
      return true;
    }
    if (
      parsed.protocol === 'https:' &&
      (host.endsWith('.supremeai-studio.pages.dev') || host.endsWith('.supremeai.studio'))
    ) {
      return true;
    }
  } catch {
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
  headers.set('Access-Control-Allow-Methods', 'GET, POST, PUT, PATCH, DELETE, OPTIONS');
  headers.set(
    'Access-Control-Allow-Headers',
    'Content-Type, Authorization, X-SupremeAI-Key, X-Admin-Token, Accept, Cache-Control, X-Vault-Cookie, X-Turnstile-Token'
  );
  headers.set(
    'Access-Control-Expose-Headers',
    'X-SupremeAI-Provider, X-SupremeAI-Slot, X-SupremeAI-Tier, X-SupremeAI-Cache'
  );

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
  const headers: Record<string, string> = {
    apikey: cfg.key,
    Authorization: `Bearer ${cfg.key}`,
    Accept: 'application/json',
  };
  if (init.body !== undefined) headers['Content-Type'] = 'application/json';
  if (init.prefer) headers.Prefer = init.prefer;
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
      user_id: cached.userId,
      permissions: cached.permissions,
      status: cached.ok ? 200 : 401,
    };
  }

  let ok = false;
  let email: string | undefined;
  let isGuest = false;
  let role: string | undefined;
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
    userId,
    permissions,
    expires: Date.now() + SESSION_VERIFY_CACHE_TTL_MS,
  });
  return { valid: ok, email, isGuest, role, user_id: userId, permissions, status: ok ? 200 : 401 };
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
    return hostname === 'tauri.localhost' || hostname.endsWith('.tauri.localhost');
  } catch {
    return false;
  }
}

export async function enforceAuthCaptcha(
  request: Request,
  pathname: string,
  env: Record<string, string | undefined>,
  forwardHeaders: Headers,
  fetchImpl: typeof fetch = fetch
): Promise<Response | null> {
  const token = (request.headers.get(TURNSTILE_TOKEN_HEADER) || '').trim();
  forwardHeaders.delete(TURNSTILE_TOKEN_HEADER);

  const secret = (env.TURNSTILE_SECRET_KEY || '').trim();
  if (!secret || !isCaptchaProtectedAuthRoute(request.method, pathname)) return null;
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
        headers: {
          apikey: cfg.key,
          Authorization: `Bearer ${cfg.key}`,
          'Content-Type': 'application/json',
          Accept: 'application/json',
        },
        body: JSON.stringify({ p_user: userId, p_user_agent: userAgent, p_ip: ip }),
      },
      5000,
      fetchImpl
    );
    return res.ok;
  } catch {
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
  const headers = new Headers({ "Access-Control-Max-Age": "86400" });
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
    host === "localhost" ||
    host === "metadata.google.internal" ||
    host === "metadata" ||
    host.endsWith(".local") ||
    host.endsWith(".internal") ||
    host.endsWith(".localhost")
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
