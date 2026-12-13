/**
 * বাংলা মন্তব্য: Control Center HITL কিউ এখন gateway-র আসল কিউ থেকে আসে। এখানে যাচাই:
 * shape-ম্যাপিং (UI ক্র্যাশ না করে), upstream-ত্রুটি সৎভাবে পাস-থ্রু, আর সবচেয়ে জরুরি —
 * dry-run কখনো gateway-র resolve ডাকে না (আগে কাঁচা forward হলে "প্রিভিউ" আসলে approve করত)।
 */
import { describe, expect, it } from 'vitest';
import { createEdgeGatewayApp } from '../app';
import { toHitlTicket } from '../lib/controlPlaneHitl';

const GATEWAY = 'https://gw.test';
const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!', SUPREMEAI_BACKEND_URL: GATEWAY };
const QUEUE = [
  {
    id: 'h1',
    action_name: 'rollback',
    command: 'git revert abc123',
    module: 'supremeai-api',
    severity: 'critical',
    context: { requested_by: 'healer-agent', blast_radius: 'gateway only' },
    created_at: '2026-12-09T07:00:00Z',
    status: 'pending',
  },
  { id: 'h2', action_name: 'restart', status: 'indeterminate' },
];

type Call = { method: string; url: string; auth: string | null; body: string | null };

function gateway(responses: Record<string, () => Response>) {
  const calls: Call[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const headers = new Headers(init?.headers);
    calls.push({ method: init?.method ?? 'GET', url, auth: headers.get('authorization'), body: (init?.body as string) ?? null });
    const key = `${init?.method ?? 'GET'} ${url}`;
    if (responses[key]) return responses[key]();
    throw new TypeError(`unexpected network call in unit test: ${key}`);
  }) as unknown as typeof fetch;
  return { calls, fetchImpl };
}

// exact origin match (substring/prefix checks can be fooled by e.g. gw.test.evil.example)
const isGateway = (url: string) => new URL(url).origin === GATEWAY;
const LIST = `GET ${GATEWAY}/api/admin/control-plane/hitl`;
const queueOk = () => Response.json({ items: QUEUE, tickets: QUEUE, status: 'ok' });

