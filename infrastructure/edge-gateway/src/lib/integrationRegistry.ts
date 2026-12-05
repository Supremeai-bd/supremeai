/**
 * বাংলা মন্তব্য: Universal Account Registry (Phase 1) — একই প্ল্যাটফর্মের একাধিক অ্যাকাউন্ট,
 * অ্যাকাউন্ট-ভিত্তিক permission tier (read / write / destructive), টোকেন expire/revoke শনাক্তকরণ,
 * permission matrix এবং সব অ্যাকাউন্টে একসাথে খোঁজা (Unified Search)।
 *
 * - টোকেন Supabase Vault-এ এনক্রিপ্টেড (migration 20261204180000_integration_accounts); ব্রাউজারে
 *   কখনো ফেরত যায় না — শুধু শেষ ৪ অক্ষরের hint।
 * - পুরোনো env টোকেন (GITHUB_TOKEN ইত্যাদি) 'env:<platform>' ডিফল্ট অ্যাকাউন্ট হিসেবে দেখায়।
 * - সেভ করার আগে টোকেন লাইভ যাচাই হয়; revoked/expired টোকেন সেভ হয় না।
 * - সব write (POST/PATCH/DELETE) withAdminAudit-এর মাধ্যমে audit_logs-এ যায়।
 *
 * Admin routes (behind admin auth):
 *   GET    /api/admin/integrations[?refresh=1]
 *   POST   /api/admin/integrations/accounts              { platform, label, token, permissionTier }
 *   PATCH  /api/admin/integrations/accounts/:id          { label?, permissionTier?, enabled?, token? }
 *   DELETE /api/admin/integrations/accounts/:id
 *   POST   /api/admin/integrations/accounts/:id/verify
 *   GET    /api/admin/integrations/search?q=&platform=&account=
 *   GET    /api/admin/integrations/authorize?account=&capability=
 */

import { jsonEdgeResponse } from './edgeRuntime';
import { resolveSupabaseAdmin } from './adminRealData';
import type { AdminAuditContext } from './adminAudit';
import {
  INTEGRATION_ADAPTERS,
  PERMISSION_RANK,
  PERMISSION_TIERS,
  adapterManifest,
  findAdapter,
  statusFromExpiry,
  timedFetch,
  type AccountStatus,
  type IntegrationAdapter,
  type IntegrationCapability,
  type PermissionTier,
  type SearchHit,
  type VerifyResult,
} from './integrationAdapters';

type Env = Record<string, string | undefined> | undefined;

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const LABEL_RE = /^[\w .@-]{1,60}$/;
const ENV_ID_PREFIX = 'env:';
const VERIFY_TTL_MS = 60_000;
const STORED_REVERIFY_MS = 15 * 60_000;
const SEARCH_TIMEOUT_MS = 9000;
const USABLE: ReadonlySet<AccountStatus> = new Set(['active', 'expiring']);

export interface RegistryAccount {
  id: string;
  platform: string;
  label: string;
  source: 'env' | 'vault';
  permissionTier: PermissionTier;
  enabled: boolean;
  status: AccountStatus;
  identity: string | null;
  scopes: string[];
  expiresAt: string | null;
  lastVerifiedAt: string | null;
  detail: string;
  secretHint: string | null;
}

export interface CapabilityDecision {
  id: string;
  label: string;
  tier: PermissionTier;
  allowed: boolean;
  requiresStepUp: boolean;
  reason: string;
}

// ── Permission matrix ───────────────────────────────────────────────────────

