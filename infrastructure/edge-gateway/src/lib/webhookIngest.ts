/**
 * বাংলা মন্তব্য: স্টেলথ ওয়েবহুক ইনজেস্ট (Unified-Key Plan K2.2) — `/v1/webhooks/ingest`।
 *
 * চুক্তি: packages/contracts/webhook-ingest.schema.json (K2.1 — public mirror-এ সিঙ্ক হয়েছে,
 * `webhook-notification.schema.json`-এর receiving twin)। তিন স্তম্ভের উপরে দাঁড়ায়:
 *   1. adminAlerts ingest — একই bearer+fail-closed শৈলী, একই alert_events টেবিল, একই ৬-ঘণ্টা
 *      dedupeKey জানালা;
 *   2. webhook_signature রীতি (mcp-control-plane #69) — X-SupremeAI-Signature: sha256=<hex>,
 *      HMAC-SHA256 কঠোরভাবে RAW body bytes-এর উপর, constant-time তুলনা, fail-closed;
 *   3. #1000 knowledge-relay — ইভেন্ট চ্যানেলে পিং হয় না (stealth), শুধু সংরক্ষিত হয়।
 *
 * STEALTH: গৃহীত ইভেন্ট কখনো dispatchAlert/চ্যানেলে যায় না — alert_events-এ delivered=0,
 * failed=0 হিসেবে নীরবে জমা হয়; core-এর chat-context injector (K2.3) সংক্ষিপ্ত সারাংশ
 * হিসেবে এজেন্টকে দেখায়; অ্যাডমিন /api/admin/alerts-এ অডিট করতে পারে।
 *
 * TRANSPORT (চুক্তি অনুযায়ী): POST application/json,
 *   Authorization: Bearer SUPREMEAI_API_KEY   ← একটাই unified key (সমগ্র সিস্টেম)
 *   (পুরনো মেশিন-ইনজেস্ট টোকেন ALERT_INGEST_TOKEN এখনো গ্রহণযোগ্য — backward compat)
 *
 * HMAC: env WEBHOOK_INGEST_SECRET সেট থাকলে X-SupremeAI-Signature বাধ্যতামূলক (না থাকলে
 * 401 — fail-closed); শুধু হেডার থাকলে কিন্তু সিক্রেট না থাকলেও 401; দুটোই না থাকলে
 * bearer-key-only গ্রহণ (সেটা-ই চুক্তির ডিফল্ট ট্রান্সপোর্ট)।
 */

import { resolveSupabaseAdmin, timingSafeEqualStrings } from './edgeRuntime';
import { resolveCoreServiceToken } from './coreAdminBridge';

type Env = Record<string, string | undefined> | undefined;

const MAX_BODY_BYTES = 64 * 1024;
const DEDUPE_HOURS = 6;
const RATE_LIMIT_PER_MINUTE = 60;
const EVENT_RE = /^[a-z][a-z0-9._-]{2,63}$/;
const SERVICE_RE = /^[a-z][a-z0-9-]{1,63}$/;
const TIMESTAMP_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/;
const ALLOWED_FIELDS = new Set([
  'event',
  'service',
  'severity',
  'message',
  'link',
  'timestamp',
  'dedupeKey',
  'context',
]);
const SEVERITIES = new Set(['info', 'success', 'warning', 'error']);

/** alert_events.severity শব্দভাণ্ডারে (info|warning|critical) চুক্তি-severity-র ম্যাপ। */
const SEVERITY_TO_ALERT: Record<string, 'info' | 'warning' | 'critical'> = {
  info: 'info',
  success: 'info',
  warning: 'warning',
  error: 'critical',
};

export interface WebhookEnvelope {
  event: string;
  service: string;
  severity: 'info' | 'success' | 'warning' | 'error';
  message: string;
  link?: string;
  timestamp: string;
  dedupeKey?: string;
  context?: Record<string, string | number | boolean>;
}

