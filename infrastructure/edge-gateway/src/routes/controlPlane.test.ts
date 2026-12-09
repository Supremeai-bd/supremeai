/**
 * বাংলা মন্তব্য: control-plane-এ আর জাল সাফল্য নয়।
 * আগে অচেনা যেকোনো সাব-রুট (release-execute, memory/wipe, takeover, hitl resolve, step-up/verify…)
 * কিছু না করেই `success:true, provenance:'edge-adapter'` দিত; safety-mode/thresholds POST কিছু সংরক্ষণ
 * না করেই সফল বলত; আর release-gate কিছু যাচাই না করতে পারলেও `GO` দিত।
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createEdgeGatewayApp } from '../app';
import { releaseGateVerdict } from './controlPlane';

const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!' };
const offlineFetch = (async () => {
  throw new TypeError('network disabled in unit test');
}) as unknown as typeof fetch;

async function call(path: string, method = 'POST', headers: Record<string, string> = { 'X-Admin-Token': env.ADMIN_KEY }) {
  const app = createEdgeGatewayApp({ fetch: offlineFetch });
  const res = await app.request(
    `https://edge.supremeai.bd/api/admin/control-plane/${path}`,
    { method, headers: { ...headers, 'Content-Type': 'application/json' }, body: method === 'GET' ? undefined : '{"safetyMode":"autonomous","decision":"approved"}' },
    env
  );
  return { status: res.status, body: (await res.json()) as Record<string, unknown> };
}

describe('control-plane: no fabricated success', () => {
  it.each([
    'release-execute',
    'memory/wipe',
    'memory/promote',
    'memory/learn',
    'takeover/42',
    'hitl/42/resolve',
    'policies/42/toggle',
    'cron/42/trigger',
    'bridge/42/action',
    'kaggle-dispatch',
    'telegram-dispatch',
    'remediation-plan',
    'graph-query',
    'devtools-audit',
    'topology-action',
  ])('unknown action %s answers an honest 501, never success:true', async (path) => {
    const { status, body } = await call(path);
    expect(status).toBe(501);
    expect(body.success).toBeUndefined();
    expect(body.implemented).toBe(false);
    expect(String(body.error)).toContain('not implemented on the edge gateway');
  });

  it('step-up/verify defers to the real Pages TOTP verifier (unmatched 404), never success:true', async () => {
    const app = createEdgeGatewayApp({ fetch: offlineFetch });
    const res = await app.request(
      'https://edge.supremeai.bd/api/admin/control-plane/step-up/verify',
      { method: 'POST', headers: { 'X-Admin-Token': env.ADMIN_KEY, 'Content-Type': 'application/json' }, body: '{"token":"000000"}' },
      env
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('X-Edge-Gateway-Unmatched')).toBe('1');
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.success).toBeUndefined();
    expect(body.verified).toBeUndefined();
  });

  it.each(['hitl', 'memory', 'external-agents', 'compute-browser', 'finops-omnichannel'])(
    'read route %s no longer claims an empty-but-live list — honest 501',
    async (path) => {
      const { status, body } = await call(path, 'GET');
      expect(status).toBe(501);
      expect(body.implemented).toBe(false);
      for (const v of Object.values(body)) expect(Array.isArray(v)).toBe(false);
    }
  );

  it('safety-mode POST no longer pretends to switch the mode; GET still reports the fixed mode', async () => {
    const post = await call('safety-mode');
    expect(post.status).toBe(501);
    expect(post.body.safetyMode).toBeUndefined();
    const get = await call('safety-mode', 'GET');
    expect(get.status).toBe(200);
    expect(get.body.safetyMode).toBe('dry-run-hitl');
  });

  it('service-health/thresholds POST no longer echoes the body as saved', async () => {
    const { status, body } = await call('service-health/thresholds');
    expect(status).toBe(501);
    expect(body.thresholds).toBeUndefined();
  });

  it('still authenticates before answering 501', async () => {
    const { status } = await call('release-execute', 'POST', {});
    expect(status).toBe(401);
  });
});

describe('releaseGateVerdict', () => {
  const live = (shaMatch: boolean) => ({ renderStatus: 'live', shaMatch });
  const unknown = { renderStatus: 'unknown', shaMatch: false };

  it('GO only when every service is live with a proven SHA match', () => {
    expect(releaseGateVerdict([live(true), live(true), live(true)])).toBe('GO');
  });
  it('DRIFT when any live service runs a different SHA', () => {
    expect(releaseGateVerdict([live(true), live(false), unknown])).toBe('DRIFT');
  });
  it('DEGRADED (not GO) when nothing could be verified', () => {
    expect(releaseGateVerdict([unknown, unknown, unknown])).toBe('DEGRADED');
    expect(releaseGateVerdict([live(true), unknown])).toBe('DEGRADED');
    expect(releaseGateVerdict([])).toBe('DEGRADED');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('release-gate route with every evidence source offline reports DEGRADED', async () => {
    // বাংলা মন্তব্য: GitHub/Render evidence helper-গুলো global fetch ব্যবহার করে — CI-তে নেটওয়ার্ক থাকায়
    // আসল ডেটা (আসল drift সহ) আসত। হারমেটিক রাখতে global fetch-ও অফলাইন।
    vi.stubGlobal('fetch', offlineFetch);
    const { status, body } = await call('release-gate', 'GET');
    expect(status).toBe(200);
    expect(body.verdict).toBe('DEGRADED');
    expect(body.releaseGateVerdict).toBe('DEGRADED');
  });
});
