/**
 * বাংলা মন্তব্য (#2997): edge-gateway-এর tier-MRR SSOT-চেইনের regression টেস্ট —
 * `GET /api/billing/plans` পেলে লাইভ মান, না পেলে fallback + সৎ `tierPricingSource`।
 */
import { describe, expect, it } from 'vitest';
import { listSupabaseUsers, mapAuthUser, tierMrrFromPlans } from './adminRealData';

describe('tierMrrFromPlans (#2997 — pricing SSOT live path)', () => {
  it('valid billing-plans payload → tier → monthly USD map (capitalized tiers)', () => {
    const payload = {
      plans: {
        free: { id: 'price_free', price: 0, cost: 0 },
        pro: { id: 'price_pro_monthly', price: 10, cost: 10 },
        enterprise: { id: 'price_enterprise_monthly', price: 100, cost: 100 },
      },
    };
    expect(tierMrrFromPlans(payload)).toEqual({ Free: 0, Pro: 10, Enterprise: 100 });
  });

  it('missing/invalid plans shape → null (caller uses fallback)', () => {
    expect(tierMrrFromPlans(null)).toBeNull();
    expect(tierMrrFromPlans(undefined)).toBeNull();
    expect(tierMrrFromPlans('nope')).toBeNull();
    expect(tierMrrFromPlans([1, 2])).toBeNull();
    expect(tierMrrFromPlans({})).toBeNull();
    expect(tierMrrFromPlans({ plans: null })).toBeNull();
    expect(tierMrrFromPlans({ plans: [] })).toBeNull();
  });

  it('plans without numeric prices → null; mixed entries keep only valid ones', () => {
    expect(
      tierMrrFromPlans({ plans: { free: { price: '0' }, pro: { price: -5 }, enterprise: {} } })
    ).toBeNull();
    expect(
      tierMrrFromPlans({
        plans: { pro: { price: 10 }, free: { price: Number.NaN }, enterprise: { price: 100 } },
      })
    ).toEqual({ Pro: 10, Enterprise: 100 });
  });
});

describe('mapAuthUser tier-MRR precedence (#2997)', () => {
  const raw = {
    id: 'u1',
    email: 'u1@example.com',
    created_at: '2026-12-01T00:00:00Z',
    // বাংলা মন্তব্য: TIERS সেট case-sensitive — Supabase metadata ক্যানোনিকাল 'Pro' রাখে।
    app_metadata: { tier: 'Pro' },
  };

  it('live tier map wins over the fallback constant', () => {
    expect(mapAuthUser(raw, 0, { Free: 1, Pro: 12, Enterprise: 300 }).mrr).toBe(12);
  });

  it('without a live map the labelled fallback constant applies (not SSOT)', () => {
    expect(mapAuthUser(raw, 0).mrr).toBe(10);
  });

  it('unknown tier still lands on Free and uses the map value', () => {
    const bogus = { ...raw, app_metadata: { tier: 'bogus' } };
    const rec = mapAuthUser(bogus, 0, { Free: 2, Pro: 12, Enterprise: 300 });
    expect(rec.tier).toBe('Free');
    expect(rec.mrr).toBe(2);
  });
});

describe('listSupabaseUsers threads the live tier map through (#2997)', () => {
  const env = {
    SUPABASE_URL: 'https://sb.example.invalid',
    SUPABASE_SERVICE_ROLE_KEY: 'svc-key',
  };
  const supabaseUsersPayload = {
    users: [
      { id: 'a', email: 'a@x.com', app_metadata: { tier: 'Enterprise' } },
      { id: 'b', email: 'b@x.com', app_metadata: { tier: 'Pro' } },
    ],
  };

  it('mrr comes from the live map, not the fallback', async () => {
    const mockFetch: typeof fetch = async () =>
      new Response(JSON.stringify(supabaseUsersPayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    const users = await listSupabaseUsers(env, mockFetch, {
      Free: 0,
      Pro: 7,
      Enterprise: 123,
    });
    expect(users).not.toBeNull();
    expect(users!.find((u) => u.id === 'a')!.mrr).toBe(123);
    expect(users!.find((u) => u.id === 'b')!.mrr).toBe(7);
  });

  it('unconfigured Supabase env still returns null (unknown), regardless of the map', async () => {
    const mockFetch: typeof fetch = async () => new Response('{}', { status: 200 });
    expect(await listSupabaseUsers({}, mockFetch, { Free: 0, Pro: 7, Enterprise: 123 })).toBeNull();
  });
});