/** চুক্তি-মিরর ভ্যালিডেটর — কোনো ডিপেন্ডেন্সি নেই, schema-র প্রতিটি নিয়ম এখানেও কঠোর। */
export function validateEnvelope(raw: unknown): { ok: true; envelope: WebhookEnvelope } | { ok: false; error: string } {
  const r = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  for (const key of Object.keys(r)) {
    if (!ALLOWED_FIELDS.has(key)) return { ok: false, error: `Unknown field "${key}".` };
  }
  const event = typeof r.event === 'string' ? r.event : '';
  if (!EVENT_RE.test(event)) {
    return {
      ok: false,
      error: 'event must match ^[a-z][a-z0-9._-]{2,63}$ (dot/kebab style, 3–64 chars).',
    };
  }
  if (event.startsWith('supremeai.')) {
    return { ok: false, error: 'The "supremeai." event prefix is reserved for the platform.' };
  }
  const service = typeof r.service === 'string' ? r.service : '';
  if (!SERVICE_RE.test(service)) {
    return { ok: false, error: 'service must match ^[a-z][a-z0-9-]{1,63}$ (kebab-case).' };
  }
  const severity = typeof r.severity === 'string' ? r.severity : '';
  if (!SEVERITIES.has(severity)) {
    return { ok: false, error: 'severity must be one of info|success|warning|error.' };
  }
  const message = typeof r.message === 'string' ? r.message.trim() : '';
  if (!message || message.length > 2000) {
    return { ok: false, error: 'message must be a non-empty string of at most 2000 chars.' };
  }
  const timestamp = typeof r.timestamp === 'string' ? r.timestamp : '';
  if (!TIMESTAMP_RE.test(timestamp) || Number.isNaN(Date.parse(timestamp))) {
    return { ok: false, error: 'timestamp must be an RFC 3339 / ISO 8601 date-time.' };
  }
  const envelope: WebhookEnvelope = { event, service, severity: severity as WebhookEnvelope['severity'], message, timestamp };
  if (r.link !== undefined) {
    if (typeof r.link !== 'string' || r.link.length > 2048) {
      return { ok: false, error: 'link must be a string of at most 2048 chars.' };
    }
    let parsed: URL;
    try {
      parsed = new URL(r.link);
    } catch {
      return { ok: false, error: 'link must be an absolute URI.' };
    }
    if (parsed.protocol !== 'https:') {
      return { ok: false, error: 'link must be an absolute https URI.' };
    }
    envelope.link = r.link;
  }
  if (r.dedupeKey !== undefined) {
    if (typeof r.dedupeKey !== 'string' || r.dedupeKey.length === 0 || r.dedupeKey.length > 200) {
      return { ok: false, error: 'dedupeKey must be a string of 1–200 chars.' };
    }
    envelope.dedupeKey = r.dedupeKey;
  }
  if (r.context !== undefined) {
    const ctx = r.context;
    if (!ctx || typeof ctx !== 'object' || Array.isArray(ctx)) {
      return { ok: false, error: 'context must be a flat object of scalars.' };
    }
    const entries = Object.entries(ctx as Record<string, unknown>);
    if (entries.length > 24) {
      return { ok: false, error: 'context accepts at most 24 properties.' };
    }
    const bag: Record<string, string | number | boolean> = {};
    for (const [k, v] of entries) {
      if (typeof v === 'string') {
        if (v.length > 500) return { ok: false, error: `context.${k} exceeds 500 chars.` };
        bag[k] = v;
      } else if (typeof v === 'number' && Number.isFinite(v)) {
        bag[k] = v;
      } else if (typeof v === 'boolean') {
        bag[k] = v;
      } else {
        return { ok: false, error: `context.${k} must be a string/number/boolean (no nesting).` };
      }
    }
    envelope.context = bag;
  }
  return { ok: true, envelope };
}

/** alert_events.body-র জন্য কমপ্যাক্ট, সিক্রেট-বিহীন বর্ণনা (link + flat context)। */
export function describeEnvelope(envelope: WebhookEnvelope): string | null {
  const parts: string[] = [];
  if (envelope.link) parts.push(`link: ${envelope.link}`);
  if (envelope.context) {
    for (const [k, v] of Object.entries(envelope.context)) parts.push(`${k}=${String(v)}`);
  }
  const text = parts.join(' | ');
  return text ? text.slice(0, 2000) : null;
}

// ── HMAC (WebCrypto — Workers + Node উভয়ে একই পথ) ───────────────────────────

async function hmacSha256Hex(secret: string, rawBody: Uint8Array): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    'raw',
    enc.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign']
  );
  const mac = await crypto.subtle.sign('HMAC', key, rawBody as BufferSource);
  return Array.from(new Uint8Array(mac))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

// ── Rate limit (per presented key, isolate-local sliding window) ─────────────

const rateBuckets = new Map<string, number[]>();

export function resetWebhookRateBuckets(): void {
  rateBuckets.clear();
}

function rateLimited(presented: string): boolean {
  const now = Date.now();
  const hits = (rateBuckets.get(presented) || []).filter((t) => now - t < 60_000);
  hits.push(now);
  rateBuckets.set(presented, hits);
  return hits.length > RATE_LIMIT_PER_MINUTE;
}

// ── Handler ──────────────────────────────────────────────────────────────────

/**
 * বাংলা মন্তব্য: চুক্তির প্রতিটি ধাপ ক্রমানুসারে — পদ্ধতি → bearer (unified key) → rate limit →
 * আকার-সীমা → HMAC (fail-closed) → চুক্তি-ভ্যালিডেশন → dedupe → নীরব সংরক্ষণ। কোনো ধাপ
 * ব্যর্থ হলে স্পষ্ট স্ট্যাটাস + বার্তা; কখনো চ্যানেল-পিং নয়।
 */
