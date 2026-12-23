/**
 * বাংলা (#2700 N5): rate limiter-এর দুই-স্তরের আচরণ — লোকাল L1 fallback,
 * KV (SUPREMEAI_KV) দিয়ে cross-isolate কাউন্ট, KV ব্যর্থ হলেও limit অক্ষত।
 */
import { beforeEach, describe, expect, it } from 'vitest';
import {
  AGENT_RATE_LIMIT_WINDOW_MS,
  checkAgentExecutionRateLimit,
  resetAgentExecutionRateLimits,
  type RateLimitKvLike,
} from './agentRateLimit';
import { AGENT_TOOL_LIMITS } from './agentToolContracts';

function makeMemoryKv(): RateLimitKvLike & { store: Map<string, string> } {
  const store = new Map<string, string>();
  return {
    store,
    async get(key: string) {
      return store.get(key) ?? null;
    },
    async put(key: string, value: string) {
      store.set(key, value);
    },
  };
}

const LIMIT = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
const T0 = 1_700_000_000_000;

beforeEach(() => {
  resetAgentExecutionRateLimits();
});

describe('agent rate limit — local L1 (no KV)', () => {
  it('allows LIMIT executions then denies with Retry-After', async () => {
    for (let i = 0; i < LIMIT; i++) {
      const d = await checkAgentExecutionRateLimit('user-a', T0 + i);
      expect(d.allowed, `hit ${i}`).toBe(true);
    }
    const denied = await checkAgentExecutionRateLimit('user-a', T0 + LIMIT);
    expect(denied.allowed).toBe(false);
    expect(denied.remaining).toBe(0);
    expect(denied.retryAfterSeconds).toBeGreaterThan(0);
  });

  it('window slide re-opens the budget', async () => {
    for (let i = 0; i < LIMIT; i++) {
      await checkAgentExecutionRateLimit('user-b', T0 + i);
    }
    expect((await checkAgentExecutionRateLimit('user-b', T0 + LIMIT)).allowed).toBe(false);
    const later = T0 + AGENT_RATE_LIMIT_WINDOW_MS + 1;
    expect((await checkAgentExecutionRateLimit('user-b', later)).allowed).toBe(true);
  });

  it('identities are isolated buckets', async () => {
    for (let i = 0; i < LIMIT; i++) {
      await checkAgentExecutionRateLimit('user-x', T0 + i);
    }
    expect((await checkAgentExecutionRateLimit('user-x', T0 + LIMIT)).allowed).toBe(false);
    expect((await checkAgentExecutionRateLimit('user-y', T0 + LIMIT)).allowed).toBe(true);
  });
});

describe('#2700 N5 — KV-backed cross-isolate counting', () => {
  it('counts survive a local reset (simulated isolate switch) when KV is present', async () => {
    const kv = makeMemoryKv();
    const half = Math.ceil(LIMIT / 2);
    for (let i = 0; i < half; i++) {
      expect((await checkAgentExecutionRateLimit('user-k', T0 + i, kv)).allowed).toBe(true);
    }
    // নতুন isolate: লোকাল Map খালি, কিন্তু KV থেকে হিট ফিরে আসে।
    resetAgentExecutionRateLimits();
    for (let i = half; i < LIMIT; i++) {
      const d = await checkAgentExecutionRateLimit('user-k', T0 + i, kv);
      expect(d.allowed, `cross-isolate hit ${i}`).toBe(true);
      expect(d.remaining).toBe(LIMIT - (i + 1));
    }
    resetAgentExecutionRateLimits();
    const denied = await checkAgentExecutionRateLimit('user-k', T0 + LIMIT, kv);
    expect(denied.allowed).toBe(false);
  });

  it('KV failure (get/put throw) falls back to local limit without throwing', async () => {
    const brokenKv: RateLimitKvLike = {
      async get() {
        throw new Error('kv down');
      },
      async put() {
        throw new Error('kv down');
      },
    };
    for (let i = 0; i < LIMIT; i++) {
      const d = await checkAgentExecutionRateLimit('user-f', T0 + i, brokenKv);
      expect(d.allowed, `local-only hit ${i}`).toBe(true);
    }
    const denied = await checkAgentExecutionRateLimit('user-f', T0 + LIMIT, brokenKv);
    expect(denied.allowed).toBe(false);
  });

  it('KV get returning garbage JSON degrades to local, not a crash', async () => {
    const garbageKv: RateLimitKvLike = {
      async get() {
        return '{not-json';
      },
      async put() {
        /* ignore */
      },
    };
    const d = await checkAgentExecutionRateLimit('user-g', T0, garbageKv);
    expect(d.allowed).toBe(true);
  });

  it('writes carry an expirationTtl so KV keys self-prune', async () => {
    const seen: Array<{ key: string; options?: { expirationTtl?: number } }> = [];
    const spyKv: RateLimitKvLike = {
      async get() {
        return null;
      },
      async put(key, _value, options) {
        seen.push({ key, options });
      },
    };
    await checkAgentExecutionRateLimit('user-t', T0, spyKv);
    expect(seen).toHaveLength(1);
    expect(seen[0]?.key).toBe('agent-exec-rate:user-t');
    expect(seen[0]?.options?.expirationTtl).toBeGreaterThan(AGENT_RATE_LIMIT_WINDOW_MS / 1000);
  });
});