/** বাংলা মন্তব্য: একটি অ্যাকাউন্ট দিয়ে একটি capability চালানো যাবে কি না — নির্ধারক (deterministic) নিয়ম। */
export function evaluateCapability(
  account: Pick<RegistryAccount, 'enabled' | 'status' | 'permissionTier' | 'scopes'>,
  capability: IntegrationCapability
): CapabilityDecision {
  const base = {
    id: capability.id,
    label: capability.label,
    tier: capability.tier,
    requiresStepUp: capability.tier === 'destructive',
  };
  if (!account.enabled) return { ...base, allowed: false, reason: 'Account is disabled' };
  if (!USABLE.has(account.status)) {
    return { ...base, allowed: false, reason: `Credential is ${account.status}` };
  }
  if (PERMISSION_RANK[capability.tier] > PERMISSION_RANK[account.permissionTier]) {
    return {
      ...base,
      allowed: false,
      reason: `Needs ${capability.tier} permission; account is limited to ${account.permissionTier}`,
    };
  }
  const needed = capability.anyOfScopes ?? [];
  if (needed.length && account.scopes.length && !needed.some((s) => account.scopes.includes(s))) {
    return { ...base, allowed: false, reason: `Token lacks scope (${needed.join(' or ')})` };
  }
  return { ...base, allowed: true, reason: base.requiresStepUp ? 'Allowed with step-up' : 'Allowed' };
}

export function accountCapabilities(account: RegistryAccount): CapabilityDecision[] {
  const adapter = findAdapter(account.platform);
  return adapter ? adapter.capabilities.map((c) => evaluateCapability(account, c)) : [];
}

// ── Env (legacy single-account) discovery ───────────────────────────────────

function envToken(env: Env, adapter: IntegrationAdapter): string {
  for (const key of adapter.envTokenKeys) {
    const value = String(env?.[key] || '').trim();
    if (value) return value;
  }
  return '';
}

/** env অ্যাকাউন্টের tier: INTEGRATION_ENV_TIER_<PLATFORM>; ডিফল্ট destructive (আগের আচরণ অপরিবর্তিত)। */
export function envTier(env: Env, platform: string): PermissionTier {
  const raw = String(env?.[`INTEGRATION_ENV_TIER_${platform.toUpperCase()}`] || '').trim().toLowerCase();
  return (PERMISSION_TIERS as string[]).includes(raw) ? (raw as PermissionTier) : 'destructive';
}

const hintOf = (token: string) => (token.length > 8 ? `…${token.slice(-4)}` : '…');

// ── Verify cache (per isolate) ──────────────────────────────────────────────

const verifyCache = new Map<string, { at: number; result: VerifyResult }>();

export function resetIntegrationCache(): void {
  verifyCache.clear();
}

async function verifyCached(
  cacheKey: string,
  adapter: IntegrationAdapter,
  token: string,
  fetchImpl: typeof fetch,
  force: boolean
): Promise<VerifyResult> {
  const hit = verifyCache.get(cacheKey);
  if (!force && hit && Date.now() - hit.at < VERIFY_TTL_MS) return hit.result;
  const result = await adapter.verify(token, fetchImpl);
  verifyCache.set(cacheKey, { at: Date.now(), result });
  return result;
}

// ── Supabase store ──────────────────────────────────────────────────────────

interface Store {
  url: string;
  headers: Record<string, string>;
  fetchImpl: typeof fetch;
}

function storeFor(env: Env, fetchImpl: typeof fetch): Store | null {
  const cfg = resolveSupabaseAdmin(env);
  if (!cfg) return null;
  return {
    url: cfg.url,
    fetchImpl,
    headers: { apikey: cfg.key, Authorization: `Bearer ${cfg.key}`, 'Content-Type': 'application/json' },
  };
}

