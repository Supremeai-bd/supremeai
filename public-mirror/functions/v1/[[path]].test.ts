// @vitest-environment node
// বাংলা মন্তব্য (#3309): /v1/* ক্যাচ-অল প্রক্সি চুক্তি — অজানা /v1/* পাথও এখন upstream-এ
// ফরওয়ার্ড হয়; প্রতিটি পথ ( unmatched-404 রিট্রাইট, 5xx ফলব্যাক, CF-চ্যালেঞ্জ, রিডাইরেক্ট,
// SSE) কাঠামোবদ্ধ JSON/স্ট্রিম ফেরত দেয় — SPA HTML শেল কখনোই নয়।
import { describe, expect, it } from 'vitest';
import { onRequest } from './[[path]]';

const VALID_AUTH = { Authorization: 'Bearer real-token-123' };

function makeResponse(
  status: number,
  body: string,
  contentType = 'application/json',
  extraHeaders: Record<string, string> = {}
) {
  return new Response(body, {
    status,
    headers: { 'Content-Type': contentType, ...extraHeaders },
  });
}

describe('/v1/* catch-all same-origin proxy (#3309)', () => {
  it('relays an unknown /v1/* route to the upstream gateway and passes JSON through — never SPA HTML', async () => {
    const seen: string[] = [];
    const fetchImpl = (async (input: RequestInfo | URL) => {
      seen.push(String(input));
      return makeResponse(200, JSON.stringify({ ok: true, route: '/v1/embeddings' }));
    }) as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/embeddings', {
          method: 'POST',
          headers: { ...VALID_AUTH, 'Content-Type': 'application/json' },
          body: JSON.stringify({ input: 'hi' }),
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type')).toContain('application/json');
    expect(seen[0]).toBe('https://edge-gw.example.test/v1/embeddings');
    const body = (await res.json()) as { route: string };
    expect(body.route).toBe('/v1/embeddings');
  });

  it('rewrites gateway-unmatched 404 to the core backend (X-Edge-Gateway-Unmatched)', async () => {
    const seen: string[] = [];
    const fetchImpl = (async (input: RequestInfo | URL) => {
      seen.push(String(input));
      return seen.length === 1
        ? makeResponse(404, 'unmatched', 'application/json', { 'X-Edge-Gateway-Unmatched': '1' })
        : makeResponse(200, JSON.stringify({ served: 'core' }));
    }) as typeof fetch;
    const res = await onRequest(
      {
        env: {
          SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test',
          SUPREMEAI_CORE_URL: 'https://core.example.test',
        },
        request: new Request('https://example.test/v1/memory/list', {
          method: 'GET',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(seen[1]).toBe('https://core.example.test/v1/memory/list');
    expect(res.status).toBe(200);
    const body = (await res.json()) as { served: string };
    expect(body.served).toBe('core');
  });

  it('answers CORS preflight with 204', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', { method: 'OPTIONS' }),
    });
    expect(res.status).toBe(204);
  });

  it('passes upstream 401 JSON through untouched (auth gate stays upstream, structure stays JSON)', async () => {
    const fetchImpl = (async () =>
      makeResponse(401, JSON.stringify({ error: { message: 'Authentication required.' } }))) as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/moderations', {
          method: 'POST',
          headers: VALID_AUTH,
          body: '{}',
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(401);
    const body = (await res.json()) as { error: { message: string } };
    expect(body.error.message).toBe('Authentication required.');
  });

  it('falls back to the configured backup origin when the primary is 503', async () => {
    const seen: string[] = [];
    const fetchImpl = (async (input: RequestInfo | URL) => {
      seen.push(String(input));
      return seen.length === 1
        ? makeResponse(503, 'boom', 'text/plain')
        : makeResponse(200, JSON.stringify({ served: 'backup' }));
    }) as typeof fetch;
    const res = await onRequest(
      {
        env: {
          SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test',
          SUPREMEAI_CORE_URL: 'https://core.example.test',
          SUPREMEAI_BACKUP_CORE_URL: 'https://backup.example.test',
        },
        request: new Request('https://example.test/v1/models', {
          method: 'GET',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(seen[1]).toBe('https://backup.example.test/v1/models');
    expect(res.status).toBe(200);
    const body = (await res.json()) as { served: string };
    expect(body.served).toBe('backup');
  });

  it('never leaks a Cloudflare bot-challenge HTML shell — structured 503 JSON instead', async () => {
    const fetchImpl = (async () =>
      makeResponse(429, '<html>challenge</html>', 'text/html')) as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/models', {
          method: 'GET',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(503);
    expect(res.headers.get('content-type')).toContain('application/json');
    expect(res.headers.get('X-SupremeAI-Edge-Challenge')).toBe('1');
    const body = (await res.json()) as { code?: string };
    expect(body.code).toBe('CF_EDGE_CHALLENGE');
  });

  it('keeps upstream redirects same-origin (raw backend URLs never leak)', async () => {
    const fetchImpl = (async () =>
      makeResponse(302, '', 'text/plain', {
        location: 'https://edge-gw.example.test/v1/oauth/callback',
      })) as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/oauth/start', {
          method: 'GET',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(302);
    expect(res.headers.get('location')).toBe('/v1/oauth/callback');
  });

  it('preserves SSE streaming headers without buffering', async () => {
    const fetchImpl = (async () =>
      makeResponse(200, 'data: {"delta":"x"}\n\n', 'text/event-stream')) as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/stream/chat', {
          method: 'POST',
          headers: VALID_AUTH,
          body: '{}',
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('no-cache, no-transform');
    expect(res.headers.get('x-accel-buffering')).toBe('no');
  });

  it('answers 502 JSON when the upstream fetch itself throws', async () => {
    const fetchImpl = (async () => {
      throw new Error('network down');
    }) as unknown as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/models', {
          method: 'GET',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(502);
    expect(res.headers.get('content-type')).toContain('application/json');
    const body = (await res.json()) as { detail?: string };
    expect(body.detail).toBe('network down');
  });
});
