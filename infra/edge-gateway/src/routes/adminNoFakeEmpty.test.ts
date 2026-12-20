/**
 * বাংলা মন্তব্য: admin dispatch-এর শেষ ফলব্যাক আর "সব ঠিক আছে/কিছু নেই" বানায় না।
 * gateway রুটটা না দিলে (404/501) আগে `/api/admin/llm-gateway` স্থির ক্যাটালগ + `gatewayStatus:'healthy'`
 * এবং customers/block-ip/providers সাব-রুটের GET `success:true` + খালি তালিকা দিত — উৎসহীন।
 */
import { describe, expect, it } from 'vitest';
import { createEdgeGatewayApp } from '../app';

const env = { ADMIN_KEY: 'unit-test-admin-passkey-32-chars!!', SUPREMEAI_BACKEND_URL: 'https://gw.test' };
const gatewayLacksRoute = (async () =>
  Response.json({ detail: 'Not Found' }, { status: 404 })) as unknown as typeof fetch;

async function get(path: string) {
  const app = createEdgeGatewayApp({ fetch: gatewayLacksRoute });
  const res = await app.request(`https://edge.supremeai.bd${path}`, { headers: { 'X-Admin-Token': env.ADMIN_KEY } }, env);
  return { status: res.status, body: (await res.json()) as Record<string, unknown> };
}

describe('admin dispatch fallbacks are honest when the gateway lacks the route', () => {
  it('llm-gateway no longer claims a healthy gateway with zero traffic', async () => {
    const { status, body } = await get('/api/admin/llm-gateway');
    expect(status).toBe(501);
    expect(body.notWired).toBe(true);
    expect(body.gatewayStatus).toBeUndefined();
    expect(body.routes).toBeUndefined();
  });

  it.each(['/api/admin/customers/c1', '/api/admin/security/block-ip/1.2.3.4', '/api/admin/providers/openai'])(
    'GET %s is 501, not success:true with an empty list',
    async (path) => {
      const { status, body } = await get(path);
      expect(status).toBe(501);
      expect(body.success).toBe(false);
      for (const v of Object.values(body)) expect(Array.isArray(v)).toBe(false);
    }
  );
});
