import { describe, expect, it, vi } from 'vitest';
import { createEdgeGatewayApp } from '../app';

const UPSTREAM = 'https://gateway.test';
const env = { SUPREMEAI_BACKEND_URL: UPSTREAM };
const auth = { Authorization: 'Bearer studio-session-fixture' };

function createApp(fetchImpl: typeof fetch) {
  return createEdgeGatewayApp({ fetch: fetchImpl });
}

describe('mounted API-key proxy contract (#2476)', () => {
  it('returns list upstream failures instead of a successful empty list', async () => {
    const upstream = vi.fn(async () =>
      Response.json({ detail: 'temporarily unavailable' }, { status: 503 })
    );
    const app = createApp(upstream as unknown as typeof fetch);

    const response = await app.request(
      'https://edge.test/api/api-keys',
      { headers: auth },
      env
    );

    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ detail: 'temporarily unavailable' });
    expect(upstream).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['PATCH', '/api/api-keys/key-1'],
    ['POST', '/api/api-keys/key-1/revoke'],
    ['DELETE', '/api/api-keys/key-1'],
  ])('preserves %s upstream mutation failures for %s', async (method, path) => {
    const upstream = vi.fn(async () =>
      Response.json({ detail: 'mutation was not committed' }, { status: 502 })
    );
    const app = createApp(upstream as unknown as typeof fetch);
    const response = await app.request(
      `https://edge.test${path}`,
      {
        method,
        headers: { ...auth, 'Content-Type': 'application/json' },
        ...(method === 'DELETE' ? {} : { body: '{}' }),
      },
      env
    );

    expect(response.status).toBe(502);
    const body = (await response.json()) as Record<string, unknown>;
    expect(body.detail).toBe('mutation was not committed');
    expect(body.success).not.toBe(true);
    expect(upstream).toHaveBeenCalledTimes(1);
  });

  it('forwards selected-key probes to the Gateway and preserves explicit unsupported status', async () => {
    let forwardedUrl = '';
    let forwardedHeaders: Headers | undefined;
    const upstream = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      forwardedUrl = String(input);
      forwardedHeaders = new Headers(init?.headers);
      return Response.json(
        { detail: 'Selected-key provider connectivity probing is unsupported.' },
        { status: 501 }
      );
    });
    const app = createApp(upstream as unknown as typeof fetch);

    const response = await app.request(
      'https://edge.test/api/api-keys/key-1/probe',
      {
        method: 'POST',
        headers: { ...auth, 'Content-Type': 'application/json' },
        body: '{}',
      },
      env
    );

    expect(response.status).toBe(501);
    expect(new URL(forwardedUrl).origin).toBe(UPSTREAM);
    expect(new URL(forwardedUrl).pathname).toBe('/api/api-keys/key-1/probe');
    expect(new URL(forwardedUrl).pathname).not.toBe('/health');
    expect(forwardedHeaders?.get('authorization')).toBe(auth.Authorization);
    expect((await response.json()).detail).toContain('probing is unsupported');
    expect(upstream).toHaveBeenCalledTimes(1);
  });

  it('returns 502 when the Gateway cannot be reached instead of a success-shaped mutation', async () => {
    const upstream = vi.fn(async () => {
      throw new Error('private transport detail');
    });
    const app = createApp(upstream as unknown as typeof fetch);

    const response = await app.request(
      'https://edge.test/api/api-keys/key-1/revoke',
      { method: 'POST', headers: auth },
      env
    );

    expect(response.status).toBe(502);
    const body = (await response.json()) as Record<string, unknown>;
    expect(body.success).toBe(false);
    expect(body.error).toBe('API-key Gateway is unavailable.');
    expect(JSON.stringify(body)).not.toContain('private transport detail');
    expect(upstream).toHaveBeenCalledTimes(1);
  });
});
