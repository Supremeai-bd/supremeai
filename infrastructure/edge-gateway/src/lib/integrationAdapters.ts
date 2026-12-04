/**
 * বাংলা মন্তব্য: Universal Integration Adapter Contract (Account Registry Phase 1)।
 *
 * প্রতিটি প্ল্যাটফর্ম একটি adapter — নিজেই ঘোষণা করে কোন capability (read / write / destructive)
 * সে দিতে পারে, টোকেন কীভাবে যাচাই হয় (identity, scope, expiry, revoke) এবং কীভাবে খোঁজা হয়।
 * নতুন প্ল্যাটফর্ম যোগ = এই ফাইলে একটি adapter অবজেক্ট; ফ্রন্টএন্ড manifest দেখে নিজে রেন্ডার করে,
 * আলাদা হার্ডকোডিং লাগে না। কোনো সিক্রেটের মান কখনো রেসপন্সে যায় না।
 */

import { fetchWithTimeout } from './edgeRuntime';

export type PermissionTier = 'read' | 'write' | 'destructive';
export type AccountStatus = 'active' | 'expiring' | 'expired' | 'revoked' | 'error' | 'untested';

export const PERMISSION_RANK: Record<PermissionTier, number> = { read: 0, write: 1, destructive: 2 };
export const PERMISSION_TIERS = Object.keys(PERMISSION_RANK) as PermissionTier[];

/** মেয়াদ শেষ হওয়ার এত দিন আগে থেকে 'expiring' দেখানো হয়। */
export const EXPIRY_WARNING_DAYS = 7;

export interface IntegrationCapability {
  id: string;
  label: string;
  tier: PermissionTier;
  /** ক্লাসিক টোকেনে এর যেকোনো একটা scope থাকলেই চলবে; scope অজানা হলে শুধু tier দেখা হয়। */
  anyOfScopes?: string[];
}

export interface VerifyResult {
  status: AccountStatus;
  identity: string | null;
  scopes: string[];
  expiresAt: string | null;
  detail: string;
}

export interface SearchHit {
  kind: string;
  title: string;
  url: string | null;
  detail: string;
}

export interface IntegrationAdapter {
  platform: string;
  name: string;
  description: string;
  tokenHint: string;
  /** পুরোনো single-account env কী — থাকলে 'env:<platform>' ডিফল্ট অ্যাকাউন্ট হিসেবে দেখায়। */
  envTokenKeys: string[];
  capabilities: IntegrationCapability[];
  verify(token: string, fetchImpl: typeof fetch): Promise<VerifyResult>;
  search(token: string, query: string, fetchImpl: typeof fetch): Promise<SearchHit[]>;
}

const TIMEOUT_MS = 6000;
const MAX_HITS_PER_ACCOUNT = 8;

/** বাংলা মন্তব্য: edgeRuntime-এর fetchWithTimeout-এর উপর adapter-বান্ধব আর্গুমেন্ট ক্রম। */
export function timedFetch(
  fetchImpl: typeof fetch,
  url: string,
  init: RequestInit = {},
  timeoutMs = TIMEOUT_MS
): Promise<Response> {
  return fetchWithTimeout(url, init, timeoutMs, fetchImpl);
}

const asRecord = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
const asArray = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown): string => (typeof v === 'string' ? v : '');

/** মেয়াদের তারিখ থেকে active / expiring / expired ঠিক করে (তারিখ না থাকলে active)। */
export function statusFromExpiry(expiresAt: string | null, now = Date.now()): AccountStatus {
  if (!expiresAt) return 'active';
  const at = Date.parse(expiresAt);
  if (!Number.isFinite(at)) return 'active';
  if (at <= now) return 'expired';
  return at - now <= EXPIRY_WARNING_DAYS * 86_400_000 ? 'expiring' : 'active';
}

function rejected(httpStatus: number, platform: string): VerifyResult {
  const revoked = httpStatus === 401 || httpStatus === 403;
  return {
    status: revoked ? 'revoked' : 'error',
    identity: null,
    scopes: [],
    expiresAt: null,
    detail: revoked
      ? `${platform} rejected the token (HTTP ${httpStatus}) — revoked, expired or wrong.`
      : `${platform} answered HTTP ${httpStatus}.`,
  };
}

