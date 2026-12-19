/**
 * বাংলা মন্তব্য (#2292/#2374 seat-entitlement truth, design §12.2): resolver ও
 * handler contract — unknown/missing plan → Free/1 safe-fail (Pro fallback
 * নিষিদ্ধ), known plan ঠিকমতো ম্যাপ হয়, admin → Enterprise, আর seat-limit
 * 409 write-এর আগেই থামায়। canonical caps core `plans_ssot.CODE_TIER_LIMITS`
 * -এর সাথে parity (`core/tests/services/test_plans_ssot.py`)।
 */
import { describe, expect, it } from 'vitest';
import type { UpstreamSessionVerification } from './edgeRuntime';
import {
  PLAN_SEAT_CATALOG,
  handleUserTeamRequest,
  resolveSeatEntitlement,
} from './userTeam';

const OWNER_ID = '11111111-2222-3333-4444-555555555555';
const ENV = {
  SUPABASE_URL: 'https://example.supabase.test',
  SUPABASE_SERVICE_ROLE_KEY: 'service-test-key',
};

const ownerRow = {
  id: OWNER_ID,
  email: 'owner@example.com',
  name: 'Owner',
  createdAt: '2026-01-01',
  mfa: false,
};

function session(overrides: Partial<UpstreamSessionVerification> = {}): UpstreamSessionVerification {
  return {
    valid: true,
    isGuest: false,
    user_id: OWNER_ID,
    email: 'owner@example.com',
    role: 'user',
    status: 200,
    ...overrides,
  };
}

/** Stateful fake Supabase REST — team_roster read + team_members write। */
function fakeSupabase() {
  const state = { members: [] as Record<string, unknown>[], writes: 0 };
  const fetchImpl = async (input: unknown, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    if (url.includes('rpc/team_roster')) {
      return Response.json({ owner: ownerRow, members: state.members });
    }
    if (url.includes('rest/v1/team_members') && (init?.method || 'GET') === 'POST') {
      state.writes += 1;
      const body = JSON.parse(String(init?.body || '{}')) as Record<string, unknown>;
      const row = {
        id: '99999999-8888-7777-6666-555555555555',
        email: body.email,
        name: body.display_name || null,
        role: body.role,
        invitedAt: '2026-01-02',
        active: true,
        mfa: false,
      };
      state.members.push(row);
      return Response.json([row], { status: 201 });
    }
    return Response.json({ message: `unexpected call: ${url}` }, { status: 500 });
  };
  return { state, fetchImpl: fetchImpl as unknown as typeof fetch };
}

describe('resolveSeatEntitlement (#2292/#2374)', () => {
  it('canonical catalog matches core plans_ssot (free=1 starter=1 pro=10 enterprise=50)', () => {
    expect(PLAN_SEAT_CATALOG).toEqual({ free: 1, starter: 1, pro: 10, enterprise: 50 });
  });

  it('resolves known plans exactly (case/space normalized)', () => {
    expect(resolveSeatEntitlement('pro')).toEqual({ tier: 'Pro', maxSeats: 10 });
    expect(resolveSeatEntitlement('  PRO ')).toEqual({ tier: 'Pro', maxSeats: 10 });
    expect(resolveSeatEntitlement('free')).toEqual({ tier: 'Free', maxSeats: 1 });
    expect(resolveSeatEntitlement('starter')).toEqual({ tier: 'Starter', maxSeats: 1 });
    expect(resolveSeatEntitlement('enterprise')).toEqual({ tier: 'Enterprise', maxSeats: 50 });
  });

  it('unknown/missing plan safe-fails to Free/1 — never a Pro fallback', () => {
    for (const plan of [undefined, null, '', 'trial', 'guest', 'paid']) {
      expect(resolveSeatEntitlement(plan)).toEqual({ tier: 'Free', maxSeats: 1 });
    }
  });

  it('admin/master_admin get Enterprise/50 regardless of plan', () => {
    expect(resolveSeatEntitlement(undefined, 'admin')).toEqual({ tier: 'Enterprise', maxSeats: 50 });
    expect(resolveSeatEntitlement('free', 'MASTER_ADMIN')).toEqual({
      tier: 'Enterprise',
      maxSeats: 50,
    });
  });
});

describe('handleUserTeamRequest seat entitlement', () => {
  it('roster reply safe-fails to Free/1 when the session carries no plan', async () => {
    const fake = fakeSupabase();
    const res = await handleUserTeamRequest(
      new Request('https://edge.test/api/user/team'),
      ENV,
      { verify: async () => session(), fetchImpl: fake.fetchImpl }
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.maxSeats).toBe(1);
    expect(body.tier).toBe('Free');
    expect(body.source).toBe('supabase');
    expect(Array.isArray(body.members) && body.members.length).toBe(1); // owner only
  });

  it('roster reply honors plan=pro (10 seats, tier Pro)', async () => {
    const fake = fakeSupabase();
    const res = await handleUserTeamRequest(
      new Request('https://edge.test/api/user/team'),
      ENV,
      { verify: async () => session({ plan: 'pro' }), fetchImpl: fake.fetchImpl }
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.maxSeats).toBe(10);
    expect(body.tier).toBe('Pro');
  });

  it('roster reply maps admin role to Enterprise/50', async () => {
    const fake = fakeSupabase();
    const res = await handleUserTeamRequest(
      new Request('https://edge.test/api/user/team'),
      ENV,
      { verify: async () => session({ role: 'admin' }), fetchImpl: fake.fetchImpl }
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.maxSeats).toBe(50);
    expect(body.tier).toBe('Enterprise');
  });

  it('invite is blocked at the entitlement seat limit before any write (409)', async () => {
    const fake = fakeSupabase(); // Free = 1 seat → owner already fills it
    const res = await handleUserTeamRequest(
      new Request('https://edge.test/api/user/team', {
        method: 'POST',
        body: JSON.stringify({ email: 'new@example.com', role: 'Developer' }),
      }),
      ENV,
      { verify: async () => session(), fetchImpl: fake.fetchImpl }
    );
    expect(res.status).toBe(409);
    const body = (await res.json()) as { error?: string };
    expect(body.error).toContain('Seat limit reached (1 including you)');
    expect(fake.state.writes).toBe(0); // কোনো write হয়নি
  });

  it('invite succeeds within the plan seat limit and echoes plan seats', async () => {
    const fake = fakeSupabase();
    const res = await handleUserTeamRequest(
      new Request('https://edge.test/api/user/team', {
        method: 'POST',
        body: JSON.stringify({ email: 'new@example.com', role: 'Developer' }),
      }),
      ENV,
      { verify: async () => session({ plan: 'pro' }), fetchImpl: fake.fetchImpl }
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as Record<string, unknown>;
    expect(body.success).toBe(true);
    expect(body.maxSeats).toBe(10);
    expect(fake.state.writes).toBe(1);
    expect(Array.isArray(body.members) && body.members.length).toBe(2);
  });
});
