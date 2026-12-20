/**
 * বাংলা মন্তব্য: `/v1/webhooks/ingest` (K2.2) হার্মেটিক টেস্ট স্যুট — কোনো লাইভ নেটওয়ার্ক নেই।
 * চুক্তি webhook-ingest.schema.json (K2.1)-এর প্রতিটি নিয়ম এখানে প্রমাণিত: unified bearer key,
 * rate limit, RAW-bytes HMAC fail-closed, ভ্যালিডেশন (pattern/enum/length/additionalProperties),
 * dedupeKey জানালা, এবং stealth সংরক্ষণ (alert_events-এ delivered=0, চ্যানেল-ডিসপ্যাচ নেই)।
 */

import { beforeEach, describe, expect, it } from 'vitest';
import { createHmac } from 'node:crypto';
import {
  handleWebhookIngest,
  resetWebhookRateBuckets,
  validateEnvelope,
} from './webhookIngest';

type Env = Record<string, string | undefined>;

const ENV: Env = {
  SUPREMEAI_API_KEY: 'unified-key-1',
  SUPABASE_URL: 'https://supabase.example',
  SUPABASE_SERVICE_ROLE_KEY: 'service-key',
};

const VALID_ENVELOPE = {
  event: 'ci.failure',
  service: 'acme-deploy-bot',
  severity: 'error',
  message: 'tower-verify job failed on main (typecheck: 2 errors)',
  link: 'https://github.com/acme/repo/actions/runs/123',
  timestamp: '2026-11-30T12:00:00Z',
  dedupeKey: 'tower-verify-3832c85',
  context: { branch: 'main', errors: 2 },
};

interface CapturedCall {
  url: string;
  init: RequestInit | undefined;
}

function fakeFetch(calls: CapturedCall[], opts: { dupes?: unknown[]; insertOk?: boolean } = {}) {
  return (async (url: unknown, init?: RequestInit) => {
    const urlStr = String(url);
    calls.push({ url: urlStr, init });
    if (urlStr.includes('dedupe_key=eq.')) {
      return new Response(JSON.stringify(opts.dupes ?? []), { status: 200 });
    }
    if (urlStr.includes('/rest/v1/alert_events')) {
      if (opts.insertOk === false) return new Response('[]', { status: 500 });
      return new Response(JSON.stringify([{ id: 'evt-1' }]), { status: 201 });
    }
    return new Response('[]', { status: 200 });
  }) as typeof fetch;
}

function post(body: unknown, env: Env = ENV, extraHeaders: Record<string, string> = {}) {
  return handleWebhookIngest(
    new Request('https://edge.supremeai.bd/v1/webhooks/ingest', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${env.SUPREMEAI_API_KEY}`,
        ...extraHeaders,
      },
      body: typeof body === 'string' ? body : JSON.stringify(body),
    }),
    env,
    fakeFetch([])
  );
}

function sign(body: string, secret: string): string {
  return `sha256=${createHmac('sha256', secret).update(body).digest('hex')}`;
}

describe('webhook ingest — auth (unified key)', () => {
  beforeEach(() => resetWebhookRateBuckets());

  it('rejects non-POST and missing bearer', async () => {
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', { method: 'GET' }),
      ENV,
      fakeFetch([])
    );
    expect(res.status).toBe(405);
    const noAuth = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', { method: 'POST', body: '{}' }),
      ENV,
      fakeFetch([])
    );
    expect(noAuth.status).toBe(401);
  });

  it('rejects an unknown key and degrades loudly when no key is configured', async () => {
    const bad = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: 'Bearer wrong' },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      ENV,
      fakeFetch([])
    );
    expect(bad.status).toBe(403);

    const unconfigured = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: 'Bearer whatever' },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      {},
      fakeFetch([])
    );
    expect(unconfigured.status).toBe(503);
  });

  it('accepts the legacy ALERT_INGEST_TOKEN as a backward-compatible alias', async () => {
    const calls: CapturedCall[] = [];
    const env: Env = {
      ALERT_INGEST_TOKEN: 'legacy-1',
      SUPABASE_URL: 'https://supabase.example',
      SUPABASE_SERVICE_ROLE_KEY: 'service-key',
    };
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: 'Bearer legacy-1' },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      env,
      fakeFetch(calls)
    );
    expect(res.status).toBe(200);
    expect(calls.some((c) => c.url.includes('/rest/v1/alert_events'))).toBe(true);
  });
});

describe('webhook ingest — HMAC fail-closed', () => {
  beforeEach(() => resetWebhookRateBuckets());

  const HMAC_ENV: Env = { ...ENV, WEBHOOK_INGEST_SECRET: 'whsec-1' };

  it('requires the signature header when the secret is configured', async () => {
    const res = await post(VALID_ENVELOPE, HMAC_ENV);
    expect(res.status).toBe(401);
  });

  it('rejects a tampered body / wrong signature', async () => {
    const body = JSON.stringify(VALID_ENVELOPE);
    const bad = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${HMAC_ENV.SUPREMEAI_API_KEY}`,
          'X-SupremeAI-Signature': sign(body + 'x', 'whsec-1'),
        },
        body,
      }),
      HMAC_ENV,
      fakeFetch([])
    );
    expect(bad.status).toBe(401);
  });

  it('verifies a correct sha256 signature over the RAW bytes', async () => {
    const body = JSON.stringify(VALID_ENVELOPE);
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${HMAC_ENV.SUPREMEAI_API_KEY}`,
          'X-SupremeAI-Signature': sign(body, 'whsec-1'),
        },
        body,
      }),
      HMAC_ENV,
      fakeFetch([])
    );
    expect(res.status).toBe(200);
    const json = (await res.json()) as Record<string, unknown>;
    expect(json.accepted).toBe(true);
  });

  it('fails closed when a header is present but no secret is configured', async () => {
    const body = JSON.stringify(VALID_ENVELOPE);
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${ENV.SUPREMEAI_API_KEY}`,
          'X-SupremeAI-Signature': sign(body, 'anything'),
        },
        body,
      }),
      ENV,
      fakeFetch([])
    );
    expect(res.status).toBe(401);
  });
});

