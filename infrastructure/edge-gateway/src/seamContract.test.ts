/**
 * বাংলা মন্তব্য: EDGE ↔ BACKEND SEAM CONTRACT (Task 9 Phase 1, issue #1872)।
 * এই ফাইলটি এজ গেটওয়ে থেকে কোর ব্যাকএন্ডের দিকে যাওয়া সীমান্ত-চুক্তিটি পিন করে:
 *
 *   1. Upstream origin resolution — env precedence + trailing-slash normalization.
 *   2. Header forwarding allowlist — auth/cookie/key যায়, বাকি সব (host, মনগড়
 *      X-*-হেডার) থাকে না; X-Forwarded-* স্ট্যাম্প ঠিক আকারে যায়।
 *   3. Client-IP chain — cf-connecting-ip অগ্রাধিকার, শুধু প্রথম হপ।
 *
 * কেন: এই সিল ভাঙলে (হেডার লিক, origin রিসল্যুশন পরিবর্তন, ফরওয়ার্ড-তালিকা
 * পরিবর্তন) প্রতিটি রুট-টেস্ট সবুজ থাকতে পারে, কিন্তু প্রোডাকশন প্রক্সি আচরণ
 * বদলে যেত। একটি seam contract সেই পরিবর্তনকে লাল করে।
 */

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { createEdgeGatewayApp } from './app';
import {
  DEFAULT_UPSTREAM_ORIGIN,
  buildUpstreamForwardHeaders,
  resolveUpstreamOrigin,
} from './lib/edgeRuntime';

// বাংলা: seam-contract JSON — এক ফাইল, দুই পাশের সত্য-সূত্র (edge পাঠায়,
// gateway আশা করে)। gateway-পাশের assert: gateway/tests/test_edge_seam_contract.py।
const seamContract = JSON.parse(
  readFileSync(
    resolve(dirname(fileURLToPath(import.meta.url)), '../../../config/edge-backend-seam-contract.json'),
    'utf-8'
  )
) as {
  hops: {
    edge_to_gateway: {
      forward_allowlist: string[];
      stripped_before_upstream: string[];
      deny: string[];
      stamps: Record<string, string>;
    };
  };
  flows: string[];
};

describe('seam contract — upstream origin resolution', () => {
  it('honors SUPREMEAI_BACKEND_URL over BACKEND_API_URL and strips trailing slashes', () => {
    // Given env with both overrides (first wins) and a trailing slash
    const env = {
      SUPREMEAI_BACKEND_URL: 'https://backend-a.example/',
      BACKEND_API_URL: 'https://backend-b.example',
    };
    // When resolved
    // Then the first override wins without trailing slash
    expect(resolveUpstreamOrigin(env)).toBe('https://backend-a.example');
  });

  it('falls back to BACKEND_API_URL then the pinned default origin', () => {
    expect(resolveUpstreamOrigin({ BACKEND_API_URL: 'https://backend-b.example//' })).toBe(
      'https://backend-b.example'
    );
    expect(resolveUpstreamOrigin({})).toBe(DEFAULT_UPSTREAM_ORIGIN);
    expect(resolveUpstreamOrigin(undefined)).toBe(DEFAULT_UPSTREAM_ORIGIN);
  });
});