function unreachable(platform: string): VerifyResult {
  return {
    status: 'error',
    identity: null,
    scopes: [],
    expiresAt: null,
    detail: `${platform} API unreachable.`,
  };
}

const matches = (query: string, ...fields: unknown[]) => {
  const q = query.toLowerCase();
  return fields.some((f) => str(f).toLowerCase().includes(q));
};

// ── GitHub ──────────────────────────────────────────────────────────────────

const githubHeaders = (token: string) => ({
  Authorization: `Bearer ${token}`,
  Accept: 'application/vnd.github+json',
  'User-Agent': 'supremeai-admin-integrations',
});

/** GitHub-এর "2026-12-31 00:00:00 UTC" ফরম্যাটকে ISO-তে রূপান্তর। */
export function parseGitHubExpiry(raw: string | null): string | null {
  if (!raw) return null;
  const iso = raw.trim().replace(' UTC', 'Z').replace(' ', 'T');
  const at = Date.parse(iso);
  return Number.isFinite(at) ? new Date(at).toISOString() : null;
}

const githubAdapter: IntegrationAdapter = {
  platform: 'github',
  name: 'GitHub',
  description: 'Repositories, CI workflow runs and pull requests.',
  tokenHint: 'Personal access token (classic or fine-grained)',
  envTokenKeys: ['GITHUB_TOKEN', 'GITHUB_READONLY_TOKEN', 'GITHUB_PUBLIC_TOKEN'],
  capabilities: [
    { id: 'repo.read', label: 'Read repos, runs & PRs', tier: 'read' },
    { id: 'search', label: 'Search repos, issues & PRs', tier: 'read' },
    { id: 'workflow.rerun', label: 'Re-run / cancel workflow runs', tier: 'write', anyOfScopes: ['repo', 'workflow'] },
    { id: 'pr.approve', label: 'Approve pull requests', tier: 'write', anyOfScopes: ['repo', 'public_repo'] },
    { id: 'pr.merge', label: 'Merge pull requests', tier: 'destructive', anyOfScopes: ['repo', 'public_repo'] },
  ],
  async verify(token, fetchImpl) {
    try {
      const res = await timedFetch(fetchImpl, 'https://api.github.com/user', {
        headers: githubHeaders(token),
      });
      if (!res.ok) return rejected(res.status, 'GitHub');
      const user = asRecord(await res.json().catch(() => null));
      const scopes = (res.headers.get('x-oauth-scopes') || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const expiresAt = parseGitHubExpiry(res.headers.get('github-authentication-token-expiration'));
      const login = str(user.login) || null;
      return {
        status: statusFromExpiry(expiresAt),
        identity: login,
        scopes,
        expiresAt,
        detail: scopes.length
          ? `Signed in as ${login ?? 'unknown'} · scopes: ${scopes.join(', ')}`
          : `Signed in as ${login ?? 'unknown'} · fine-grained token (scopes not listed)`,
      };
    } catch {
      return unreachable('GitHub');
    }
  },
  async search(token, query, fetchImpl) {
    const headers = githubHeaders(token);
    const [reposRes, issuesRes] = await Promise.all([
      timedFetch(fetchImpl, 'https://api.github.com/user/repos?per_page=100&sort=updated', { headers }),
      timedFetch(
        fetchImpl,
        `https://api.github.com/search/issues?per_page=${MAX_HITS_PER_ACCOUNT}&q=${encodeURIComponent(`${query} involves:@me`)}`,
        { headers }
      ),
    ]);
    if (!reposRes.ok && !issuesRes.ok) throw new Error(`GitHub search HTTP ${reposRes.status}`);
    const repos = reposRes.ok ? asArray(await reposRes.json().catch(() => [])) : [];
    const issues = issuesRes.ok ? asArray(asRecord(await issuesRes.json().catch(() => null)).items) : [];
    const repoHits: SearchHit[] = repos
      .map(asRecord)
      .filter((r) => matches(query, r.full_name, r.description))
      .slice(0, MAX_HITS_PER_ACCOUNT)
      .map((r) => ({
        kind: 'repository',
        title: str(r.full_name),
        url: str(r.html_url) || null,
        detail: `${r.private ? 'private' : 'public'} · ${str(r.description) || 'no description'}`,
      }));
    const issueHits: SearchHit[] = issues.map(asRecord).map((i) => ({
      kind: i.pull_request ? 'pull-request' : 'issue',
      title: `#${String(i.number ?? '')} ${str(i.title)}`,
      url: str(i.html_url) || null,
      detail: `${str(i.state)} · ${str(i.repository_url).split('/repos/')[1] ?? ''}`,
    }));
    return [...repoHits, ...issueHits];
  },
};

// ── Render ──────────────────────────────────────────────────────────────────

const renderHeaders = (token: string) => ({
  Authorization: `Bearer ${token}`,
  Accept: 'application/json',
});

const renderAdapter: IntegrationAdapter = {
  platform: 'render',
  name: 'Render',
  description: 'Backend services, deploys and restarts.',
  tokenHint: 'Render API key (Account settings → API keys)',
  envTokenKeys: ['RENDER_API_KEY'],
  capabilities: [
    { id: 'services.read', label: 'Read services & deploys', tier: 'read' },
    { id: 'search', label: 'Search services', tier: 'read' },
    { id: 'service.restart', label: 'Restart a service', tier: 'write' },
    { id: 'service.deploy', label: 'Trigger a deploy', tier: 'write' },
    { id: 'service.suspend', label: 'Suspend a service', tier: 'destructive' },
  ],
  async verify(token, fetchImpl) {
    try {
      const res = await timedFetch(fetchImpl, 'https://api.render.com/v1/owners?limit=20', {
        headers: renderHeaders(token),
      });
      if (!res.ok) return rejected(res.status, 'Render');
      const owners = asArray(await res.json().catch(() => [])).map((o) => asRecord(asRecord(o).owner));
      const names = owners.map((o) => str(o.name) || str(o.email)).filter(Boolean);
      return {
        status: 'active',
        identity: names[0] ?? null,
        scopes: [],
        expiresAt: null,
        detail: names.length ? `Workspaces: ${names.join(', ')}` : 'Key valid',
      };
    } catch {
      return unreachable('Render');
    }
  },
  async search(token, query, fetchImpl) {
    const res = await timedFetch(
      fetchImpl,
      `https://api.render.com/v1/services?limit=50&name=${encodeURIComponent(query)}`,
      { headers: renderHeaders(token) }
    );
    if (!res.ok) throw new Error(`Render search HTTP ${res.status}`);
    return asArray(await res.json().catch(() => []))
      .map((row) => asRecord(asRecord(row).service))
      .filter((s) => matches(query, s.name, s.slug))
      .slice(0, MAX_HITS_PER_ACCOUNT)
      .map((s) => ({
        kind: 'service',
        title: str(s.name),
        url: str(s.dashboardUrl) || null,
        detail: `${str(s.type) || 'service'} · ${s.suspended === 'suspended' ? 'suspended' : 'running'}`,
      }));
  },
};

// ── Cloudflare ──────────────────────────────────────────────────────────────

const cloudflareHeaders = (token: string) => ({ Authorization: `Bearer ${token}` });

const cloudflareAdapter: IntegrationAdapter = {
  platform: 'cloudflare',
  name: 'Cloudflare',
  description: 'Pages projects, zones and edge deploys.',
  tokenHint: 'Cloudflare API token (My Profile → API Tokens)',
  envTokenKeys: ['CLOUDFLARE_API_TOKEN'],
  capabilities: [
    { id: 'pages.read', label: 'Read Pages projects & deploys', tier: 'read' },
    { id: 'search', label: 'Search zones & Pages projects', tier: 'read' },
    { id: 'pages.retry', label: 'Retry a Pages deploy', tier: 'write' },
    { id: 'cache.purge', label: 'Purge zone cache', tier: 'write' },
    { id: 'dns.edit', label: 'Edit DNS records', tier: 'destructive' },
  ],
  async verify(token, fetchImpl) {
    try {
      const res = await timedFetch(fetchImpl, 'https://api.cloudflare.com/client/v4/user/tokens/verify', {
        headers: cloudflareHeaders(token),
      });
      if (!res.ok) return rejected(res.status, 'Cloudflare');
      const result = asRecord(asRecord(await res.json().catch(() => null)).result);
      const expiresAt = str(result.expires_on) || null;
      const tokenStatus = str(result.status);
      const status: AccountStatus =
        tokenStatus === 'expired' ? 'expired' : tokenStatus === 'disabled' ? 'revoked' : statusFromExpiry(expiresAt);
      const accountsRes = await timedFetch(
        fetchImpl,
        'https://api.cloudflare.com/client/v4/accounts?per_page=5',
        { headers: cloudflareHeaders(token) }
      ).catch(() => null);
      const accounts = accountsRes?.ok
        ? asArray(asRecord(await accountsRes.json().catch(() => null)).result).map((a) => str(asRecord(a).name))
        : [];
      return {
        status,
        identity: accounts.filter(Boolean)[0] ?? null,
        scopes: [],
        expiresAt,
        detail: `Token ${tokenStatus || 'valid'}${accounts.length ? ` · accounts: ${accounts.join(', ')}` : ''}`,
      };
    } catch {
      return unreachable('Cloudflare');
    }
  },
  async search(token, query, fetchImpl) {
    const headers = cloudflareHeaders(token);
    const zonesRes = await timedFetch(fetchImpl, 'https://api.cloudflare.com/client/v4/zones?per_page=50', {
      headers,
    });
    const accountsRes = await timedFetch(
      fetchImpl,
      'https://api.cloudflare.com/client/v4/accounts?per_page=3',
      { headers }
    );
    if (!zonesRes.ok && !accountsRes.ok) throw new Error(`Cloudflare search HTTP ${zonesRes.status}`);
    const zones = zonesRes.ok ? asArray(asRecord(await zonesRes.json().catch(() => null)).result) : [];
    const accountIds = accountsRes.ok
      ? asArray(asRecord(await accountsRes.json().catch(() => null)).result).map((a) => str(asRecord(a).id))
      : [];
    const projectLists = await Promise.all(
      accountIds.filter(Boolean).map(async (id) => {
        const res = await timedFetch(
          fetchImpl,
          `https://api.cloudflare.com/client/v4/accounts/${encodeURIComponent(id)}/pages/projects`,
          { headers }
        ).catch(() => null);
        return res?.ok ? asArray(asRecord(await res.json().catch(() => null)).result) : [];
      })
    );
    const zoneHits: SearchHit[] = zones
      .map(asRecord)
      .filter((z) => matches(query, z.name))
      .map((z) => ({ kind: 'zone', title: str(z.name), url: null, detail: `zone · ${str(z.status)}` }));
    const projectHits: SearchHit[] = projectLists
      .flat()
      .map(asRecord)
      .filter((p) => matches(query, p.name, p.subdomain))
      .map((p) => ({
        kind: 'pages-project',
        title: str(p.name),
        url: p.subdomain ? `https://${str(p.subdomain)}` : null,
        detail: `Pages · branch ${str(p.production_branch) || 'main'}`,
      }));
    return [...zoneHits, ...projectHits].slice(0, MAX_HITS_PER_ACCOUNT);
  },
};

/** রেজিস্ট্রি — নতুন প্ল্যাটফর্ম এখানে যোগ করলেই API ও UI দুই জায়গায় দেখা যাবে। */
export const INTEGRATION_ADAPTERS: readonly IntegrationAdapter[] = [
  githubAdapter,
  renderAdapter,
  cloudflareAdapter,
];

export function findAdapter(platform: string): IntegrationAdapter | null {
  return INTEGRATION_ADAPTERS.find((a) => a.platform === platform) ?? null;
}

/** ব্রাউজারে পাঠানোর মতো manifest (ফাংশন বাদ)। */
export function adapterManifest(adapter: IntegrationAdapter) {
  return {
    platform: adapter.platform,
    name: adapter.name,
    description: adapter.description,
    tokenHint: adapter.tokenHint,
    capabilities: adapter.capabilities,
  };
}
