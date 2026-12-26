/**
 * বাংলা মন্তব্য: Zero-GitHub-Wait Cloudflare Worker Cron।
 * Pending Blue-Green rollout শুধু তখনই ACTIVE pointer বদলায়, যখন target release
 * identity, health এবং rollout শুরুতে পড়া active pointer—তিনটিই এখনও মিলে যায়।
 */

export interface KVStoreLike {
  get(key: string): Promise<string | null>;
  put(key: string, value: string): Promise<void>;
  delete(key: string): Promise<void>;
}

export interface BlueGreenCronEnv {
  SUPREMEAI_KV?: KVStoreLike;
  [key: string]: unknown;
}

export interface PendingRollout {
  kv_key: string;
  standby_name?: string;
  standby_url: string;
  standby_health: string;
  old_active_url: string;
  expected_active_url: string;
  old_active_service_id?: string;
  old_active_key_env?: string;
  deploy_id: string;
  target_sha: string;
}

export const PENDING_ROLLOUT_KEYS = [
  'PENDING_ROLLOUT_ACTIVE_API_BACKEND',
  'PENDING_ROLLOUT_ACTIVE_WORKER_BACKEND',
  'PENDING_ROLLOUT_ACTIVE_MCP_BACKEND',
] as const;

const RENDER_API_KEY_ENV_NAMES = new Set([
  'RENDER_API_KEY_1',
  'RENDER_API_KEY_2',
  'RENDER_API_KEY_3',
  'RENDER_API_KEY_4',
  'RENDER_API_KEY_5',
  'RENDER_API_KEY_PAYKARI',
]);
const FULL_SHA_RE = /^[0-9a-f]{40}$/;
const DEPLOY_ID_RE = /^[A-Za-z0-9_-]{1,128}$/;
const SERVICE_ID_RE = /^srv-[a-z0-9]+$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const ALLOWED_RENDER_HOST_SUFFIX = `.${['onrender', 'com'].join('.')}`;

/** null means "no active pointer"; undefined means "invalid URL". */
function normalizeBackendUrl(value: unknown): string | null | undefined {
  if (value === null) return null;
  if (typeof value !== 'string' || !value.trim()) return undefined;
  try {
    const url = new URL(value.trim());
    if (
      url.protocol !== 'https:'
      || !url.hostname.endsWith(ALLOWED_RENDER_HOST_SUFFIX)
      || url.username
      || url.password
      || url.port
      || !['', '/'].includes(url.pathname)
      || url.search
      || url.hash
    ) {
      return undefined;
    }
    return url.origin;
  } catch (err) {
    console.debug('[blue-green] normalizeBackendUrl failed:', err);
    return undefined;
  }
}

function validHealthPath(value: unknown): value is string {
  return typeof value === 'string' && /^\/(?!\/)[A-Za-z0-9/_-]+$/.test(value);
}

async function deletePendingIfUnchanged(
  kv: KVStoreLike,
  pendingKey: string,
  expectedValue: string,
): Promise<boolean> {
  if (await kv.get(pendingKey) !== expectedValue) return false;
  await kv.delete(pendingKey);
  return true;
}

