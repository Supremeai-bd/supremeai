/**
 * বাংলা মন্তব্য (#2292/#2374): `/auth/me` plan propagation + 60s cache contract।
 * বর্তমান /auth/me-তে plan ফিল্ড নেই (undefined থাকবে); ফিল্ড এলে session
 * result ও cache দুটোতেই normalized মান ফ্লো করবে।
 */
import { afterEach, describe, expect, it } from 'vitest';
import { resetSessionVerifyCache, verifyUpstreamSession } from './edgeRuntime';

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function authRequest(token: string): Request {
  return new Request('https://edge.test/api/v1/auth/me', {
    headers: { Authorization: `Bearer ${token}` },
  });
}

describe('verifyUpstreamSession plan propagation (#2292/#2374)', () => {
  afterEach(() => resetSessionVerifyCache());

  it('carries a normalized plan through the session result', async () => {
    let calls = 0;
    const fetchImpl = (async (): Promise<Response> => {
      calls += 1;
      return jsonResponse({ email: 'a@b.co', user_id: 'u-1', role: 'user', plan: ' Pro ' });
    }) as unknown as typeof fetch;
    const result = await verifyUpstreamSession(authRequest('tok-plan-1'), 'https://upstream.test', 1000, fetchImpl);
    expect(result.valid).toBe(true);
    expect(result.plan).toBe('pro');
    expect(calls).toBe(1);
  });

  it('keeps plan on the cached read within the 60s TTL', async () => {
    let calls = 0;
    const fetchImpl = (async (): Promise<Response> => {
      calls += 1;
      return jsonResponse({ email: 'a@b.co', user_id: 'u-1', role: 'user', plan: 'enterprise' });
    }) as unknown as typeof fetch;
    const req = authRequest('tok-plan-2');
    const first = await verifyUpstreamSession(req, 'https://upstream.test', 1000, fetchImpl);
    const second = await verifyUpstreamSession(req, 'https://upstream.test', 1000, fetchImpl);
    expect(calls).toBe(1); // cache hit — দ্বিতীয় কলে fetch হয়নি
    expect(first.plan).toBe('enterprise');
    expect(second.plan).toBe('enterprise');
  });

  it('plan stays undefined when /auth/me does not send one (current contract)', async () => {
    const fetchImpl = (async (): Promise<Response> =>
      jsonResponse({ email: 'a@b.co', user_id: 'u-1', role: 'user' })) as unknown as typeof fetch;
    const result = await verifyUpstreamSession(authRequest('tok-plan-3'), 'https://upstream.test', 1000, fetchImpl);
    expect(result.valid).toBe(true);
    expect(result.plan).toBeUndefined();
  });
});
