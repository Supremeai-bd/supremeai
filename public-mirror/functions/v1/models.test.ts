// @vitest-environment node
// বাংলা মন্তব্য (#3309): merge-কৃত `/v1/models` এজ-প্রক্সির চুক্তি-লক — প্রত্যাখ্যান-পথগুলি
// সবসময় কাঠামোবদ্ধ JSON ফেরত দেয় (পুরনো SPA-HTML-200 রিগ্রেশন অসম্ভব), বৈধ auth-এ গেটওয়ের
// সৎ 200/401 passthrough হয়, নেটওয়ার্ক ব্যর্থতায় বানানো তালিকা নয় — সৎ 502।
import { describe, expect, it } from 'vitest';
import { onRequest } from './models';

const VALID_AUTH = { Authorization: 'Bearer real-token-123' };

function makeJson(status: number, body: unknown, extraHeaders: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...extraHeaders },
  });
}

describe('/v1/models edge endpoint (#3309)', () => {
  it('rejects non-GET/HEAD methods with 405 JSON', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', { method: 'POST' }),
    });
    expect(res.status).toBe(405);
    expect(res.headers.get('content-type')).toContain('application/json');
  });

  it('rejects missing caller auth with 401 JSON — the old SPA-HTML 200 regression is impossible', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', { method: 'GET' }),
    });
    expect(res.status).toBe(401);
    expect(res.headers.get('content-type')).toContain('application/json');
    const body = (await res.json()) as { error: { code?: string } };
    expect(body.error?.code).toBe('missing_api_key');
  });

  it('rejects placeholder caller auth ("guest") with 401', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', {
        method: 'GET',
        headers: { Authorization: 'Bearer guest' },
      }),
    });
    expect(res.status).toBe(401);
    expect(res.headers.get('content-type')).toContain('application/json');
  });

  it('rejects disallowed browser Origin with 403', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', {
        method: 'GET',
        headers: { Origin: 'https://evil.example.com', ...VALID_AUTH },
      }),
    });
    expect(res.status).toBe(403);
    expect(res.headers.get('content-type')).toContain('application/json');
  });

  it('answers CORS preflight with 204', async () => {
    const res = await onRequest({
      env: {},
      request: new Request('https://example.test/v1/models', { method: 'OPTIONS' }),
    });
    expect(res.status).toBe(204);
  });

  it('relays a credentialed GET to the configured edge gateway /v1/models and passes JSON through', async () => {
    const seen: Array<{ url: string; auth: string }> = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = (init?.headers as Headers | undefined) || new Headers();
      seen.push({ url: String(input), auth: headers.get('authorization') || '' });
      return makeJson(200, { object: 'list', data: [{ id: 'supreme-spark' }] });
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
    expect(res.status).toBe(200);
    expect(res.headers.get('content-type')).toContain('application/json');
    expect(seen[0]).toEqual({
      url: 'https://edge-gw.example.test/v1/models',
      auth: 'Bearer real-token-123',
    });
    const body = (await res.json()) as { object: string };
    expect(body.object).toBe('list');
  });

  it('maps a bare X-API-Key caller onto the Authorization/X-SupremeAI-Key pair (#377 contract)', async () => {
    const seen: Array<{ url: string; auth: string; supremeKey: string }> = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = (init?.headers as Headers | undefined) || new Headers();
      seen.push({
        url: String(input),
        auth: headers.get('authorization') || '',
        supremeKey: headers.get('x-supremeai-key') || '',
      });
      return makeJson(200, { object: 'list', data: [] });
    }) as unknown as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/models', {
          method: 'GET',
          headers: { 'X-API-Key': 'real-key-456' },
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(200);
    expect(seen[0].auth).toBe('Bearer real-key-456');
    expect(seen[0].supremeKey).toBe('real-key-456');
  });

  it('relays HEAD with no request body', async () => {
    const seenBodies: unknown[] = [];
    const fetchImpl = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      seenBodies.push(init?.body);
      return makeJson(200, { object: 'list', data: [] });
    }) as unknown as typeof fetch;
    const res = await onRequest(
      {
        env: { SUPREMEAI_EDGE_GATEWAY_URL: 'https://edge-gw.example.test' },
        request: new Request('https://example.test/v1/models', {
          method: 'HEAD',
          headers: VALID_AUTH,
        }),
      },
      fetchImpl
    );
    expect(res.status).toBe(200);
    expect(seenBodies[0]).toBeUndefined();
  });

  it('passes the gateway\u2019s own 401 JSON through untouched (honest auth passthrough)', async () => {
    const fetchImpl = (async () =>
      makeJson(401, {
        error: { message: 'Invalid API key.', type: 'authentication_error' },
      })) as unknown as typeof fetch;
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
    expect(res.status).toBe(401);
    expect(res.headers.get('content-type')).toContain('application/json');
    const body = (await res.json()) as { error: { message: string } };
    expect(body.error.message).toBe('Invalid API key.');
  });

  it('never fabricates a model list on upstream failure — structured 502 JSON instead', async () => {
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
    const body = (await res.json()) as { error: { type?: string } };
    expect(body.error.type).toBe('api_error');
  });

  it('maps upstream 5xx to a structured 502 (no HTML shell leaks)', async () => {
    const fetchImpl = (async () => makeJson(500, { error: 'boom' })) as unknown as typeof fetch;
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
  });
});