describe('webhook ingest — contract validation (K2.1 mirror)', () => {
  beforeEach(() => resetWebhookRateBuckets());

  it('rejects unknown fields, bad patterns, reserved prefix, and bad scalars', () => {
    expect(validateEnvelope({ ...VALID_ENVELOPE, surprise: 1 }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, event: 'UPPER.CASE' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, event: 'supremeai.internal' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, service: 'Not_Kebab' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, severity: 'fatal' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, message: '' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, timestamp: 'yesterday' }).ok).toBe(false);
    expect(validateEnvelope({ ...VALID_ENVELOPE, link: 'http://insecure.example' }).ok).toBe(false);
    expect(
      validateEnvelope({ ...VALID_ENVELOPE, context: { nested: { deep: 1 } } }).ok
    ).toBe(false);
    expect(
      validateEnvelope({ ...VALID_ENVELOPE, dedupeKey: 'k'.repeat(201) }).ok
    ).toBe(false);
  });

  it('accepts the minimal envelope (no link/context/dedupeKey)', () => {
    const verdict = validateEnvelope({
      event: 'mytool.build.finished',
      service: 'acme-deploy-bot',
      severity: 'success',
      message: 'Nightly build finished',
      timestamp: '2026-11-30T03:14:00Z',
    });
    expect(verdict.ok).toBe(true);
  });

  it('returns 400 with a contract-shaped error for a malformed envelope', async () => {
    const res = await post({ ...VALID_ENVELOPE, event: 'Bad_Event' });
    expect(res.status).toBe(400);
    const json = (await res.json()) as { error: string };
    expect(json.error).toContain('event');
  });

  it('rejects oversized bodies and non-JSON bodies', async () => {
    const big = 'x'.repeat(64 * 1024 + 1);
    expect((await post(big)).status).toBe(413);
    expect((await post('not-json')).status).toBe(400);
  });
});

describe('webhook ingest — stealth persistence', () => {
  beforeEach(() => resetWebhookRateBuckets());

  it('persists to alert_events with mapped severity, webhook: source, delivered=0', async () => {
    const calls: CapturedCall[] = [];
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: `Bearer ${ENV.SUPREMEAI_API_KEY}` },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      ENV,
      fakeFetch(calls)
    );
    expect(res.status).toBe(200);
    const json = (await res.json()) as { accepted: boolean; deduped: boolean; eventId: string | null };
    expect(json.accepted).toBe(true);
    expect(json.deduped).toBe(false);
    expect(json.eventId).toBe('evt-1');
    const insert = calls.find((c) => c.url.endsWith('/rest/v1/alert_events') && c.init?.method === 'POST');
    expect(insert).toBeTruthy();
    const row = JSON.parse(String(insert!.init!.body)) as Record<string, unknown>;
    expect(row.severity).toBe('critical'); // contract error → alert critical
    expect(row.source).toBe('webhook:acme-deploy-bot');
    expect(row.title).toContain('ci.failure');
    expect(row.delivered).toBe(0); // stealth: never dispatched
    expect(row.failed).toBe(0);
    expect(row.dedupe_key).toBe('tower-verify-3832c85');
    expect(String(row.body)).toContain('branch=main');
    // কোনো চ্যানেল/ডিসপ্যাচ কল নেই — stealth।
    expect(calls.some((c) => c.url.includes('rpc/alert_dispatch_targets'))).toBe(false);
  });

  it('dedupes a repeated dedupeKey inside the window without a second insert', async () => {
    const calls: CapturedCall[] = [];
    const fetchImpl = fakeFetch(calls, { dupes: [{ id: 'evt-0' }] });
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: `Bearer ${ENV.SUPREMEAI_API_KEY}` },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      ENV,
      fetchImpl
    );
    expect(res.status).toBe(200);
    const json = (await res.json()) as { deduped: boolean };
    expect(json.deduped).toBe(true);
    expect(calls.some((c) => c.url.endsWith('/rest/v1/alert_events') && c.init?.method === 'POST')).toBe(false);
  });

  it('returns 502 when the event store rejects the insert', async () => {
    const calls: CapturedCall[] = [];
    const res = await handleWebhookIngest(
      new Request('https://edge/v1/webhooks/ingest', {
        method: 'POST',
        headers: { Authorization: `Bearer ${ENV.SUPREMEAI_API_KEY}` },
        body: JSON.stringify(VALID_ENVELOPE),
      }),
      ENV,
      fakeFetch(calls, { insertOk: false })
    );
    expect(res.status).toBe(502);
  });
});

describe('webhook ingest — rate limit (per key)', () => {
  beforeEach(() => resetWebhookRateBuckets());

  it('throttles past 60 events/minute with 429', async () => {
    let limited = 0;
    for (let i = 0; i < 61; i++) {
      const res = await post({ ...VALID_ENVELOPE, dedupeKey: `k-${i}` });
      if (res.status === 429) limited++;
    }
    expect(limited).toBeGreaterThan(0);
  });
});
