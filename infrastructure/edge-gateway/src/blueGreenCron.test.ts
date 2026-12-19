import { describe, expect, it, vi } from 'vitest';
import { runBlueGreenCron, type KVStoreLike, type PendingRollout } from './blueGreenCron';

const TARGET_SHA = 'a'.repeat(40);
const OLD_URL = 'https://old-api.onrender.com';
const NEW_URL = 'https://new-api.onrender.com';

function makeMemoryKv(initial: Record<string, string> = {}): KVStoreLike & { store: Map<string, string> } {
  const store = new Map<string, string>(Object.entries(initial));
  return {
    store,
    async get(key: string) {
      return store.get(key) ?? null;
    },
    async put(key: string, value: string) {
      store.set(key, value);
    },
    async delete(key: string) {
      store.delete(key);
    },
  };
}

function pendingRollout(overrides: Partial<PendingRollout> = {}): PendingRollout {
  return {
    kv_key: 'ACTIVE_API_BACKEND',
    standby_url: NEW_URL,
    standby_health: '/healthz',
    old_active_url: OLD_URL,
    expected_active_url: OLD_URL,
    old_active_service_id: 'srv-oldapi123',
    old_active_key_env: 'RENDER_API_KEY_5',
    deploy_id: 'dep-rollout123',
    target_sha: TARGET_SHA,
    ...overrides,
  };
}

function enqueue(kv: KVStoreLike & { store: Map<string, string> }, pending: PendingRollout): void {
  kv.store.set('PENDING_ROLLOUT_ACTIVE_API_BACKEND', JSON.stringify(pending));
}

describe('runBlueGreenCron', () => {
  it('returns empty results when no pending rollouts exist', async () => {
    const kv = makeMemoryKv();
    const fetchMock = vi.fn();
    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);
    expect(res).toEqual({ switched: [], waiting: [] });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('switches only after healthy + exact-release verification, then syncs old active at that SHA', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: TARGET_SHA }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        id: 'srv-oldapi123',
        serviceDetails: { url: OLD_URL },
      }), { status: 200 }))
      .mockResolvedValueOnce(new Response('{"id":"dep-sync"}', { status: 201 }));

    const res = await runBlueGreenCron(
      { SUPREMEAI_KV: kv, RENDER_API_KEY_5: 'rnd_test' },
      fetchMock as unknown as typeof fetch,
    );

    expect(res).toEqual({ switched: ['ACTIVE_API_BACKEND'], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(NEW_URL);
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls[0][0]).toBe(`${NEW_URL}/healthz`);
    expect(fetchMock.mock.calls[1][0]).toBe(`${NEW_URL}/release`);
    expect(fetchMock.mock.calls[2][0]).toBe('https://api.render.com/v1/services/srv-oldapi123');
    expect(fetchMock.mock.calls[3][0]).toBe('https://api.render.com/v1/services/srv-oldapi123/deploys');
    expect(JSON.parse(fetchMock.mock.calls[3][1].body as string)).toEqual({
      clearCache: 'do_not_clear',
      commitId: TARGET_SHA,
    });
  });

  it('does not promote a healthy standby that is still serving an older commit', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: 'b'.repeat(40) }), { status: 200 }));

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: ['ACTIVE_API_BACKEND'] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(OLD_URL);
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('keeps the active pointer and pending record when health is not ready', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response('booting', { status: 503 }));

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: ['ACTIVE_API_BACKEND'] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(OLD_URL);
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('fails closed when reading the active pointer from KV fails', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const originalGet = kv.get.bind(kv);
    kv.get = async (key: string) => {
      if (key === 'ACTIVE_API_BACKEND') throw new Error('KV unavailable');
      return originalGet(key);
    };
    const fetchMock = vi.fn();

    await expect(runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch))
      .rejects.toThrow('KV unavailable');

    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(OLD_URL);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('discards stale rollout intent if the active pointer changed before the Cron began', async () => {
    const currentUrl = 'https://operator-selected.onrender.com';
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: currentUrl });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn();

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(currentUrl);
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rechecks the active pointer after network probes before switching', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn()
      .mockImplementationOnce(async () => {
        kv.store.set('ACTIVE_API_BACKEND', 'https://operator-selected.onrender.com');
        return new Response('ok', { status: 200 });
      })
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: TARGET_SHA }), { status: 200 }));

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe('https://operator-selected.onrender.com');
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('does not promote an older snapshot after a newer workflow replaces its pending record', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout());
    const fetchMock = vi.fn()
      .mockImplementationOnce(async () => {
        enqueue(kv, pendingRollout({ target_sha: 'b'.repeat(40), deploy_id: 'dep-newer' }));
        return new Response('ok', { status: 200 });
      })
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: TARGET_SHA }), { status: 200 }));

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(OLD_URL);
    expect(JSON.parse(kv.store.get('PENDING_ROLLOUT_ACTIVE_API_BACKEND') as string).target_sha)
      .toBe('b'.repeat(40));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('discards malformed or legacy pending records that lack deployment evidence', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout({ deploy_id: '' }));
    const fetchMock = vi.fn();

    await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(OLD_URL);
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('does not sync a Render service whose metadata URL differs from the active slot', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout({ old_active_service_id: 'srv-unrelated123' }));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: TARGET_SHA }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        id: 'srv-unrelated123',
        serviceDetails: { url: 'https://unrelated.onrender.com' },
      }), { status: 200 }));

    const res = await runBlueGreenCron(
      { SUPREMEAI_KV: kv, RENDER_API_KEY_5: 'rnd_test' },
      fetchMock as unknown as typeof fetch,
    );

    expect(res).toEqual({ switched: ['ACTIVE_API_BACKEND'], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(NEW_URL);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('does not use an arbitrary secret name from the pending KV record', async () => {
    const kv = makeMemoryKv({ ACTIVE_API_BACKEND: OLD_URL });
    enqueue(kv, pendingRollout({ old_active_key_env: 'SUPABASE_SERVICE_ROLE_KEY' }));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ commit: TARGET_SHA }), { status: 200 }));

    const res = await runBlueGreenCron(
      { SUPREMEAI_KV: kv, SUPABASE_SERVICE_ROLE_KEY: 'do-not-use' },
      fetchMock as unknown as typeof fetch,
    );

    expect(res).toEqual({ switched: ['ACTIVE_API_BACKEND'], waiting: [] });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe(NEW_URL);
  });
});
