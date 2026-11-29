/**
 * বাংলা মন্তব্য: SupremeAI প্রাইভেট এজ গেটওয়ে (Batch 1) হার্মেটিক ইউনিট টেস্ট স্যুট।
 * কোনো লাইভ নেটওয়ার্ক ছাড়া Health, Security Headers, CORS, Turnstile, Passkey WebAuthn ও SSE প্রক্সি যাচাই করে।
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createEdgeGatewayApp } from './app';
import { resetSessionVerifyCache } from './lib/edgeRuntime';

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
});