async function call(fetchImpl: typeof fetch, path: string, method = 'GET', body?: unknown) {
  const app = createEdgeGatewayApp({ fetch: fetchImpl });
  const res = await app.request(
    `https://edge.supremeai.bd/api/admin/control-plane/${path}`,
    {
      method,
      headers: { 'X-Admin-Token': env.ADMIN_KEY, Authorization: 'Bearer admin-jwt', 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
    env
  );
  return { status: res.status, body: (await res.json()) as Record<string, unknown> };
}

describe('control-plane HITL via the gateway queue', () => {
  it('GET hitl returns the real gateway queue mapped to the UI ticket shape, forwarding the admin auth', async () => {
    const gw = gateway({ [LIST]: queueOk });
    const { status, body } = await call(gw.fetchImpl, 'hitl');
    expect(status).toBe(200);
    expect(body.provenance).toBe('live-gateway');
    expect(body.tickets).toEqual([
      expect.objectContaining({ id: 'h1', actionType: 'rollback', service: 'supremeai-api', requestedBy: 'healer-agent', riskLevel: 'critical', status: 'pending', blastRadius: 'gateway only' }),
      expect.objectContaining({ id: 'h2', requestedBy: 'unknown', status: 'indeterminate', riskLevel: 'medium' }),
    ]);
    // কোনো বানানো খালি তালিকা নয় — উৎসহীন ডোমেইন বাদ।
    expect(body.plans).toBeUndefined();
    expect(gw.calls.filter((c) => isGateway(c.url))).toEqual([
      expect.objectContaining({ method: 'GET', url: `${GATEWAY}/api/admin/control-plane/hitl`, auth: 'Bearer admin-jwt' }),
    ]);
  });

  it('GET hitl passes a gateway rejection through honestly and reports an unreachable gateway as 502', async () => {
    const denied = await call(gateway({ [LIST]: () => Response.json({ detail: 'Admin (superuser) authorization required' }, { status: 403 }) }).fetchImpl, 'hitl');
    expect(denied.status).toBe(403);
    expect(denied.body.tickets).toBeUndefined();
    expect(String(denied.body.error)).toContain('HTTP 403');

    const down = await call(gateway({}).fetchImpl, 'hitl');
    expect(down.status).toBe(502);
    expect(down.body.tickets).toBeUndefined();
  });

  it('dry-run resolve validates against the real queue and never calls the gateway resolve', async () => {
    const gw = gateway({ [LIST]: queueOk });
    const ok = await call(gw.fetchImpl, 'hitl/h1/resolve', 'POST', { decision: 'approved', dryRun: true });
    expect(ok.status).toBe(200);
    expect(ok.body).toMatchObject({ success: true, dryRun: true });
    expect((await call(gw.fetchImpl, 'hitl/h2/resolve', 'POST', { decision: 'approved', dryRun: true })).status).toBe(409);
    expect((await call(gw.fetchImpl, 'hitl/nope/resolve', 'POST', { decision: 'rejected', dryRun: true })).status).toBe(404);
    expect(gw.calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('live resolve forwards the decision to the gateway and relays its verdict', async () => {
    const RESOLVE = `POST ${GATEWAY}/api/admin/control-plane/hitl/h1/resolve`;
    const gw = gateway({ [RESOLVE]: () => Response.json({ id: 'h1', status: 'approved', message: 'Approved', github: [] }) });
    const ok = await call(gw.fetchImpl, 'hitl/h1/resolve', 'POST', { decision: 'approved', dryRun: false });
    expect(ok.status).toBe(200);
    expect(ok.body).toMatchObject({ success: true, dryRun: false, id: 'h1', status: 'approved' });
    expect(JSON.parse(String(gw.calls.find((c) => c.method === 'POST')?.body))).toEqual({ decision: 'approved' });

    const conflict = gateway({ [RESOLVE]: () => Response.json({ detail: 'HITL record is not pending' }, { status: 409 }) });
    const res = await call(conflict.fetchImpl, 'hitl/h1/resolve', 'POST', { decision: 'approved' });
    expect(res.status).toBe(409);
    expect(res.body.success).toBeUndefined();
  });

  it('rejects a resolve without an explicit decision before touching the gateway', async () => {
    const gw = gateway({});
    expect((await call(gw.fetchImpl, 'hitl/h1/resolve', 'POST', { decision: 'maybe' })).status).toBe(400);
    expect(gw.calls.filter((c) => isGateway(c.url))).toEqual([]);
  });

  it('maps sparse records without inventing values the UI would trust', () => {
    const t = toHitlTicket({ id: 'x', severity: 'low' });
    expect(t).toMatchObject({ requestedBy: 'unknown', service: 'unknown', actionType: 'unknown', status: 'unknown', riskLevel: 'medium', idempotencyKey: 'x' });
    expect(typeof t.requestedBy.toLowerCase()).toBe('string');
  });
});

describe('control-plane overview counts are real or unknown — never a fabricated "all clear"', () => {
  it('pendingHitlCount counts only pending tickets from the real gateway queue; takeovers/bridge are unknown', async () => {
    const gw = gateway({ [LIST]: queueOk }); // other probes (GitHub, mesh) fail offline and stay best-effort
    const { status, body } = await call(gw.fetchImpl, 'overview');
    expect(status).toBe(200);
    expect(body.pendingHitlCount).toBe(1); // h1 pending, h2 indeterminate
    expect(body.activeTakeoversCount).toBeNull();
    expect(body.unclaimedBridgeCount).toBeNull();
    expect(gw.calls.find((c) => c.url === `${GATEWAY}/api/admin/control-plane/hitl`)?.auth).toBe('Bearer admin-jwt');
  });

  it.each([
    ['unreachable', {}],
    ['answering 503', { [LIST]: () => Response.json({ detail: 'down' }, { status: 503 }) }],
    ['answering a malformed body', { [LIST]: () => Response.json({ status: 'ok' }) }],
  ])('pendingHitlCount is null (unknown), not 0, when the gateway is %s', async (_label, responses) => {
    const gw = gateway(responses as Record<string, () => Response>);
    const { status, body } = await call(gw.fetchImpl, 'overview');
    expect(status).toBe(200);
    expect(body.pendingHitlCount).toBeNull();
  }, 15000);
});
