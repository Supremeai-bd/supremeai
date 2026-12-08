import { describe, expect, it } from 'vitest';
import { createEdgeGatewayApp } from './app';

function captureUpstream() {
  const seen: { url: string; headers: Headers }[] = [];
  const mockFetch: typeof fetch = async (input, init) => {
    const url =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    seen.push({ url, headers: new Headers(init?.headers) });
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  return { app: createEdgeGatewayApp({ fetch: mockFetch }), seen };
}

describe('edge-gateway <-> backend seam flows', () => {
  it('flow refresh-cookie: session cookie crosses the seam for session stamping', async () => {
    const { app, seen } = captureUpstream();
    await app.request(
      'https://supremeai.live/v1/chat/completions',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          cookie: 'supremeai_session=abc; Path=/',
          authorization: 'Bearer sess-token',
        },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] }),
      },
      {}
    );
    const upstream = seen.find((s) => s.url.includes('/v1/chat/completions'));
    expect(upstream).toBeDefined();
    expect(upstream!.headers.get('cookie')).toBe('supremeai_session=abc; Path=/');
    expect(upstream!.headers.get('authorization')).toBe('Bearer sess-token');
  });

  it('flow admin-token: x-admin-token crosses the seam but host spoofs never do', async () => {
    const { app, seen } = captureUpstream();
    await app.request(
      'https://supremeai.live/api/v1/admin/edge-seam-probe',
      {
        method: 'GET',
        headers: {
          'x-admin-token': 'adm-1',
          host: 'spoofed.invalid',
          'x-forwarded-host': 'spoofed.invalid',
        },
      },
      {}
    );
    const upstream = seen.find((s) => s.url.includes('/api/v1/admin/edge-seam-probe'));
    expect(upstream).toBeDefined();
    expect(upstream!.headers.get('x-admin-token')).toBe('adm-1');
    expect(upstream!.headers.get('x-forwarded-host')).toBe('supremeai.live');
  });

  it('flow sse-chat: guest chat mints a token and the stream crosses with matrix headers only', async () => {
    const seen: { url: string; headers: Headers }[] = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      seen.push({ url, headers: new Headers(init?.headers) });
      if (url.endsWith('/api/v1/auth/guest')) {
        return new Response(JSON.stringify({ access_token: 'gtok_1' }), {
          status: 200,
          headers: {
            'Content-Type': 'application/json',
            'Set-Cookie': 'supremeai_guest=1; Path=/; HttpOnly',
          },
        });
      }
      return new Response('data: {"delta":"hi"}\n\n', {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      });
    };
    const app = createEdgeGatewayApp({ fetch: mockFetch });
    const res = await app.request(
      'https://supremeai.live/api/v1/stream/chat',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-evil-header': 'leak?' },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] }),
      },
      {}
    );
    expect(res.status).toBe(200);
    const upstream = seen.find((s) => s.url.includes('/api/v1/stream/chat'));
    expect(upstream).toBeDefined();
    expect(upstream!.headers.get('x-evil-header')).toBeNull();
    expect(upstream!.headers.get('authorization')).toBe('Bearer gtok_1');
  });
});
