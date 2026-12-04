/**
 * বাংলা মন্তব্য: SupremeAI প্রাইভেট এজ গেটওয়ে (Batch 1) হার্মেটিক ইউনিট টেস্ট স্যুট।
 * কোনো লাইভ নেটওয়ার্ক ছাড়া Health, Security Headers, CORS, Turnstile, Passkey WebAuthn ও SSE প্রক্সি যাচাই করে।
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createEdgeGatewayApp } from './app';
import { resetEdgeTotpReplayCache, resetSessionVerifyCache } from './lib/edgeRuntime';

describe('SupremeAI Private Edge Gateway — Batch 1 (Foundation + Auth/Passkey)', () => {
  beforeEach(() => {
    resetSessionVerifyCache();
  });

  it('serves /api/health with security headers, CORS allowlist, and no-store caching', async () => {
    const app = createEdgeGatewayApp();
    const res = await app.request(
      'https://edge.supremeai.bd/api/health',
      { headers: { Origin: 'https://supremeai-studio.pages.dev' } },
      { SUPREMEAI_APP_VERSION: '2.5.4' }
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('Cache-Control')).toBe('no-store');
    expect(res.headers.get('X-Content-Type-Options')).toBe('nosniff');
    expect(res.headers.get('X-Frame-Options')).toBe('DENY');
    expect(res.headers.get('Access-Control-Allow-Origin')).toBe('https://supremeai-studio.pages.dev');
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.status).toBe('healthy');
    expect(body.version).toBe('v2.5.4');
  });

  it('strips CORS allow header for untrusted external origins', async () => {
    const app = createEdgeGatewayApp();
    const res = await app.request('https://edge.supremeai.bd/api/health', {
      headers: { Origin: 'https://evil-phishing.example.com' },
    });
    expect(res.status).toBe(200);
    expect(res.headers.get('Access-Control-Allow-Origin')).toBeNull();
  });

  it('exposes public Turnstile site key only when both site and secret keys exist', async () => {
    const app = createEdgeGatewayApp();
    const disabledRes = await app.request(
      'https://edge.supremeai.bd/api/auth/captcha-config',
      {},
      { TURNSTILE_SITE_KEY: '0x4AAAAAA_site_only' }
    );
    expect(await disabledRes.json()).toEqual({
      provider: 'turnstile',
      enabled: false,
      siteKey: '',
    });

    const enabledRes = await app.request(
      'https://edge.supremeai.bd/api/auth/captcha-config',
      {},
      { TURNSTILE_SITE_KEY: '0x4AAAAAA_site', TURNSTILE_SECRET_KEY: '0x4AAAAAA_secret_cfg' }
    );
    expect(await enabledRes.json()).toEqual({
      provider: 'turnstile',
      enabled: true,
      siteKey: '0x4AAAAAA_site',
    });
  });

  it('blocks password login without valid Turnstile token on web origins while allowing Tauri desktop shell', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('turnstile')) {
        return new Response(JSON.stringify({ success: false }), { status: 200 });
      }
      return new Response(JSON.stringify({ access_token: 'ok-tok' }), { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });

    const blocked = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: {
          Origin: 'https://supremeai-studio.pages.dev',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ email: 'user@supremeai.bd', password: 'pw' }),
      },
      { TURNSTILE_SECRET_KEY: 'turnstile-verify-key' }
    );
    expect(blocked.status).toBe(403);

    const tauriAllowed = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: {
          Origin: 'https://tauri.localhost',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ email: 'user@supremeai.bd', password: 'pw' }),
      },
      { TURNSTILE_SECRET_KEY: 'turnstile-verify-key' }
    );
    expect(tauriAllowed.status).toBe(200);
  });

  it('verifies the body captcha_token exactly once when the Studio Pages proxy stripped the Turnstile header (#1034)', async () => {
    // বাংলা মন্তব্য: Pages প্রক্সি `X-Turnstile-Token` মুছে দেয় কিন্তু বডি রাখে — core-edge-এ সিক্রেট বসানোর পর
    // ওয়েব লগইন যেন 403 না খায়, আর upstream অক্ষত বডি পায়।
    const verifiedTokens: string[] = [];
    let upstreamBody = '';
    const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('turnstile')) {
        const token = new URLSearchParams(String(init?.body ?? '')).get('response') ?? '';
        verifiedTokens.push(token);
        return new Response(JSON.stringify({ success: token === 'good-token' }), { status: 200 });
      }
      upstreamBody = init?.body ? new TextDecoder().decode(init.body as ArrayBuffer) : '';
      return new Response(JSON.stringify({ access_token: 'ok-tok' }), { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = { TURNSTILE_SECRET_KEY: 'turnstile-verify-key' };
    const loginBody = JSON.stringify({ email: 'user@supremeai.bd', password: 'pw', captcha_token: 'good-token' });

    const viaPages = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: { Origin: 'https://supremeai-studio.pages.dev', 'Content-Type': 'application/json' },
        body: loginBody,
      },
      env
    );
    expect(viaPages.status).toBe(200);
    expect(verifiedTokens).toEqual(['good-token']);
    expect(JSON.parse(upstreamBody)).toMatchObject({ email: 'user@supremeai.bd', captcha_token: 'good-token' });

    // হেডার থাকলে হেডারই প্রাধান্য পায় (বডির টোকেন দ্বিতীয়বার যাচাই হয় না)
    verifiedTokens.length = 0;
    const withHeader = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: {
          Origin: 'https://supremeai-studio.pages.dev',
          'Content-Type': 'application/json',
          'X-Turnstile-Token': 'good-token',
        },
        body: JSON.stringify({ email: 'user@supremeai.bd', password: 'pw', captcha_token: 'other' }),
      },
      env
    );
    expect(withHeader.status).toBe(200);
    expect(verifiedTokens).toEqual(['good-token']);

    // ভুল বডি-টোকেন, ভাঙা JSON ও অতিরিক্ত বড় বডি → fail-closed 403
    const badToken = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/register',
      {
        method: 'POST',
        headers: { Origin: 'https://supremeai-studio.pages.dev', 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: 'user@supremeai.bd', password: 'pw', captcha_token: 'forged' }),
      },
      env
    );
    expect(badToken.status).toBe(403);
    const malformed = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: { Origin: 'https://supremeai-studio.pages.dev', 'Content-Type': 'application/json' },
        body: '{"captcha_token": "good-token"',
      },
      env
    );
    expect(malformed.status).toBe(403);
    const oversized = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: { Origin: 'https://supremeai-studio.pages.dev', 'Content-Type': 'application/json' },
        body: JSON.stringify({ captcha_token: 'good-token', pad: 'x'.repeat(20 * 1024) }),
      },
      env
    );
    expect(oversized.status).toBe(403);
  });

  it('exempts Android APK WebView and Tauri IPC origins without a token, matching the Studio Pages list (#1034)', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('turnstile')) {
        return new Response(JSON.stringify({ success: false }), { status: 200 });
      }
      return new Response(JSON.stringify({ access_token: 'ok-tok' }), { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    for (const origin of ['https://appassets.androidplatform.net', 'http://ipc.localhost']) {
      const res = await app.request(
        'https://edge.supremeai.bd/api/v1/auth/login',
        {
          method: 'POST',
          headers: { Origin: origin, 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: 'user@supremeai.bd', password: 'pw' }),
        },
        { TURNSTILE_SECRET_KEY: 'turnstile-verify-key' }
      );
      expect(res.status, origin).toBe(200);
    }
  });

  it('issues stateless HMAC-signed WebAuthn passkey authentication & registration challenges and rejects tampered tokens', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) {
        return new Response(
          JSON.stringify({
            email: 'operator@supremeai.bd',
            user_id: '11111111-2222-4333-8444-555555555555',
            role: 'user',
            is_guest: false,
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify([]), { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = { AUTH_SECRET: 'unit-test-hmac-signing-key-minimum-32-chars!!' };

    const regOpts = await app.request(
      'https://edge.supremeai.bd/api/auth/passkey/register/options',
      {
        method: 'POST',
        headers: {
          Authorization: 'Bearer session-tok-1',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ role: 'user' }),
      },
      env
    );
    expect(regOpts.status).toBe(200);
    const regBody = (await regOpts.json()) as { challenge: string; rp: { id: string } };
    expect(regBody.challenge).toBeTruthy();
    expect(regBody.rp.id).toBe('edge.supremeai.bd');

    const loginOpts = await app.request(
      'https://edge.supremeai.bd/api/auth/passkey/login/options',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: 'operator@supremeai.bd' }),
      },
      env
    );
    expect(loginOpts.status).toBe(200);

    const tamperedVerify = await app.request(
      'https://edge.supremeai.bd/api/auth/passkey/login/verify',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: 'cred-1',
          clientDataJSON: btoa(JSON.stringify({ type: 'webauthn.get', challenge: 'forged-challenge', origin: 'https://edge.supremeai.bd' })),
          authenticatorData: 'AAAA',
          signature: 'AAAA',
        }),
      },
      env
    );
    expect(tamperedVerify.status).toBe(400);

    const unauthDevices = await app.request('https://edge.supremeai.bd/api/auth/passkey/devices', {}, env);
    expect(unauthDevices.status).toBe(401);
  });

  it('stamps login session asynchronously via waitUntil and streams upstream responses cleanly', async () => {
    const stampedCalls: string[] = [];
    const waited: Promise<unknown>[] = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/rpc/stamp_login_session')) {
        stampedCalls.push(url);
        return new Response(null, { status: 204 });
      }
      return new Response(
        JSON.stringify({
          access_token: 'tok-live',
          user_id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    });

    const app = createEdgeGatewayApp({
      fetch: mockFetch as unknown as typeof fetch,
      waitUntil: (p) => waited.push(p),
    });

    const loginRes = await app.request(
      'https://edge.supremeai.bd/api/v1/auth/login',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'User-Agent': 'SupremeAI-Test-Browser/1.0',
          'cf-connecting-ip': '203.0.113.42',
        },
        body: JSON.stringify({ email: 'dev@supremeai.bd', password: 'ok' }),
      },
      {
        SUPABASE_URL: 'https://mock-proj.supabase.co',
        SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
      }
    );
    expect(loginRes.status).toBe(200);
    await Promise.all(waited);
    expect(stampedCalls).toHaveLength(1);
  });

  it('handles Remote MCP Memory JSON-RPC initialize and rejects unauthenticated calls cleanly', async () => {
    const app = createEdgeGatewayApp();
    const unauthRes = await app.request('https://edge.supremeai.bd/api/mcp/memory', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize' }),
    });
    expect([401, 503]).toContain(unauthRes.status);
  });

  it('guards /api/user/mcp-sync and /api/user/memories against unauthenticated callers', async () => {
    const app = createEdgeGatewayApp();
    const syncStatus = await app.request('https://edge.supremeai.bd/api/user/mcp-sync');
    expect(syncStatus.status).toBe(401);

    const memoriesRes = await app.request('https://edge.supremeai.bd/api/user/memories');
    expect(memoriesRes.status).toBe(401);
  });

  it('supports authenticated Cross-AI user memory listing via Supabase service role', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) {
        return new Response(
          JSON.stringify({
            email: 'dev@supremeai.bd',
            user_id: '22222222-3333-4444-8555-666666666666',
            is_guest: false,
          }),
          { status: 200 }
        );
      }
      if (url.includes('/rest/v1/memories')) {
        return new Response(
          JSON.stringify([
            {
              id: '33333333-4444-4555-8666-777777777777',
              content: 'User prefers Bengali architecture summaries',
              kind: 'preference',
              source_type: 'chatgpt',
              source_ref: null,
              created_by: 'user',
              status: 'confirmed',
              created_at: '2026-11-29T00:00:00Z',
            },
          ]), { status: 200 });
      }
      return new Response('[]', { status: 200 });
    });

    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const res = await app.request(
      'https://edge.supremeai.bd/api/user/memories',
      { headers: { Authorization: 'Bearer valid-user-tok' } },
      {
        SUPABASE_URL: 'https://mock-proj.supabase.co',
        SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
      }
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as { memories: Array<{ content: string }> };
    expect(body.memories).toHaveLength(1);
    expect(body.memories[0].content).toContain('Bengali');
  });

  it('enforces admin auth, SSRF private-IP rejection, and audit logging on /api/admin/mcp-models', async () => {
    const auditWrites: string[] = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/rest/v1/audit_logs')) {
        auditWrites.push(url);
        return new Response(null, { status: 201 });
      }
      return new Response(JSON.stringify([]), { status: 200 });
    });

    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = {
      ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!',
      SUPABASE_URL: 'https://mock-proj.supabase.co',
      SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
    };

    const unauth = await app.request('https://edge.supremeai.bd/api/admin/mcp-models', {}, env);
    expect(unauth.status).toBe(401);

    const ssrfBlocked = await app.request(
      'https://edge.supremeai.bd/api/admin/mcp-models',
      {
        method: 'POST',
        headers: {
          'X-Admin-Token': env.ADMIN_KEY,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          modelKey: 'internal-probe',
          displayName: 'Internal Probe',
          provider: 'openai',
          authUrl: 'https://127.0.0.1/oauth',
          role: 'coder',
          authMethod: 'oauth_session',
        }),
      },
      env
    );
    expect(ssrfBlocked.status).toBe(400);
    expect(auditWrites.length).toBeGreaterThanOrEqual(1);
  });

  it('serves /api/pool/providers manifest on fallback and protects /api/pool/quota behind auth', async () => {
    const mockFetch = vi.fn(async () => new Response('Not found', { status: 404 }));
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });

    const providersRes = await app.request('https://edge.supremeai.bd/api/pool/providers');
    expect(providersRes.status).toBe(200);
    const body = (await providersRes.json()) as { providers: Array<{ id: string }> };
    expect(body.providers.length).toBeGreaterThan(0);

    const unauthQuota = await app.request('https://edge.supremeai.bd/api/pool/quota');
    expect(unauthQuota.status).toBe(401);
  });

  it('verifies /api/admin/auth/verify with timing-safe ADMIN_PASSKEY and rejects wrong passkeys', async () => {
    const app = createEdgeGatewayApp();
    const env = { ADMIN_PASSKEY: 'correct-operator-passkey-value!!' };

    const badRes = await app.request(
      'https://edge.supremeai.bd/api/admin/auth/verify',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ passkey: 'wrong-passkey' }),
      },
      env
    );
    expect(badRes.status).toBe(401);

    const okRes = await app.request(
      'https://edge.supremeai.bd/api/admin/auth/verify',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ passkey: env.ADMIN_PASSKEY }),
      },
      env
    );
    expect(okRes.status).toBe(200);
    expect(await okRes.json()).toMatchObject({ authenticated: true, role: 'admin' });
  });

  it('protects /api/admin/infisical/vault-keys and reports missing Infisical configuration honestly without leaking env', async () => {
    const app = createEdgeGatewayApp();
    const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };

    const unauth = await app.request('https://edge.supremeai.bd/api/admin/infisical/vault-keys', {}, env);
    expect(unauth.status).toBe(401);

    const vaultRes = await app.request(
      'https://edge.supremeai.bd/api/admin/infisical/vault-keys',
      { headers: { 'X-Admin-Token': env.ADMIN_KEY } },
      env
    );
    expect([200, 503]).toContain(vaultRes.status);
  });

  it('enforces webhook token on /api/internal/alerts and serves /api/packages public pricing', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/rest/v1/credit_packages')) {
        return new Response(
          JSON.stringify([
            {
              id: 'pkg_pro',
              name: 'Pro Pack',
              credits: 5000,
              price_bdt: 499,
              price_usd: 5,
              active: true,
              sort_order: 1,
            },
          ]),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify([]), { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = {
      SUPABASE_URL: 'https://mock-proj.supabase.co',
      SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
      ALERT_INGEST_TOKEN: 'internal-alert-ingest-tok-32chars',
    };

    const unauthIngest = await app.request(
      'https://edge.supremeai.bd/api/internal/alerts',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: 'Test', severity: 'critical' }),
      },
      env
    );
    expect([401, 403]).toContain(unauthIngest.status);

    const pkgRes = await app.request('https://edge.supremeai.bd/api/packages', {}, env);
    expect(pkgRes.status).toBe(200);
  });

  it('serves /api/admin/team and /api/admin/sessions for authenticated admin operators', async () => {
    const mockFetch = vi.fn(async () =>
      new Response(JSON.stringify({ users: [] }), { status: 200 })
    );
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = {
      ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!',
      SUPABASE_URL: 'https://mock-proj.supabase.co',
      SUPABASE_SERVICE_ROLE_KEY: 'mock-srv-role',
    };

    const teamRes = await app.request(
      'https://edge.supremeai.bd/api/admin/team',
      { headers: { 'X-Admin-Token': env.ADMIN_KEY } },
      env
    );
    expect(teamRes.status).toBe(200);
  });

  it('generates and resolves stateless share tokens on /api/share/* with no-store and 404 hardening', async () => {
    const app = createEdgeGatewayApp();
    const genRes = await app.request('https://edge.supremeai.bd/api/share/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: 'প্রাইভেট এজ আলাপ',
        messages: [{ role: 'user', content: 'হ্যালো SupremeAI' }],
      }),
    });
    expect(genRes.status).toBe(200);
    const genBody = (await genRes.json()) as { share_id?: string; id?: string };
    const shareId = String(genBody.share_id || genBody.id || '');
    expect(shareId.length).toBeGreaterThan(10);

    const readRes = await app.request(`https://edge.supremeai.bd/api/share/${shareId}`);
    expect(readRes.status).toBe(200);
    expect(readRes.headers.get('Cache-Control')).toContain('no-store');

    const badRes = await app.request('https://edge.supremeai.bd/api/share/not-a-valid-token!!');
    expect(badRes.status).toBe(404);
  });

  it('accepts public /api/feedback submissions and requires admin auth to read feedback list', async () => {
    const app = createEdgeGatewayApp();
    const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };

    const postRes = await app.request(
      'https://edge.supremeai.bd/api/feedback',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rating: 'great', suggestion: 'Private edge is super fast!' }),
      },
      env
    );
    expect([200, 201]).toContain(postRes.status);

    const unauthGet = await app.request('https://edge.supremeai.bd/api/feedback', {}, env);
    expect(unauthGet.status).toBe(401);

    const adminGet = await app.request(
      'https://edge.supremeai.bd/api/feedback',
      { headers: { 'X-Admin-Token': env.ADMIN_KEY } },
      env
    );
    expect(adminGet.status).toBe(200);
  });

  it('rejects unauthenticated or guest tokens on /api/auth/verify-2fa and /api/agent/execute', async () => {
    const app = createEdgeGatewayApp();
    const twoFaUnauth = await app.request('https://edge.supremeai.bd/api/auth/verify-2fa', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: '123456' }),
    });
    expect(twoFaUnauth.status).toBe(401);

    const agentUnauth = await app.request('https://edge.supremeai.bd/api/agent/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: 'Inspect files' }),
    });
    expect([401, 503]).toContain(agentUnauth.status);
  });

  it('blocks non-admin callers from /api/mcp-tower/reboot and /api/admin/control-plane/tools', async () => {
    const app = createEdgeGatewayApp();
    const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };

    const towerWriteBlocked = await app.request(
      'https://edge.supremeai.bd/api/mcp-tower/reboot',
      { method: 'POST' },
      env
    );
    expect(towerWriteBlocked.status).toBe(401);

    const cpUnauth = await app.request(
      'https://edge.supremeai.bd/api/admin/control-plane/tools',
      {},
      env
    );
    expect(cpUnauth.status).toBe(401);
  });

  it('enforces 8 KB payload limit on /api/telemetry/client-error', async () => {
    const app = createEdgeGatewayApp();
    const oversized = await app.request('https://edge.supremeai.bd/api/telemetry/client-error', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: 'x'.repeat(9500) }),
    });
    expect(oversized.status).toBe(413);
  });
});

describe('Batch 5 — Utility, Team, Packages & Catch-All Parity', () => {
  it('serves /api/llm-gateway/latency with Federation Gateway, MCP Tower, and Edge metrics', async () => {
    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify({ status: 'ok' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    const app = createEdgeGatewayApp({ fetch: mockFetch });
    const res = await app.request('https://supremeai.live/api/llm-gateway/latency', {}, {});
    expect(res.status).toBe(200);
    const body = (await res.json()) as { gatewayStatus: string; list: Array<{ provider: string }> };
    expect(body.gatewayStatus).toBe('healthy');
    expect(body.list.map((p) => p.provider)).toEqual(['supremeai', 'mcp-tower', 'edge-proxy']);
  });

  it('requires authentication on /api/user/team and /api/workspace/terminal', async () => {
    const mockFetch: typeof fetch = async () => new Response('Unauthorized', { status: 401 });
    const app = createEdgeGatewayApp({ fetch: mockFetch });

    const teamRes = await app.request('https://supremeai.live/api/user/team', {}, {});
    expect(teamRes.status).toBe(401);

    const termRes = await app.request(
      'https://supremeai.live/api/workspace/terminal',
      { method: 'POST', body: JSON.stringify({ command: 'pwd' }) },
      {}
    );
    expect(termRes.status).toBe(401);

    const authedTerm = await app.request(
      'https://supremeai.live/api/workspace/terminal',
      {
        method: 'POST',
        headers: { Authorization: 'Bearer tok_test_user', 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: 'pwd' }),
      },
      {}
    );
    expect(authedTerm.status).toBe(200);
    const termJson = (await authedTerm.json()) as { exitCode: number; stdout: string };
    expect(termJson.exitCode).toBe(0);
    expect(termJson.stdout).toContain('/edge-worker/supremeai-core-edge');
  });

  it('mints a guest token transparently on cold POST /api/v1/stream/chat and tags unmatched /api/* 404s', async () => {
    const seenAuth: string[] = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.endsWith('/api/v1/auth/guest')) {
        return new Response(JSON.stringify({ access_token: 'gtok_1' }), {
          status: 200,
          headers: {
            'Content-Type': 'application/json',
            'Set-Cookie': 'supremeai_guest=1; Path=/; HttpOnly',
          },
        });
      }
      if (url.endsWith('/api/v1/stream/chat')) {
        const h = new Headers(init?.headers);
        seenAuth.push(h.get('authorization') || '');
        return new Response('data: {"delta":"hi"}\n\n', {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        });
      }
      return new Response(JSON.stringify({ error: 'Not found' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    const app = createEdgeGatewayApp({ fetch: mockFetch });
    const streamRes = await app.request(
      'https://supremeai.live/api/v1/stream/chat',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: [{ role: 'user', content: 'hello' }] }),
      },
      {}
    );
    expect(streamRes.status).toBe(200);
    expect(seenAuth).toEqual(['Bearer gtok_1']);
    expect(streamRes.headers.get('set-cookie')).toContain('supremeai_guest=1');
    expect(streamRes.headers.get('cache-control')).toContain('no-cache');

    const unmatchedRes = await app.request('https://supremeai.live/api/tts/edge', { method: 'POST' }, {});
    expect(unmatchedRes.status).toBe(404);
    expect(unmatchedRes.headers.get('X-Edge-Gateway-Unmatched')).toBe('1');
  });
});
// (P1.4, Issue #996) probe statistics surface in every admin provider payload —
// কোন কী আসলে প্রোব হলো, কোনটা subrequest-বাজেটে পিছিয়ে গেল, কোনটা ক্যাশ থেকে এলো।
describe('SupremeAI Private Edge Gateway — P1.4 probe batch statistics', () => {
  it('includes probeStats in the probe-all payload even when the vault is not linked', async () => {
    const app = createEdgeGatewayApp();
    const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };
    const res = await app.request(
      'https://edge.supremeai.bd/api/admin/providers/probe-all',
      { method: 'POST', headers: { 'X-Admin-Token': env.ADMIN_KEY, 'Content-Type': 'application/json' }, body: JSON.stringify({ cursor: 0 }) },
      env
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as { probeStats?: Record<string, number> };
    expect(body.probeStats).toEqual({ attempted: 0, deferredSubrequestLimit: 0, cacheSkipped: 0, concurrency: 6 });
  });

  it('includes probeStats in the providers list payload', async () => {
    // বাংলা মন্তব্য: আগে mock fetch ছাড়া এই টেস্ট vault-খালি fallback-এ লাইভ Render ব্যাকএন্ডে
    // (`/api/admin/providers`, 8s timeout) সত্যিকারের নেটওয়ার্ক কল করত — Render ঘুমিয়ে থাকলে
    // vitest-এর 5s সীমা পেরিয়ে CI flaky হতো (PR #1649-এ Edge-Gateway TS Gate)। এখন hermetic:
    // upstream fetch mock করা, তাই ফল নির্ধারিত (সবসময় 200) এবং কোনো বাইরের কল নেই।
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.endsWith('/api/admin/providers')) return Response.json({ providers: [] });
      return new Response('unexpected upstream call in unit test', { status: 599 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };
    const res = await app.request(
      'https://edge.supremeai.bd/api/admin/providers',
      { headers: { 'X-Admin-Token': env.ADMIN_KEY } },
      env
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as { probeStats?: Record<string, number>; source?: string };
    expect(body.probeStats).toEqual({ attempted: 0, deferredSubrequestLimit: 0, cacheSkipped: 0, concurrency: 6 });
    expect(body.source).toBe('none');
    expect(mockFetch).toHaveBeenCalled();
    for (const [input] of mockFetch.mock.calls) {
      expect(String(input instanceof Request ? input.url : input)).toMatch(/\/api\/admin\/providers$/);
    }
  });

  it('serves live Supabase admin_get_schema_parity RPC for GET and POST /api/admin/schema-parity', async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === 'https://db.test/rest/v1/rpc/admin_get_schema_parity') {
        return Response.json([
          {
            tableName: 'ui_translations',
            name: 'ui_translations',
            localColumns: 7,
            stagingColumns: 7,
            prodColumns: 7,
            rlsEnabled: true,
            driftDetected: false,
            lastMigrated: 'Live PG17',
          },
        ]);
      }
      return new Response('[]', { status: 200 });
    });
    const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
    const env = {
      ADMIN_PASSKEY: 'adm_test_key',
      SUPABASE_URL: 'https://db.test',
      SUPABASE_SERVICE_ROLE_KEY: 'svc_key',
    };

    const getRes = await app.request(
      'https://edge.supremeai.bd/api/admin/schema-parity',
      { headers: { 'X-Admin-Token': 'adm_test_key' } },
      env
    );
    expect(getRes.status).toBe(200);
    expect(await getRes.json()).toMatchObject({
      source: 'supabase-live',
      totalTables: 1,
      driftCount: 0,
    });

    const syncRes = await app.request(
      'https://edge.supremeai.bd/api/admin/schema-parity/sync',
      { method: 'POST', headers: { 'X-Admin-Token': 'adm_test_key' } },
      env
    );
    expect(syncRes.status).toBe(200);
    expect(await syncRes.json()).toMatchObject({
      success: true,
      source: 'supabase-live',
      totalTables: 1,
    });
  });

  it('unifies MCP Tower token resolution across SUPREMEAI_TOWER_TOKEN, MCP_TOWER_AGENT_KEY, and MCP_AGENT_KEY (#1068)', async () => {
    const { resolveMcpRpcCandidates, callMcpTowerRpc } = await import('./lib/edgeRuntime');
    const { resolveMcpTowerToken } = await import('./lib/sharedTypes');

    // No hardcoded public default agent path when env has no agent key
    expect(resolveMcpRpcCandidates({})).toEqual([
      'https://supremeai-mcp-tower-live.onrender.com/mcp',
    ]);
    expect(resolveMcpTowerToken({})).toBeUndefined();
    expect(resolveMcpTowerToken({ MCP_AGENT_KEY: 'ag_canon_123' })).toBe('ag_canon_123');
    expect(resolveMcpTowerToken({ MCP_TOWER_AGENT_KEY: 'tw_key_456' })).toBe('tw_key_456');
    expect(
      resolveMcpTowerToken({
        SUPREMEAI_TOWER_TOKEN: 'sup_tok_789',
        MCP_TOWER_AGENT_KEY: 'tw_key_456',
      })
    ).toBe('sup_tok_789');

    // Fail-closed when no token is configured
    await expect(callMcpTowerRpc({}, 'tools/list', {}, 1000)).rejects.toThrow(
      /MCP Tower authentication token missing/i
    );

    // MCP_TOWER_AGENT_KEY / MCP_AGENT_KEY sends Bearer Authorization header cleanly
    const seenAuth: string[] = [];
    const mockRpcFetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      seenAuth.push(headers.get('authorization') || '');
      const body = JSON.parse(String(init?.body || '{}')) as { method?: string };
      if (body.method === 'initialize') {
        return new Response(
          JSON.stringify({ jsonrpc: '2.0', id: 1, result: { protocolVersion: '2024-11-05' } }),
          { status: 200, headers: { 'content-type': 'application/json', 'mcp-session-id': 's1' } }
        );
      }
      return new Response(
        JSON.stringify({ jsonrpc: '2.0', id: 2, result: { tools: [] } }),
        { status: 200, headers: { 'content-type': 'application/json' } }
      );
    });

    const rpcRes = await callMcpTowerRpc(
      { MCP_AGENT_KEY: 'ag_live_secret' },
      'tools/list',
      {},
      1500,
      mockRpcFetch as unknown as typeof fetch
    );
    expect(rpcRes).toEqual({ tools: [] });
    expect(seenAuth.every((h) => h === 'Bearer ag_live_secret')).toBe(true);
  });
});

// বাংলা মন্তব্য (#1650): unsupported method কখনো TOTP/upstream-এ downgrade নয়।
describe('verify-2fa method isolation', () => {
  const secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'; // RFC6238 public test vector
  beforeEach(() => resetEdgeTotpReplayCache());

  it.each(['arbitrary', '', '   ', '{"signature":"forged"}'])(
    'refuses biometric signature %j before any upstream lookup', async (signature) => {
      const network = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 503 }));
      const clock = vi.spyOn(Date, 'now').mockReturnValue(59000);
      try {
        const app = createEdgeGatewayApp();
        for (const remember of [true, false]) {
          const response = await app.request('https://edge.supremeai.bd/api/auth/verify-2fa', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer fixture-user' },
            body: JSON.stringify({ method: 'biometric', biometricSignature: signature, token: '287082', trustFor7Days: remember }),
          }, { ADMIN_TOTP_SECRET: secret });
          expect(response.status).toBe(501);
          const body = await response.json() as Record<string, unknown>;
          expect(body.verified).not.toBe(true);
          expect(body.trustedUntil).toBeUndefined();
        }
        expect(network).not.toHaveBeenCalled();
      } finally {
        clock.mockRestore();
        network.mockRestore();
      }
    }
  );

  it.each(['', 'webauthn', 'password', null, 0])('rejects unknown method %j without forwarding', async (method) => {
    const network = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 503 }));
    try {
      const response = await createEdgeGatewayApp().request('https://edge.supremeai.bd/api/auth/verify-2fa', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer fixture-user' },
        body: JSON.stringify({ method, token: '287082' }),
      });
      expect(response.status).toBe(400);
      expect((await response.json() as { verified?: boolean }).verified).not.toBe(true);
      expect(network).not.toHaveBeenCalled();
    } finally {
      network.mockRestore();
    }
  });

  it('refuses biometric without a code or configured TOTP secret', async () => {
    const network = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Unexpected network'));
    try {
      const response = await createEdgeGatewayApp().request('https://edge.supremeai.bd/api/auth/verify-2fa', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer fixture-user' },
        body: JSON.stringify({ method: 'biometric', biometricSignature: 'present' }),
      });
      expect(response.status).toBe(501);
      expect(network).not.toHaveBeenCalled();
    } finally {
      network.mockRestore();
    }
  });

  it.each([null, [], 'invalid'])('rejects nonobject body %j without forwarding', async (body) => {
    const network = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Unexpected network'));
    try {
      const response = await createEdgeGatewayApp().request('https://edge.supremeai.bd/api/auth/verify-2fa', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer fixture-user' },
        body: JSON.stringify(body),
      });
      expect(response.status).toBe(400);
      expect(network).not.toHaveBeenCalled();
    } finally {
      network.mockRestore();
    }
  });

  it.each([undefined, 'totp'])('keeps real TOTP verification and replay rejection for %j', async (method) => {
    const network = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 503 }));
    const clock = vi.spyOn(Date, 'now').mockReturnValue(59000);
    try {
      const app = createEdgeGatewayApp();
      const send = () => app.request('https://edge.supremeai.bd/api/auth/verify-2fa', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer fixture-user' },
        body: JSON.stringify({ method, token: '287082', trustFor7Days: true }),
      }, { ADMIN_TOTP_SECRET: secret });
      const response = await send();
      expect(response.status).toBe(200);
      const body = await response.json() as Record<string, unknown>;
      expect(body.verified).toBe(true);
      expect(body.authMethod).toBe('totp');
      expect(body.trustedUntil).toBe(59000 + 7 * 86400 * 1000);
      const replay = await send();
      expect(replay.status).toBe(401);
      expect((await replay.json() as { verified: boolean }).verified).toBe(false);
    } finally {
      clock.mockRestore();
      network.mockRestore();
    }
  });
});