async function triggerOldActiveSync(
  pending: PendingRollout,
  env: BlueGreenCronEnv,
  fetchImpl: typeof fetch,
): Promise<void> {
  const serviceId = pending.old_active_service_id?.trim() ?? '';
  const keyName = pending.old_active_key_env?.trim() ?? '';
  if (!SERVICE_ID_RE.test(serviceId) || !RENDER_API_KEY_ENV_NAMES.has(keyName)) return;
  const renderKey = typeof env[keyName] === 'string' ? (env[keyName] as string).trim() : '';
  if (!renderKey) {
    console.warn(`[blue-green] old-active sync skipped: ${keyName} not configured in Worker env.`);
    return;
  }

  try {
    const serviceResponse = await fetchImpl(`https://api.render.com/v1/services/${serviceId}`, {
      method: 'GET',
      redirect: 'manual',
      headers: { Authorization: `Bearer ${renderKey}`, Accept: 'application/json' },
      signal: AbortSignal.timeout(10_000),
    });
    if (!serviceResponse.ok) return;
    const servicePayload = await serviceResponse.json() as unknown;
    const service = isRecord(servicePayload) && isRecord(servicePayload.service)
      ? servicePayload.service
      : servicePayload;
    const expectedOrigin = normalizeBackendUrl(pending.old_active_url);
    const actualOrigin = isRecord(service) && isRecord(service.serviceDetails)
      ? normalizeBackendUrl(service.serviceDetails.url)
      : undefined;
    if (
      !isRecord(service)
      || service.id !== serviceId
      || typeof expectedOrigin !== 'string'
      || actualOrigin !== expectedOrigin
    ) {
      return;
    }

    const response = await fetchImpl(`https://api.render.com/v1/services/${serviceId}/deploys`, {
      method: 'POST',
      redirect: 'manual',
      headers: {
        Authorization: `Bearer ${renderKey}`,
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      // Keep both slots on the exact same source revision after promotion.
      body: JSON.stringify({ clearCache: 'do_not_clear', commitId: pending.target_sha }),
      signal: AbortSignal.timeout(10_000),
    });
    if (!response.ok) {
      console.warn('Blue-Green old-active sync was not accepted by Render.');
    }
  } catch (err) {
    // Non-fatal: traffic is already on the verified standby; mesh parity can retry.
    console.debug('[blue-green] old-active sync failed (non-fatal):', err);
  }
}

async function isHealthResponseReady(kvKey: string, response: Response): Promise<boolean> {
  if (response.status !== 200) return false;
  const contentType = response.headers.get('content-type') || '';
  if (!contentType.toLowerCase().includes('application/json')) {
    return true;
  }
  try {
    const body = (await response.json()) as unknown;
    if (!isRecord(body)) return true;
    const status = typeof body.status === 'string' ? body.status.toLowerCase() : '';
    if (status === 'down' || status === 'error' || status === 'unhealthy' || status === 'starting') {
      return false;
    }
    if (kvKey === 'ACTIVE_API_BACKEND' && body.ready === false) {
      return false;
    }
    // বাংলা মন্তব্য (P1-7): MCP-তে optional Kaggle down থাকলে status='degraded' হতে পারে,
    // তবে critical dependency fail হলে বা status down/unhealthy হলে প্রোমোট হবে না।
    return true;
  } catch {
    return false;
  }
}

export async function runBlueGreenCron(
  env: BlueGreenCronEnv,
  fetchImpl: typeof fetch = fetch,
): Promise<{ switched: string[]; waiting: string[] }> {
  const kv = env.SUPREMEAI_KV;
  const switched: string[] = [];
  const waiting: string[] = [];
  if (!kv) {
    return { switched, waiting };
  }

  for (const pendingKey of PENDING_ROLLOUT_KEYS) {
    const raw = await kv.get(pendingKey);
    if (!raw) {
      continue;
    }

    let value: unknown;
    try {
      value = JSON.parse(raw) as unknown;
    } catch {
      await deletePendingIfUnchanged(kv, pendingKey, raw);
      continue;
    }

    const pendingKeySuffix = pendingKey.slice('PENDING_ROLLOUT_'.length);
    if (!isRecord(value)) {
      await deletePendingIfUnchanged(kv, pendingKey, raw);
      continue;
    }
    const pending = value as unknown as PendingRollout;
    const standbyUrl = normalizeBackendUrl(pending.standby_url);
    const expectedActiveUrl = normalizeBackendUrl(pending.expected_active_url);
    const oldActiveUrl = normalizeBackendUrl(pending.old_active_url);
    const targetSha = typeof pending.target_sha === 'string' ? pending.target_sha.toLowerCase() : '';
    const deployId = typeof pending.deploy_id === 'string' ? pending.deploy_id : '';

    if (
      pending.kv_key !== pendingKeySuffix
      || typeof standbyUrl !== 'string'
      || typeof expectedActiveUrl !== 'string'
      || expectedActiveUrl === standbyUrl
      || typeof oldActiveUrl !== 'string'
      || oldActiveUrl !== expectedActiveUrl
      || !validHealthPath(pending.standby_health)
      || !FULL_SHA_RE.test(targetSha)
      || !DEPLOY_ID_RE.test(deployId)
    ) {
      await deletePendingIfUnchanged(kv, pendingKey, raw);
      continue;
    }

    const activeAtStart = normalizeBackendUrl(await kv.get(pending.kv_key));
    if (activeAtStart !== expectedActiveUrl) {
      // Another rollout/operator already changed the pointer; never replay stale intent.
      await deletePendingIfUnchanged(kv, pendingKey, raw);
      continue;
    }

    const healthUrl = `${standbyUrl}${pending.standby_health}`;
    let verified = false;
    try {
      const healthResponse = await fetchImpl(healthUrl, {
        method: 'GET',
        redirect: 'manual',
        headers: { Accept: 'application/json' },
        signal: AbortSignal.timeout(10_000),
      });
      if (await isHealthResponseReady(pending.kv_key, healthResponse)) {
        const releaseResponse = await fetchImpl(`${standbyUrl}/release`, {
          method: 'GET',
          redirect: 'manual',
          headers: { Accept: 'application/json' },
          signal: AbortSignal.timeout(10_000),
        });
        if (releaseResponse.status === 200) {
          const release = await releaseResponse.json() as unknown;
          verified = isRecord(release)
            && typeof release.commit === 'string'
            && release.commit.toLowerCase() === targetSha;
        }
      }
    } catch {
      verified = false;
    }

    if (!verified) {
      if (await kv.get(pendingKey) === raw) waiting.push(pending.kv_key);
      continue;
    }

    // Re-read both values after network probes. A newer workflow may have
    // replaced this pending record while the standby was being verified.
    if (await kv.get(pendingKey) !== raw) continue;
    const activeBeforeSwitch = normalizeBackendUrl(await kv.get(pending.kv_key));
    if (activeBeforeSwitch !== expectedActiveUrl) {
      await deletePendingIfUnchanged(kv, pendingKey, raw);
      continue;
    }

    await kv.put(pending.kv_key, standbyUrl);
    await deletePendingIfUnchanged(kv, pendingKey, raw);
    switched.push(pending.kv_key);
    await triggerOldActiveSync(pending, env, fetchImpl);
  }

  return { switched, waiting };
}
