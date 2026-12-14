/**
 * বাংলা মন্তব্য (#2230 A1/A5): MCP model registry-র URL যাচাই (একক `isRestrictedEdgeHost` —
 * bare `metadata` ও ট্রেইলিং-ডট host এখন ব্লক) এবং Supabase কলে হেডার চুক্তি (opaque কী-তে
 * `Authorization` নেই)।
 */
import { describe, expect, it, vi } from 'vitest';
import { createEdgeGatewayApp } from '../app';

const ADMIN_KEY = 'unit-test-admin-passkey-32-chars!!';

function setup(serviceKey: string) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.includes('/rest/v1/audit_logs')) return new Response(null, { status: 201 });
    if (url.includes('/rest/v1/mcp_model_registry')) {
      return new Response(
        JSON.stringify([
          {
            id: '11111111-1111-4111-8111-111111111111',
            model_key: 'probe-model',
            display_name: 'Probe Model',
            provider: 'openai',
            auth_url: 'https://api.example.com/oauth',
            role: 'coder',
            auth_method: 'oauth_session',
          },
        ]),
        { status: 201, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify([]), { status: 200 });
  });
  const app = createEdgeGatewayApp({ fetch: mockFetch as unknown as typeof fetch });
  const env = {
    ADMIN_KEY,
    SUPABASE_URL: 'https://mock-proj.supabase.co',
    SUPABASE_SERVICE_ROLE_KEY: serviceKey,
  };
  const register = (authUrl: string, endpointUrl?: string) =>
    app.request(
      'https://edge.supremeai.bd/api/admin/mcp-models',
      {
        method: 'POST',
        headers: { 'X-Admin-Token': ADMIN_KEY, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          modelKey: 'probe-model',
          displayName: 'Probe Model',
          provider: 'openai',
          authUrl,
          ...(endpointUrl ? { endpointUrl } : {}),
          role: 'coder',
          authMethod: 'oauth_session',
        }),
      },
      env
    );
  return { calls, register };
}

describe('mcp-model registry URL validation (#2230 A1)', () => {
  it.each([
    'https://metadata/oauth',
    'https://metadata./oauth',
    'https://localhost./oauth',
    'https://metadata.google.internal/oauth',
    'https://127.0.0.1/oauth',
    'https://[::1]/oauth',
    'https://10.1.2.3/oauth',
    'https://foo.internal/oauth',
    'https://foo.localhost/oauth',
  ])('%s প্রত্যাখ্যাত — private/loopback host', async (authUrl) => {
    const { register, calls } = setup('sb_secret_unit-test');
    const res = await register(authUrl);
    expect(res.status).toBe(400);
    expect(String((await res.json()).error)).toContain('private or loopback host');
    expect(calls.some((c) => c.url.includes('/rest/v1/mcp_model_registry'))).toBe(false);
  });

  it('endpointUrl-ও একইভাবে যাচাই হয়', async () => {
    const { register } = setup('sb_secret_unit-test');
    const res = await register('https://api.example.com/oauth', 'https://metadata/mcp');
    expect(res.status).toBe(400);
    expect(String((await res.json()).error)).toContain('private or loopback host');
  });

  it('non-https URL প্রত্যাখ্যাত', async () => {
    const { register } = setup('sb_secret_unit-test');
    const res = await register('http://api.example.com/oauth');
    expect(res.status).toBe(400);
    expect(String((await res.json()).error)).toContain('must use https://');
  });

  it('বৈধ public https URL গৃহীত (201)', async () => {
    const { register } = setup('sb_secret_unit-test');
    const res = await register('https://api.example.com/oauth');
    expect(res.status).toBe(201);
    expect((await res.json()).success).toBe(true);
  });
});

describe('mcp-model registry Supabase headers (#2230 A5)', () => {
  it('opaque service key-তে apikey যায়, Authorization যায় না', async () => {
    const { register, calls } = setup('sb_secret_unit-test');
    const res = await register('https://api.example.com/oauth');
    expect(res.status).toBe(201);
    const registryCall = calls.find((c) => c.url.includes('/rest/v1/mcp_model_registry'));
    const headers = new Headers(registryCall?.init?.headers);
    expect(headers.get('apikey')).toBe('sb_secret_unit-test');
    expect(headers.get('authorization')).toBeNull();
    expect(headers.get('prefer')).toBe('return=representation');
  });

  it('লিগ্যাসি JWT service key-তে Authorization: Bearer থাকে', async () => {
    const { register, calls } = setup('legacy-jwt-token');
    const res = await register('https://api.example.com/oauth');
    expect(res.status).toBe(201);
    const registryCall = calls.find((c) => c.url.includes('/rest/v1/mcp_model_registry'));
    const headers = new Headers(registryCall?.init?.headers);
    expect(headers.get('apikey')).toBe('legacy-jwt-token');
    expect(headers.get('authorization')).toBe('Bearer legacy-jwt-token');
  });
});
