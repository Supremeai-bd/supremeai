/**
 * বাংলা মন্তব্য: Universal Account Registry-র হার্মেটিক টেস্ট — mocked fetch দিয়ে GitHub/Render/
 * Cloudflare ও Supabase; কোনো আসল টোকেন বা নেটওয়ার্ক লাগে না।
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  INTEGRATION_ADAPTERS,
  findAdapter,
  parseGitHubExpiry,
  statusFromExpiry,
  type IntegrationCapability,
} from './integrationAdapters';
import {
  envTier,
  evaluateCapability,
  handleAdminIntegrationsRoute,
  resetIntegrationCache,
} from './integrationRegistry';

const SUPA = { SUPABASE_URL: 'https://db.test', SUPABASE_SERVICE_ROLE_KEY: 'svc-role' };
const DAY = 86_400_000;
const merge: IntegrationCapability = { id: 'pr.merge', label: 'Merge', tier: 'destructive', anyOfScopes: ['repo'] };

type Handler = (url: string, init: RequestInit) => Response | undefined;

function mockFetch(...handlers: Handler[]) {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  const impl = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ url, init });
    for (const handler of handlers) {
      const res = handler(url, init);
      if (res) return res;
    }
    return new Response('not mocked', { status: 599 });
  }) as unknown as typeof fetch;
  return { impl, calls };
}

const githubUser: Handler = (url) =>
  url === 'https://api.github.com/user'
    ? Response.json(
        { login: 'octo-admin' },
        {
          headers: {
            'x-oauth-scopes': 'repo, workflow',
            'github-authentication-token-expiration': '2099-01-01 00:00:00 UTC',
          },
        }
      )
    : undefined;

const emptyRegistry: Handler = (url) =>
  url.startsWith('https://db.test/rest/v1/integration_accounts?select=') ? Response.json([]) : undefined;

async function call(path: string, init: RequestInit & { env?: Record<string, string> } = {}, fetchImpl?: typeof fetch) {
  const audit: { actor: string; details?: string } = { actor: 'admin@supremeai.test' };
  const res = await handleAdminIntegrationsRoute(
    new URL(path, 'https://edge.test').pathname,
    new Request(`https://edge.test${path}`, init),
    init.env,
    audit,
    fetchImpl
  );
  return { res, audit, body: res ? await res.json() : null };
}

afterEach(() => resetIntegrationCache());

describe('integration adapter contract', () => {
  it('every adapter declares unique capabilities, a search capability and at least one read tier', () => {
    for (const adapter of INTEGRATION_ADAPTERS) {
      const ids = adapter.capabilities.map((c) => c.id);
      expect(new Set(ids).size).toBe(ids.length);
      expect(ids).toContain('search');
      expect(adapter.capabilities.some((c) => c.tier === 'read')).toBe(true);
      expect(adapter.envTokenKeys.length).toBeGreaterThan(0);
    }
    expect(INTEGRATION_ADAPTERS.map((a) => a.platform)).toEqual(['github', 'render', 'cloudflare']);
  });

  it('derives expiry status and parses GitHub expiration headers', () => {
    const now = Date.parse('2026-12-04T00:00:00Z');
    expect(statusFromExpiry(null, now)).toBe('active');
    expect(statusFromExpiry(new Date(now - 1).toISOString(), now)).toBe('expired');
    expect(statusFromExpiry(new Date(now + 3 * DAY).toISOString(), now)).toBe('expiring');
    expect(statusFromExpiry(new Date(now + 30 * DAY).toISOString(), now)).toBe('active');
    expect(parseGitHubExpiry('2026-12-31 00:00:00 UTC')).toBe('2026-12-31T00:00:00.000Z');
    expect(parseGitHubExpiry(null)).toBeNull();
  });

  it('maps a 401 to revoked and reads Cloudflare token status', async () => {
    const { impl } = mockFetch((url) =>
      url.includes('tokens/verify')
        ? Response.json({ result: { status: 'disabled' } })
        : url.includes('/accounts')
          ? Response.json({ result: [{ name: 'Supreme CF' }] })
          : undefined
    );
    expect((await findAdapter('cloudflare')!.verify('cf-token-123', impl)).status).toBe('revoked');
    const { impl: denied } = mockFetch(() => new Response('{}', { status: 401 }));
    expect((await findAdapter('github')!.verify('bad-token-1', denied)).status).toBe('revoked');
  });
});

describe('permission matrix', () => {
  const account = { enabled: true, status: 'active' as const, permissionTier: 'destructive' as const, scopes: ['repo'] };

  it('allows within tier and flags destructive actions for step-up', () => {
    expect(evaluateCapability(account, merge)).toMatchObject({ allowed: true, requiresStepUp: true });
  });

  it('blocks above tier, missing scope, disabled and unusable credentials', () => {
    expect(evaluateCapability({ ...account, permissionTier: 'write' }, merge).reason).toMatch(/limited to write/);
    expect(evaluateCapability({ ...account, scopes: ['read:org'] }, merge).reason).toMatch(/lacks scope/);
    expect(evaluateCapability({ ...account, enabled: false }, merge).allowed).toBe(false);
    expect(evaluateCapability({ ...account, status: 'expired' }, merge).reason).toBe('Credential is expired');
  });

  it('treats unknown (fine-grained) scopes as tier-only', () => {
    expect(evaluateCapability({ ...account, scopes: [] }, merge).allowed).toBe(true);
  });

  it('reads the env account tier override and defaults to destructive', () => {
    expect(envTier({ INTEGRATION_ENV_TIER_GITHUB: 'read' }, 'github')).toBe('read');
    expect(envTier({ INTEGRATION_ENV_TIER_GITHUB: 'root' }, 'github')).toBe('destructive');
    expect(envTier(undefined, 'render')).toBe('destructive');
  });
});

describe('GET /api/admin/integrations', () => {
  it('lists adapters, verifies env accounts and never returns token values', async () => {
    const { impl } = mockFetch(githubUser, emptyRegistry);
    const { res, body } = await call(
      '/api/admin/integrations',
      { env: { ...SUPA, GITHUB_TOKEN: 'ghp_secretvalue1234', INTEGRATION_ENV_TIER_GITHUB: 'write' } },
      impl
    );
    expect(res?.status).toBe(200);
    expect(body.storage).toBe('supabase-vault');
    expect(body.adapters.map((a: { platform: string }) => a.platform)).toEqual(['github', 'render', 'cloudflare']);
    const account = body.accounts[0];
    expect(account).toMatchObject({
      id: 'env:github',
      source: 'env',
      status: 'active',
      identity: 'octo-admin',
      permissionTier: 'write',
      secretHint: '…1234',
    });
    const mergeDecision = account.capabilities.find((c: { id: string }) => c.id === 'pr.merge');
    expect(mergeDecision.allowed).toBe(false);
    expect(JSON.stringify(body)).not.toContain('ghp_secretvalue1234');
  });

  it('reports unavailable storage without Supabase and ignores unrelated paths', async () => {
    const { body } = await call('/api/admin/integrations', { env: {} }, mockFetch().impl);
    expect(body).toMatchObject({ storage: 'unavailable', accounts: [] });
    expect((await call('/api/admin/connections', { env: {} })).res).toBeNull();
  });

  it('recomputes expiry for stored accounts at read time', async () => {
    const { impl } = mockFetch((url) =>
      url.startsWith('https://db.test/rest/v1/integration_accounts?select=')
        ? Response.json([
            {
              id: '11111111-1111-4111-8111-111111111111',
              platform: 'render',
              label: 'Staging',
              permission_tier: 'write',
              enabled: true,
              secret_hint: '…abcd',
              identity: 'team',
              scopes: [],
              expires_at: new Date(Date.now() - DAY).toISOString(),
              last_status: 'active',
              last_verified_at: new Date().toISOString(),
            },
          ])
        : undefined
    );
    const { body } = await call('/api/admin/integrations', { env: SUPA }, impl);
    expect(body.accounts[0]).toMatchObject({ source: 'vault', status: 'expired' });
    expect(body.accounts[0].capabilities.every((c: { allowed: boolean }) => !c.allowed)).toBe(true);
  });
});

describe('account mutations', () => {
  const post = (body: unknown) => ({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    env: SUPA,
  });

  it('verifies, stores via the vault RPC and audits without the token', async () => {
    const { impl, calls } = mockFetch(githubUser, (url) =>
      url.endsWith('/rpc/integration_account_save')
        ? Response.json('22222222-2222-4222-8222-222222222222')
        : url.includes('integration_accounts?id=eq.')
          ? new Response(null, { status: 204 })
          : undefined
    );
    const { res, body, audit } = await call(
      '/api/admin/integrations/accounts',
      post({ platform: 'github', label: 'Org bot', token: 'ghp_newtoken5678', permissionTier: 'write' }),
      impl
    );
    expect(res?.status).toBe(201);
    expect(body.id).toBe('22222222-2222-4222-8222-222222222222');
    const save = calls.find((c) => c.url.endsWith('/rpc/integration_account_save'))!;
    expect(JSON.parse(String(save.init.body))).toMatchObject({ p_platform: 'github', p_tier: 'write', p_secret_hint: '…5678' });
    expect(audit.details).toContain('octo-admin');
    expect(audit.details).not.toContain('ghp_newtoken5678');
  });

  it('refuses to store a revoked token and validates input', async () => {
    const { impl, calls } = mockFetch(() => new Response('{}', { status: 401 }));
    const { res } = await call(
      '/api/admin/integrations/accounts',
      post({ platform: 'github', label: 'Old', token: 'ghp_revoked000', permissionTier: 'read' }),
      impl
    );
    expect(res?.status).toBe(422);
    expect(calls.some((c) => c.url.includes('/rpc/'))).toBe(false);
    for (const bad of [
      { platform: 'myspace', label: 'x', token: 'tok-12345678', permissionTier: 'read' },
      { platform: 'github', label: '<script>', token: 'tok-12345678', permissionTier: 'read' },
      { platform: 'github', label: 'ok', token: 'tok-12345678', permissionTier: 'root' },
      { platform: 'github', label: 'ok', token: 'short', permissionTier: 'read' },
    ]) {
      expect((await call('/api/admin/integrations/accounts', post(bad), impl)).res?.status).toBe(400);
    }
  });

  it('protects env accounts and validates ids on PATCH/DELETE', async () => {
    const impl = mockFetch().impl;
    expect((await call('/api/admin/integrations/accounts/env:github', { method: 'DELETE', env: SUPA }, impl)).res?.status).toBe(400);
    expect((await call('/api/admin/integrations/accounts/not-a-uuid', { method: 'DELETE', env: SUPA }, impl)).res?.status).toBe(400);
  });
});

describe('unified search & authorize', () => {
  it('fans out across allowed accounts and isolates per-account failures', async () => {
    const { impl } = mockFetch(
      githubUser,
      emptyRegistry,
      (url) =>
        url.startsWith('https://api.github.com/user/repos')
          ? Response.json([{ full_name: 'Supremeai-bd/supremeai-public', html_url: 'https://github.com/x', private: false }])
          : undefined,
      (url) =>
        url.startsWith('https://api.github.com/search/issues')
          ? Response.json({ items: [{ number: 7, title: 'public fix', state: 'open', html_url: 'https://github.com/pr/7', pull_request: {} }] })
          : undefined,
      (url) => (url.startsWith('https://api.render.com/v1/owners') ? Response.json([{ owner: { name: 'Team' } }]) : undefined),
      (url) => (url.startsWith('https://api.render.com/v1/services') ? new Response('boom', { status: 500 }) : undefined)
    );
    const { body } = await call(
      '/api/admin/integrations/search?q=public',
      { env: { ...SUPA, GITHUB_TOKEN: 'ghp_tok_aaaa1111', RENDER_API_KEY: 'rnd_key_bbbb2222' } },
      impl
    );
    expect(body.searchedAccounts).toEqual(['env:github', 'env:render']);
    expect(body.results.map((r: { kind: string }) => r.kind)).toEqual(['repository', 'pull-request']);
    expect(body.results[0]).toMatchObject({ platform: 'github', accountId: 'env:github' });
    expect(body.errors).toEqual([{ accountId: 'env:render', error: 'Render search HTTP 500' }]);
  });

  it('rejects too-short queries and answers capability checks', async () => {
    const { impl } = mockFetch(githubUser, emptyRegistry);
    const env = { ...SUPA, GITHUB_TOKEN: 'ghp_tok_aaaa1111', INTEGRATION_ENV_TIER_GITHUB: 'read' };
    expect((await call('/api/admin/integrations/search?q=a', { env }, impl)).res?.status).toBe(400);
    const { body } = await call('/api/admin/integrations/authorize?account=env:github&capability=pr.merge', { env }, impl);
    expect(body).toMatchObject({ allowed: false, requiresStepUp: true, platform: 'github' });
    expect((await call('/api/admin/integrations/authorize?account=env:nope&capability=x', { env }, impl)).res?.status).toBe(404);
  });
});