async function rpc<T>(store: Store, fn: string, body: Record<string, unknown>): Promise<T> {
  const res = await timedFetch(store.fetchImpl, `${store.url}/rest/v1/rpc/${fn}`, {
    method: 'POST',
    headers: store.headers,
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${fn} failed (HTTP ${res.status})`);
  return (await res.json().catch(() => null)) as T;
}

const SELECT =
  'id,platform,label,permission_tier,enabled,secret_hint,identity,scopes,expires_at,last_status,last_error,last_verified_at';

function rowToAccount(raw: Record<string, unknown>): RegistryAccount {
  const lastStatus = String(raw.last_status || 'untested') as AccountStatus;
  const expiresAt = (raw.expires_at as string) || null;
  // বাংলা মন্তব্য: সেভ করা active অ্যাকাউন্টের মেয়াদ পড়ার সময় আবার হিসাব — যাতে expire হলে সাথে সাথে দেখা যায়।
  const status = USABLE.has(lastStatus) ? statusFromExpiry(expiresAt) : lastStatus;
  return {
    id: String(raw.id),
    platform: String(raw.platform),
    label: String(raw.label),
    source: 'vault',
    permissionTier: (String(raw.permission_tier) as PermissionTier) || 'read',
    enabled: raw.enabled !== false,
    status,
    identity: (raw.identity as string) || null,
    scopes: Array.isArray(raw.scopes) ? raw.scopes.map(String) : [],
    expiresAt,
    lastVerifiedAt: (raw.last_verified_at as string) || null,
    detail: (raw.last_error as string) || (status === 'untested' ? 'Not verified yet' : 'Verified'),
    secretHint: (raw.secret_hint as string) || null,
  };
}

async function listStored(store: Store): Promise<RegistryAccount[]> {
  const res = await timedFetch(
    store.fetchImpl,
    `${store.url}/rest/v1/integration_accounts?select=${SELECT}&order=platform.asc,label.asc`,
    { headers: store.headers }
  );
  if (!res.ok) throw new Error(`integration_accounts read failed (HTTP ${res.status})`);
  const rows = await res.json().catch(() => []);
  return (Array.isArray(rows) ? rows : []).map((r) => rowToAccount(r as Record<string, unknown>));
}

async function markVerified(store: Store, id: string, result: VerifyResult): Promise<void> {
  await timedFetch(store.fetchImpl, `${store.url}/rest/v1/integration_accounts?id=eq.${id}`, {
    method: 'PATCH',
    headers: { ...store.headers, Prefer: 'return=minimal' },
    body: JSON.stringify({
      last_status: result.status,
      identity: result.identity,
      scopes: result.scopes,
      expires_at: result.expiresAt,
      last_error: USABLE.has(result.status) ? null : result.detail,
      last_verified_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  }).catch(() => undefined);
}

function applyVerify(account: RegistryAccount, result: VerifyResult): RegistryAccount {
  return {
    ...account,
    status: result.status,
    identity: result.identity,
    scopes: result.scopes,
    expiresAt: result.expiresAt,
    detail: result.detail,
    lastVerifiedAt: new Date().toISOString(),
  };
}

// ── Collection ──────────────────────────────────────────────────────────────

interface Collected {
  accounts: RegistryAccount[];
  storage: 'supabase-vault' | 'unavailable' | 'error';
  storageError: string | null;
  tokenFor: (account: RegistryAccount) => Promise<string>;
}

async function collectAccounts(env: Env, fetchImpl: typeof fetch, force: boolean): Promise<Collected> {
  const store = storeFor(env, fetchImpl);
  const envAccounts = await Promise.all(
    INTEGRATION_ADAPTERS.map(async (adapter) => {
      const token = envToken(env, adapter);
      if (!token) return null;
      const account: RegistryAccount = {
        id: `${ENV_ID_PREFIX}${adapter.platform}`,
        platform: adapter.platform,
        label: 'Environment default',
        source: 'env',
        permissionTier: envTier(env, adapter.platform),
        enabled: true,
        status: 'untested',
        identity: null,
        scopes: [],
        expiresAt: null,
        lastVerifiedAt: null,
        detail: '',
        secretHint: hintOf(token),
      };
      return applyVerify(account, await verifyCached(account.id, adapter, token, fetchImpl, force));
    })
  );

  let stored: RegistryAccount[] = [];
  let storage: Collected['storage'] = store ? 'supabase-vault' : 'unavailable';
  let storageError: string | null = store ? null : 'Supabase service role is not configured';
  if (store) {
    try {
      stored = await listStored(store);
    } catch (err) {
      storage = 'error';
      storageError = err instanceof Error ? err.message : 'Registry read failed';
    }
  }

  const secretOf = async (id: string) => {
    if (!store) throw new Error('Registry storage unavailable');
    const secret = await rpc<string>(store, 'integration_account_secret', { p_id: id });
    if (!secret) throw new Error('Secret not found');
    return secret;
  };

  // বাংলা মন্তব্য: সেভ করা অ্যাকাউন্ট ১৫ মিনিটের বেশি পুরোনো যাচাই হলে (বা refresh=1) আবার যাচাই।
  stored = await Promise.all(
    stored.map(async (account) => {
      const age = account.lastVerifiedAt ? Date.now() - Date.parse(account.lastVerifiedAt) : Infinity;
      const adapter = findAdapter(account.platform);
      if (!store || !adapter || !account.enabled || (!force && age < STORED_REVERIFY_MS)) return account;
      try {
        const result = await adapter.verify(await secretOf(account.id), fetchImpl);
        await markVerified(store, account.id, result);
        return applyVerify(account, result);
      } catch (err) {
        return { ...account, status: 'error' as const, detail: err instanceof Error ? err.message : 'Verify failed' };
      }
    })
  );

  const tokenFor = async (account: RegistryAccount) => {
    if (account.source === 'env') {
      const adapter = findAdapter(account.platform);
      return adapter ? envToken(env, adapter) : '';
    }
    return secretOf(account.id);
  };

  return {
    accounts: [...envAccounts.filter((a): a is RegistryAccount => a !== null), ...stored],
    storage,
    storageError,
    tokenFor,
  };
}

const withCapabilities = (account: RegistryAccount) => ({
  ...account,
  capabilities: accountCapabilities(account),
});

// ── Search ──────────────────────────────────────────────────────────────────

export interface UnifiedSearchHit extends SearchHit {
  platform: string;
  accountId: string;
  accountLabel: string;
}

async function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<T>((_, reject) => {
        timer = setTimeout(() => reject(new Error('Search timed out')), ms);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function unifiedSearch(
  collected: Collected,
  query: string,
  filter: { platform?: string; account?: string },
  fetchImpl: typeof fetch
) {
  const targets = collected.accounts.filter((a) => {
    if (filter.platform && a.platform !== filter.platform) return false;
    if (filter.account && a.id !== filter.account) return false;
    return accountCapabilities(a).some((c) => c.id === 'search' && c.allowed);
  });
  const results: UnifiedSearchHit[] = [];
  const errors: Array<{ accountId: string; error: string }> = [];
  await Promise.all(
    targets.map(async (account) => {
      const adapter = findAdapter(account.platform);
      if (!adapter) return;
      try {
        const token = await collected.tokenFor(account);
        const hits = await withTimeout(adapter.search(token, query, fetchImpl), SEARCH_TIMEOUT_MS);
        for (const hit of hits) {
          results.push({ ...hit, platform: account.platform, accountId: account.id, accountLabel: account.label });
        }
      } catch (err) {
        errors.push({ accountId: account.id, error: err instanceof Error ? err.message : 'Search failed' });
      }
    })
  );
  return { query, results, errors, searchedAccounts: targets.map((a) => a.id) };
}

// ── Route handler ───────────────────────────────────────────────────────────

const asRecord = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {};

function parseTier(raw: unknown): PermissionTier | null {
  return typeof raw === 'string' && (PERMISSION_TIERS as string[]).includes(raw) ? (raw as PermissionTier) : null;
}

function parseToken(raw: unknown): string | null {
  const token = typeof raw === 'string' ? raw.trim() : '';
  return token.length >= 8 && token.length <= 512 && !/\s/.test(token) ? token : null;
}

export async function handleAdminIntegrationsRoute(
  path: string,
  request: Request,
  env: Env,
  audit: AdminAuditContext,
  fetchImpl: typeof fetch = fetch
): Promise<Response | null> {
  if (path !== '/api/admin/integrations' && !path.startsWith('/api/admin/integrations/')) return null;
  const reply = (data: unknown, status = 200) => jsonEdgeResponse(data, status, request, undefined, env);
  const method = request.method;
  const url = new URL(request.url);
  const store = storeFor(env, fetchImpl);

  if (path === '/api/admin/integrations' && method === 'GET') {
    const collected = await collectAccounts(env, fetchImpl, url.searchParams.get('refresh') === '1');
    return reply({
      adapters: INTEGRATION_ADAPTERS.map(adapterManifest),
      accounts: collected.accounts.map(withCapabilities),
      storage: collected.storage,
      storageError: collected.storageError,
      checkedAt: new Date().toISOString(),
    });
  }

  if (path === '/api/admin/integrations/search' && method === 'GET') {
    const query = (url.searchParams.get('q') || '').trim();
    if (query.length < 2 || query.length > 100) {
      return reply({ success: false, error: 'Search query must be 2–100 characters' }, 400);
    }
    const collected = await collectAccounts(env, fetchImpl, false);
    const filter = {
      platform: url.searchParams.get('platform') || undefined,
      account: url.searchParams.get('account') || undefined,
    };
    return reply(await unifiedSearch(collected, query, filter, fetchImpl));
  }

  if (path === '/api/admin/integrations/authorize' && method === 'GET') {
    const accountId = url.searchParams.get('account') || '';
    const capabilityId = url.searchParams.get('capability') || '';
    const collected = await collectAccounts(env, fetchImpl, false);
    const account = collected.accounts.find((a) => a.id === accountId);
    if (!account) return reply({ success: false, error: 'Unknown account' }, 404);
    const decision = accountCapabilities(account).find((c) => c.id === capabilityId);
    if (!decision) return reply({ success: false, error: 'Unknown capability for this platform' }, 404);
    return reply({ success: true, accountId, platform: account.platform, ...decision });
  }

  if (path === '/api/admin/integrations/accounts' && method === 'POST') {
    if (!store) return reply({ success: false, error: 'Registry storage unavailable (Supabase not configured)' }, 503);
    const body = asRecord(await request.json().catch(() => null));
    const adapter = findAdapter(String(body.platform || ''));
    const label = String(body.label || '').trim();
    const tier = parseTier(body.permissionTier);
    const token = parseToken(body.token);
    if (!adapter) return reply({ success: false, error: 'Unknown platform' }, 400);
    if (!LABEL_RE.test(label)) return reply({ success: false, error: 'Label must be 1–60 letters, digits, space, . @ _ -' }, 400);
    if (!tier) return reply({ success: false, error: 'permissionTier must be read, write or destructive' }, 400);
    if (!token) return reply({ success: false, error: 'Token looks invalid' }, 400);
    const result = await adapter.verify(token, fetchImpl);
    if (!USABLE.has(result.status)) {
      return reply({ success: false, error: `Token not saved: ${result.detail}`, verify: result }, 422);
    }
    try {
      const id = await rpc<string>(store, 'integration_account_save', {
        p_id: null,
        p_platform: adapter.platform,
        p_label: label,
        p_tier: tier,
        p_enabled: true,
        p_secret: token,
        p_secret_hint: hintOf(token),
        p_actor: audit.actor,
      });
      await markVerified(store, String(id), result);
      audit.details = `add ${adapter.platform} account "${label}" (${tier}) as ${result.identity ?? 'unknown'}`;
      return reply({ success: true, id, verify: result }, 201);
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Save failed';
      const duplicate = /409|23505/.test(message);
      return reply({ success: false, error: duplicate ? 'An account with this label already exists' : message }, duplicate ? 409 : 502);
    }
  }

  const match = path.match(/^\/api\/admin\/integrations\/accounts\/([^/]+)(\/verify)?$/);
  if (!match) return null;
  const id = decodeURIComponent(match[1]);
  const isVerify = Boolean(match[2]);

  if (isVerify && method === 'POST') {
    const collected = await collectAccounts(env, fetchImpl, false);
    const account = collected.accounts.find((a) => a.id === id);
    const adapter = account ? findAdapter(account.platform) : null;
    if (!account || !adapter) return reply({ success: false, error: 'Unknown account' }, 404);
    try {
      const result = await adapter.verify(await collected.tokenFor(account), fetchImpl);
      verifyCache.set(account.id, { at: Date.now(), result });
      if (account.source === 'vault' && store) await markVerified(store, account.id, result);
      audit.details = `verify ${account.platform} account "${account.label}" → ${result.status}`;
      return reply({ success: true, account: withCapabilities(applyVerify(account, result)) });
    } catch (err) {
      return reply({ success: false, error: err instanceof Error ? err.message : 'Verify failed' }, 502);
    }
  }

  if (isVerify) return null;
  if (id.startsWith(ENV_ID_PREFIX) && (method === 'PATCH' || method === 'DELETE')) {
    return reply({ success: false, error: 'Environment accounts are managed in the secret store, not here' }, 400);
  }
  if (!UUID_RE.test(id)) return reply({ success: false, error: 'Invalid account id' }, 400);
  if (!store) return reply({ success: false, error: 'Registry storage unavailable (Supabase not configured)' }, 503);

  if (method === 'DELETE') {
    const deleted = await rpc<boolean>(store, 'integration_account_delete', { p_id: id }).catch(() => false);
    audit.details = `delete integration account ${id}`;
    return deleted ? reply({ success: true }) : reply({ success: false, error: 'Account not found' }, 404);
  }

  if (method === 'PATCH') {
    const body = asRecord(await request.json().catch(() => null));
    const label = body.label === undefined ? null : String(body.label).trim();
    const tier = body.permissionTier === undefined ? null : parseTier(body.permissionTier);
    const token = body.token === undefined ? null : parseToken(body.token);
    if (label !== null && !LABEL_RE.test(label)) return reply({ success: false, error: 'Invalid label' }, 400);
    if (body.permissionTier !== undefined && !tier) return reply({ success: false, error: 'Invalid permissionTier' }, 400);
    if (body.token !== undefined && !token) return reply({ success: false, error: 'Token looks invalid' }, 400);
    let verify: VerifyResult | null = null;
    if (token) {
      const rows = await listStored(store).catch(() => []);
      const adapter = findAdapter(rows.find((r) => r.id === id)?.platform ?? '');
      if (!adapter) return reply({ success: false, error: 'Account not found' }, 404);
      verify = await adapter.verify(token, fetchImpl);
      if (!USABLE.has(verify.status)) {
        return reply({ success: false, error: `Token not saved: ${verify.detail}`, verify }, 422);
      }
    }
    try {
      await rpc<string>(store, 'integration_account_save', {
        p_id: id,
        p_platform: null,
        p_label: label,
        p_tier: tier,
        p_enabled: typeof body.enabled === 'boolean' ? body.enabled : null,
        p_secret: token,
        p_secret_hint: token ? hintOf(token) : null,
        p_actor: audit.actor,
      });
      if (verify) await markVerified(store, id, verify);
      const changes = [
        label !== null ? 'label' : '',
        tier ? `tier=${tier}` : '',
        typeof body.enabled === 'boolean' ? `enabled=${body.enabled}` : '',
        token ? 'token rotated' : '',
      ].filter(Boolean);
      audit.details = `update integration account ${id}: ${changes.join(', ') || 'no changes'}`;
      return reply({ success: true, verify });
    } catch (err) {
      return reply({ success: false, error: err instanceof Error ? err.message : 'Update failed' }, 502);
    }
  }

  return null;
}