describe('seam contract — upstream forward-header allowlist', () => {
  const incoming = new URL('https://supremeai.live/v1/chat/completions?x=1');

  it('forwards exactly the allowlisted client headers (auth, cookie, key, content-type)', () => {
    // Given a client request carrying allowlisted and non-allowlisted headers
    const request = new Request(incoming, {
      headers: {
        authorization: 'Bearer sk-live-token',
        cookie: 'session=abc',
        'x-supremeai-key': 'key-1',
        'content-type': 'application/json',
        'x-request-id': 'req-9',
        'x-evil-header': 'should-not-leak',
        host: 'spoofed.invalid',
        'x-forwarded-host': 'spoofed.invalid',
      },
    });

    // When the seam builds upstream headers
    const out = buildUpstreamForwardHeaders(request, incoming);

    // Then allowlisted headers pass through
    expect(out.get('authorization')).toBe('Bearer sk-live-token');
    expect(out.get('cookie')).toBe('session=abc');
    expect(out.get('x-supremeai-key')).toBe('key-1');
    expect(out.get('content-type')).toBe('application/json');
    expect(out.get('x-request-id')).toBe('req-9');

    // And non-allowlisted headers never cross the seam (no leak, no spoof)
    expect(out.get('x-evil-header')).toBeNull();
    expect(out.get('host')).toBeNull();

    // And the X-Forwarded-* stamps come from the incoming URL, not client claims
    expect(out.get('x-forwarded-host')).toBe('supremeai.live');
    expect(out.get('x-forwarded-proto')).toBe('https');
  });

  it('stamps X-Forwarded-For from cf-connecting-ip first, else first hop of x-forwarded-for', () => {
    // Given CF-Connecting-IP and a multi-hop X-Forwarded-For
    const withCf = new Request(incoming, {
      headers: {
        'cf-connecting-ip': '9.9.9.9',
        'x-forwarded-for': '1.1.1.1, 2.2.2.2',
      },
    });
    // Then CF wins and only one hop is forwarded
    expect(buildUpstreamForwardHeaders(withCf, incoming).get('x-forwarded-for')).toBe('9.9.9.9');

    // Given no CF header and a multi-hop chain
    const withXff = new Request(incoming, {
      headers: { 'x-forwarded-for': '1.1.1.1, 2.2.2.2' },
    });
    // Then only the first hop is forwarded (loop-hardening)
    expect(buildUpstreamForwardHeaders(withXff, incoming).get('x-forwarded-for')).toBe('1.1.1.1');
  });
});

describe('seam contract — proxied request as observed at the fetch boundary', () => {
  it('sends the allowlisted headers upstream to the resolved origin and nothing else', async () => {
    // Given a capture-recording upstream fetch
    let capturedUrl = '';
    let capturedHeaders: Headers | null = null;
    const mockFetch: typeof fetch = async (input, init) => {
      capturedUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      capturedHeaders = new Headers(init?.headers);
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    // When a proxied call crosses the catch-all with mixed headers
    const app = createEdgeGatewayApp({ fetch: mockFetch });
    const res = await app.request(
      'https://supremeai.live/v1/chat/completions',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          authorization: 'Bearer seam-token',
          'x-supremeai-key': 'seam-key',
          'x-evil-header': 'should-not-leak',
        },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] }),
      },
      {}
    );
    expect(res.status).toBe(200);
    expect(capturedHeaders).not.toBeNull();

    // Then the upstream call targets the resolved default origin
    expect(capturedUrl.startsWith(DEFAULT_UPSTREAM_ORIGIN)).toBe(true);

    // And the seam forwarded the allowlisted auth surface only
    expect(capturedHeaders!.get('authorization')).toBe('Bearer seam-token');
    expect(capturedHeaders!.get('x-supremeai-key')).toBe('seam-key');
    expect(capturedHeaders!.get('content-type')).toBe('application/json');
    expect(capturedHeaders!.get('x-evil-header')).toBeNull();
    expect(capturedHeaders!.get('host')).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// seam-contract JSON driven asserts (matrix = single source of truth)
// ---------------------------------------------------------------------------

