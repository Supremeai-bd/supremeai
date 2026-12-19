import { describe, expect, it, vi } from 'vitest';
import { runBlueGreenCron, type KVStoreLike } from './blueGreenCron';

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

describe('runBlueGreenCron', () => {
  it('returns empty results when no pending rollouts exist', async () => {
    const kv = makeMemoryKv();
    const fetchMock = vi.fn();
    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);
    expect(res).toEqual({ switched: [], waiting: [] });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('switches KV, deletes pending key, and syncs old active when standby health is 200', async () => {
    const kv = makeMemoryKv({
      ACTIVE_API_BACKEND: 'https://old.example.invalid',
      PENDING_ROLLOUT_ACTIVE_API_BACKEND: JSON.stringify({
        kv_key: 'ACTIVE_API_BACKEND',
        standby_url: 'https://new.example.invalid',
        standby_health: '/healthz',
        old_active_service_id: 'srv-old-api',
        old_active_key_env: 'RENDER_API_KEY_5',
      }),
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
      .mockResolvedValueOnce(new Response('{"id":"dep-sync"}', { status: 201 }));

    const res = await runBlueGreenCron(
      { SUPREMEAI_KV: kv, RENDER_API_KEY_5: 'rnd_test' },
      fetchMock as unknown as typeof fetch,
    );

    expect(res).toEqual({ switched: ['ACTIVE_API_BACKEND'], waiting: [] });
    expect(kv.store.get('ACTIVE_API_BACKEND')).toBe('https://new.example.invalid');
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_API_BACKEND')).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe('https://new.example.invalid/healthz');
    expect(fetchMock.mock.calls[1][0]).toBe('https://api.render.com/v1/services/srv-old-api/deploys');
  });

  it('keeps active KV untouched and retains pending key when standby health fails', async () => {
    const kv = makeMemoryKv({
      ACTIVE_WORKER_BACKEND: 'https://old-worker.example.invalid',
      PENDING_ROLLOUT_ACTIVE_WORKER_BACKEND: JSON.stringify({
        kv_key: 'ACTIVE_WORKER_BACKEND',
        standby_url: 'https://new-worker.example.invalid',
        standby_health: '/health',
      }),
    });
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response('booting', { status: 503 }));

    const res = await runBlueGreenCron({ SUPREMEAI_KV: kv }, fetchMock as unknown as typeof fetch);

    expect(res).toEqual({ switched: [], waiting: ['ACTIVE_WORKER_BACKEND'] });
    expect(kv.store.get('ACTIVE_WORKER_BACKEND')).toBe('https://old-worker.example.invalid');
    expect(kv.store.has('PENDING_ROLLOUT_ACTIVE_WORKER_BACKEND')).toBe(true);
  });
});