export async function handleWebhookIngest(
  request: Request,
  env: Env,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  const fail = (status: number, error: string) =>
    new Response(JSON.stringify({ success: false, error }), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });
  if (request.method.toUpperCase() !== 'POST') return fail(405, 'Method not allowed.');

  // 1) Unified bearer key — একটাই চাবি: SUPREMEAI_API_KEY (বা পুরনো উপনামগুলো)।
  const presented = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '').trim();
  if (!presented) return fail(401, 'Missing bearer token.');
  const accepted: string[] = [];
  const legacy = String(env?.ALERT_INGEST_TOKEN || '').trim();
  if (legacy) accepted.push(legacy);
  const core = await resolveCoreServiceToken(env, fetchImpl);
  if (core.token) accepted.push(core.token);
  if (!accepted.some((token) => timingSafeEqualStrings(presented, token))) {
    return fail(
      accepted.length ? 403 : 503,
      accepted.length ? 'Invalid token.' : 'Unified ingest key not configured.'
    );
  }

  // 2) Rate limit — প্রতি চাবিতে নির্দিষ্ট সিলিং (contract: "Rate-limited per key")।
  if (rateLimited(presented)) {
    return fail(429, 'Rate limit exceeded (60 events/minute per key).');
  }

  // 3) RAW bytes — আকার-সীমা ও HMAC দুটোই এই bytes-এর উপর।
  const rawBuf = new Uint8Array(await request.arrayBuffer());
  if (rawBuf.byteLength === 0 || rawBuf.byteLength > MAX_BODY_BYTES) {
    return fail(413, 'Body must be a non-empty JSON document of at most 64 KiB.');
  }

  // 4) HMAC fail-closed: সিক্রেট সেট থাকলে হেডার বাধ্যতামূলক; হেডার থাকলে সিক্রেট ছাড়া চলে না।
  const secret = String(env?.WEBHOOK_INGEST_SECRET || '').trim();
  const header = (request.headers.get('X-SupremeAI-Signature') || '').trim();
  if (secret || header) {
    if (!secret) return fail(401, 'Signature header present but no ingest secret configured.');
    if (!header.startsWith('sha256=')) return fail(401, 'X-SupremeAI-Signature must be "sha256=<hex>".');
    const expected = `sha256=${await hmacSha256Hex(secret, rawBuf)}`;
    if (!timingSafeEqualStrings(header, expected)) return fail(401, 'Invalid signature.');
  }

  // 5) চুক্তি-ভ্যালিডেশন।
  let parsed: unknown;
  try {
    parsed = JSON.parse(new TextDecoder().decode(rawBuf));
  } catch {
    return fail(400, 'Body must be valid JSON.');
  }
  const verdict = validateEnvelope(parsed);
  if (!verdict.ok) return fail(400, verdict.error);
  const envelope = verdict.envelope;

  // 6) Stealth সংরক্ষণ — alert_events (চ্যানেল-ডিসপ্যাচ নীতিগতভাবে নেই)।
  if (!resolveSupabaseAdmin(env)) return fail(503, 'Event store not linked.');
  const cfg = resolveSupabaseAdmin(env)!;
  const headers: Record<string, string> = {
    apikey: cfg.key,
    Authorization: `Bearer ${cfg.key}`,
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };

  if (envelope.dedupeKey) {
    const since = new Date(Date.now() - DEDUPE_HOURS * 3600_000).toISOString();
    const dupUrl = `${cfg.url}/rest/v1/alert_events?select=id&dedupe_key=eq.${encodeURIComponent(
      envelope.dedupeKey
    )}&created_at=gte.${encodeURIComponent(since)}&limit=1`;
    try {
      const dup = await fetchImpl(dupUrl, { method: 'GET', headers });
      const dupData = (await dup.json().catch(() => null)) as unknown;
      if (dup.ok && Array.isArray(dupData) && dupData.length > 0) {
        return new Response(
          JSON.stringify({ success: true, accepted: true, deduped: true, event: envelope.event }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
    } catch (err) {
      console.warn('[edge-gateway] webhook dedupe check failed:', err);
      // dedupe-যাচাই ব্যর্থ → নীরবে এগোনো (at-least-once প্রযোজক নিরাপদ), ইনজেকশন বন্ধ নয়।
    }
  }

  const row = {
    severity: SEVERITY_TO_ALERT[envelope.severity],
    source: `webhook:${envelope.service}`,
    title: `${envelope.event} — ${envelope.message}`.slice(0, 200),
    body: describeEnvelope(envelope),
    dedupe_key: envelope.dedupeKey || null,
    delivered: 0,
    failed: 0,
  };
  let eventId: string | null = null;
  try {
    const inserted = await fetchImpl(`${cfg.url}/rest/v1/alert_events`, {
      method: 'POST',
      headers: { ...headers, Prefer: 'return=representation' },
      body: JSON.stringify(row),
    });
    const data = (await inserted.json().catch(() => null)) as unknown;
    if (inserted.ok && Array.isArray(data) && data[0]) {
      eventId = String((data[0] as Record<string, unknown>).id || '') || null;
    } else if (!inserted.ok) {
      return fail(502, 'Event store rejected the insert.');
    }
  } catch {
    return fail(502, 'Event store unreachable.');
  }

  return new Response(
    JSON.stringify({ success: true, accepted: true, deduped: false, eventId, event: envelope.event }),
    { status: 200, headers: { 'Content-Type': 'application/json' } }
  );
}
