/**
 * বাংলা মন্তব্য (#2373): AI memory sync আগে gateway সেশনের `usr-*` id-তে 403 দিত
 * ("AI memory sync needs a Supabase account.") — অথচ owner চুক্টি আগে থেকেই আছে
 * (ssot_adapter + memory sidecar, #1093 write-path map)। এখানে সেই চুক্টি পিন:
 *
 *  ১) cross-runtime সমতা — Python `uuid5(NAMESPACE_DNS, "supremeai.memory.owner:<id>")`
 *     এর হার্ড-কোডেড ভেক্টর দিয়ে TS derive যাচাই (এক অ্যাকাউন্ট, এক owner);
 *  ২) GET/POST এখন `usr-*` সেশনেও derived owner দিয়ে scoped (403 নয়);
 *  ৩) আসল auth UUID আগের মতো pass-through; identity-শূন্য সেশন 403।
 */
import { describe, expect, it, vi } from 'vitest';
import { handleUserMemoriesRequest, memoryOwnerId } from './userMemories';
import type { UpstreamSessionVerification } from './edgeRuntime';

const ENV = {
  SUPABASE_URL: 'https://example.supabase.co',
  SUPABASE_SERVICE_ROLE_KEY: 'service-role-test-key',
};

/** Python `uuid.uuid5(uuid.NAMESPACE_DNS, f"supremeai.memory.owner:{uid}")` — computed upstream. */
const ADMIN_DERIVED = 'a483b3e9-7a3b-5224-b7fb-787a70ae1f7e'; // usr-admin-primary
const LOCAL_DERIVED = '28709de0-2840-5757-b408-1bcfb0956ec6'; // usr-abc123def456
const REAL_UUID = '7c9e6679-7425-40de-944b-e07fc1f90ae7';

const session = (user_id: string): UpstreamSessionVerification => ({
  valid: true,
  isGuest: false,
  user_id,
});

function restMock() {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (init?.method === 'POST') {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>[];
      return Response.json(
        body.map((row, i) => ({ id: `m${i}`, ...row })),
        { status: 201 }
      );
    }
    return Response.json([]);
  }) as unknown as typeof fetch;
  return { calls, fetchImpl };
}

describe('memoryOwnerId — #2373 cross-runtime owner contract', () => {
  it('real auth UUID passes through untouched', async () => {
    await expect(memoryOwnerId(REAL_UUID)).resolves.toBe(REAL_UUID);
  });

  it('derives the SAME uuid5 as core/memory/ssot_adapter + memory sidecar', async () => {
    await expect(memoryOwnerId('usr-admin-primary')).resolves.toBe(ADMIN_DERIVED);
    await expect(memoryOwnerId('usr-abc123def456')).resolves.toBe(LOCAL_DERIVED);
  });
});

describe('handleUserMemoriesRequest — gateway (non-UUID) sessions sync', () => {
  it('GET scopes the list by the derived owner instead of 403ing', async () => {
    const { calls, fetchImpl } = restMock();
    const res = await handleUserMemoriesRequest(
      new Request('https://edge.test/api/user/memories'),
      ENV,
      { fetchImpl, verify: async () => session('usr-admin-primary') }
    );
    expect(res.status).toBe(200);
    expect(calls[0].url).toContain(`owner_id=eq.${ADMIN_DERIVED}`);
    expect(calls[0].url).toContain('workspace_id=is.null');
  });

  it('POST saves rows under the derived owner', async () => {
    const { calls, fetchImpl } = restMock();
    const res = await handleUserMemoriesRequest(
      new Request('https://edge.test/api/user/memories', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ source: 'chatgpt', items: [{ content: 'User likes dhuska' }] }),
      }),
      ENV,
      { fetchImpl, verify: async () => session('usr-abc123def456') }
    );
    expect(res.status).toBe(201);
    const insert = calls.find((c) => c.init?.method === 'POST');
    expect(insert).toBeDefined();
    const rows = JSON.parse(String(insert!.init!.body)) as Array<Record<string, unknown>>;
    expect(rows).toHaveLength(1);
    expect(rows[0].owner_id).toBe(LOCAL_DERIVED);
    await expect(res.json()).resolves.toMatchObject({ success: true, added: 1 });
  });

  it('a real UUID session keeps its owner (pass-through, no derivation)', async () => {
    const { calls, fetchImpl } = restMock();
    const res = await handleUserMemoriesRequest(
      new Request('https://edge.test/api/user/memories'),
      ENV,
      { fetchImpl, verify: async () => session(REAL_UUID) }
    );
    expect(res.status).toBe(200);
    expect(calls[0].url).toContain(`owner_id=eq.${REAL_UUID}`);
  });

  it('a valid session with NO identity still fails closed with 403', async () => {
    const { calls, fetchImpl } = restMock();
    const res = await handleUserMemoriesRequest(
      new Request('https://edge.test/api/user/memories'),
      ENV,
      { fetchImpl, verify: async () => session('') }
    );
    expect(res.status).toBe(403);
    await expect(res.json()).resolves.toMatchObject({
      success: false,
      error: 'Your session has no user identity.',
    });
    expect(calls).toHaveLength(0); // fails closed BEFORE any store I/O
  });

  it('guest sessions stay 401 (unchanged gate)', async () => {
    const { calls, fetchImpl } = restMock();
    const verify = vi.fn(async () => ({ valid: true, isGuest: true }));
    const res = await handleUserMemoriesRequest(
      new Request('https://edge.test/api/user/memories'),
      ENV,
      { fetchImpl, verify }
    );
    expect(res.status).toBe(401);
    expect(calls).toHaveLength(0);
  });
});