describe('seam contract matrix — edge side agrees with config/edge-backend-seam-contract.json', () => {
  it('forwards exactly the matrix allowlist and never a matrix-denied header', () => {
    const incoming = new URL('https://supremeai.live/v1/chat/completions');
    const allow = seamContract.hops.edge_to_gateway.forward_allowlist;
    const deny = seamContract.hops.edge_to_gateway.deny;

    // Given a request carrying EVERY allowlisted and EVERY denied header
    const headers: Record<string, string> = {};
    for (const name of allow) headers[name] = `val-${name}`;
    for (const name of deny) headers[name] = `spoof-${name}`;
    headers['x-forwarded-host'] = 'spoof-invalid'; // client-claimable stamp input
    const out = buildUpstreamForwardHeaders(new Request(incoming, { headers }), incoming);

    // Then each allowlisted header crosses the seam
    for (const name of allow) {
      expect(out.get(name), `allowlist ${name}`).toBe(`val-${name}`);
    }

    // And no denied header (or client-spoofed stamp) crosses it
    for (const name of deny) {
      expect(out.get(name), `deny ${name}`).toBeNull();
    }
    expect(out.get('x-forwarded-host')).toBe('supremeai.live');
  });

  it('strips x-turnstile-token before upstream on every proxied request (#787 strip doctrine)', () => {
    // Given a client-sent turnstile token (it IS in the transit list)
    const incoming = new URL('https://supremeai.live/v1/chat/completions');
    const out = buildUpstreamForwardHeaders(
      new Request(incoming, {
        headers: {
          'x-turnstile-token': 'cf-token-raw',
          authorization: 'Bearer t',
          cookie: 'c=1',
        },
      }),
      incoming
    );
    // Then the raw token is present at build time (enforceAuthCaptcha deletes it)
    expect(out.get('x-turnstile-token')).toBe('cf-token-raw');
    // And the matrix records the strip as its own class
    expect(seamContract.hops.edge_to_gateway.stripped_before_upstream.join(' ')).toContain(
      'x-turnstile-token'
    );
  });
});

describe('3-hop smoke (worker.fetch -> gateway stub) — matrix-validated flows', () => {
  const flowSet = new Set(seamContract.flows);
  expect(flowSet.has('login+turnstile')).toBe(true);

  function captureUpstream(): { app: ReturnType<typeof createEdgeGatewayApp>; seen: { url: string; headers: Headers }[] } {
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

  function assertMatrix(headers: Headers, expected: Record<string, string>) {
    const deny = seamContract.hops.edge_to_gateway.deny;
    for (const [name, value] of Object.entries(expected)) {
      expect(headers.get(name), `expected ${name}`).toBe(value);
    }
    for (const name of deny) {
      if (name in expected) continue;
      expect(headers.get(name), `denied ${name}`).toBeNull();
    }
  }

  it('flow login+turnstile: edge verifies the token, strips it (#787), then proxies the login', async () => {
    // Given the captcha seam is armed (secret configured) and the stub plays
    // BOTH the Turnstile siteverify hop and the gateway hop
    const seen: { url: string; headers: Headers }[] = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      seen.push({ url, headers: new Headers(init?.headers) });
      if (new URL(url).hostname === 'challenges.cloudflare.com') {
        return new Response(JSON.stringify({ success: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };
    const app = createEdgeGatewayApp({ fetch: mockFetch });
    const res = await app.request(
      'https://supremeai.live/api/auth/login',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Turnstile-Token': 'cf-token-1',
          Origin: 'https://supremeai-studio.pages.dev',
        },
        body: JSON.stringify({ email: 'a@b.c', password: 'pw' }),
      },
      { TURNSTILE_SECRET_KEY: 'ts-secret' }
    );
    expect(res.status).toBeLessThan(600);

    // Then the Turnstile verification hop fired (3-hop smoke, hop 2)
    expect(seen.some((s) => new URL(s.url).hostname === 'challenges.cloudflare.com')).toBe(true);

    // And the gateway hop carried the login WITHOUT the raw turnstile token
    const upstream = seen.find((s) => s.url.includes('/api/auth/login'));
    expect(upstream).toBeDefined();
    assertMatrix(upstream!.headers, { 'content-type': 'application/json' });
    expect(upstream!.headers.get('x-turnstile-token')).toBeNull();
  });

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
    assertMatrix(upstream!.headers, {
      cookie: 'supremeai_session=abc; Path=/',
      authorization: 'Bearer sess-token',
    });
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
    assertMatrix(upstream!.headers, { 'x-admin-token': 'adm-1' });
    expect(upstream!.headers.get('x-forwarded-host')).toBe('supremeai.live');
  });

  it('flow sse-chat: guest chat mints a token and the stream crosses with matrix headers only', async () => {
    // Given a stub that answers the guest-mint hop like the gateway does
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
    assertMatrix(upstream!.headers, { 'content-type': 'application/json' });
    expect(upstream!.headers.get('x-evil-header')).toBeNull();
    expect(upstream!.headers.get('authorization')).toBe('Bearer gtok_1');
  });
});
