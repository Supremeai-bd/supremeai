/**
 * বাংলা মন্তব্য: Zero-GitHub-Wait Cloudflare Worker Cron।
 * প্রতি ২ মিনিটে `PENDING_ROLLOUT_ACTIVE_*_BACKEND` কীগুলো চেক করে:
 *   1. Standby-এর হেলথ এন্ডপয়েন্ট 200 OK হলে ACTIVE_*_BACKEND সুইচ করে।
 *   2. পেন্ডিং কী ডিলিট করে এবং পুরোনো Active সার্ভিসে Render সিঙ্ক-ডিপ্লয় ট্রিগার করে।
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
  old_active_url?: string;
  old_active_service_id?: string;
  old_active_key_env?: string;
  deploy_id?: string | null;
  target_sha?: string;
}

export const PENDING_ROLLOUT_KEYS = [
  'PENDING_ROLLOUT_ACTIVE_API_BACKEND',
  'PENDING_ROLLOUT_ACTIVE_WORKER_BACKEND',
  'PENDING_ROLLOUT_ACTIVE_MCP_BACKEND',
] as const;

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

    let pending: PendingRollout;
    try {
      pending = JSON.parse(raw) as PendingRollout;
    } catch {
      await kv.delete(pendingKey);
      continue;
    }

    if (!pending.kv_key || !pending.standby_url || !pending.standby_health) {
      await kv.delete(pendingKey);
      continue;
    }

    const healthUrl = `${pending.standby_url.replace(/\/+$/, '')}${pending.standby_health}`;
    let healthy = false;
    try {
      const resp = await fetchImpl(healthUrl, { method: 'GET' });
      healthy = resp.status === 200;
    } catch {
      healthy = false;
    }

    if (!healthy) {
      waiting.push(pending.kv_key);
      continue;
    }

    await kv.put(pending.kv_key, pending.standby_url.replace(/\/+$/, ''));
    await kv.delete(pendingKey);
    switched.push(pending.kv_key);

    // পুরোনো Active স্লটটিকেও নতুন ভার্সনে সিঙ্ক-ডিপ্লয় ট্রিগার করা (fire-and-forget)।
    const oldId = pending.old_active_service_id?.trim();
    const keyName = pending.old_active_key_env?.trim();
    const renderKey = keyName && typeof env[keyName] === 'string' ? (env[keyName] as string).trim() : '';
    if (oldId && renderKey) {
      try {
        await fetchImpl(`https://api.render.com/v1/services/${oldId}/deploys`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${renderKey}`,
            'Content-Type': 'application/json',
            Accept: 'application/json',
          },
          body: JSON.stringify({ clearCache: 'do_not_clear' }),
        });
      } catch {
        // Non-fatal: active traffic is already safely on standby.
      }
    }
  }

  return { switched, waiting };
}
