/**
 * বাংলা মন্তব্য (#2230 A13): একক হেলথ-প্রোব helper-এর চুক্তি — reachable/ok/httpStatus/latencyMs,
 * একক timeout, এবং নেটওয়ার্ক এররে সৎ "unreachable" (আগে তিন রুটে আলাদা threshold ছিল)।
 */
import { describe, expect, it, vi } from 'vitest';
import {
  HEALTH_DEGRADED_LATENCY_MS,
  HEALTH_PROBE_TIMEOUT_MS,
  probeHealthEndpoint,
} from './healthProbe';

describe('probeHealthEndpoint (#2230 A13)', () => {
  it('GET + Accept JSON পাঠায় এবং ২xx-কে ok হিসেবে ফেরত দেয়', async () => {
    const fetchImpl = vi.fn(async () => new Response('{}', { status: 200 }));
    const result = await probeHealthEndpoint(
      'https://api.example.test/health',
      fetchImpl as unknown as typeof fetch
    );
    expect(result).toMatchObject({ reachable: true, ok: true, httpStatus: 200 });
    expect(result.error).toBeUndefined();
    expect(result.latencyMs).toBeGreaterThanOrEqual(0);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('https://api.example.test/health');
    expect(init.method).toBe('GET');
    expect(new Headers(init.headers).get('accept')).toBe('application/json');
  });

  it('নন-২xx রেসপন্স reachable কিন্তু ok নয়', async () => {
    const fetchImpl = vi.fn(async () => new Response('nope', { status: 503 }));
    const result = await probeHealthEndpoint(
      'https://api.example.test/health',
      fetchImpl as unknown as typeof fetch
    );
    expect(result).toMatchObject({ reachable: true, ok: false, httpStatus: 503 });
    expect(result.error).toBeUndefined();
  });

  it('নেটওয়ার্ক এররে unreachable (httpStatus 0) এবং কারণসহ', async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError('network disabled in unit test');
    });
    const result = await probeHealthEndpoint(
      'https://api.example.test/health',
      fetchImpl as unknown as typeof fetch
    );
    expect(result).toMatchObject({
      reachable: false,
      ok: false,
      httpStatus: 0,
      error: 'network disabled in unit test',
    });
  });

  it('টাইমআউটে abort হয় (HEALTH_PROBE_TIMEOUT_MS)', async () => {
    vi.useFakeTimers();
    try {
      const fetchImpl = vi.fn(
        (_url: string, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener('abort', () =>
              reject(new DOMException('The operation was aborted.', 'AbortError'))
            );
          })
      );
      const pending = probeHealthEndpoint(
        'https://slow.example.test/health',
        fetchImpl as unknown as typeof fetch
      );
      await vi.advanceTimersByTimeAsync(HEALTH_PROBE_TIMEOUT_MS + 1);
      const result = await pending;
      expect(result).toMatchObject({ reachable: false, ok: false, httpStatus: 0 });
    } finally {
      vi.useRealTimers();
    }
  });

  it('একক threshold ও timeout কনস্ট্যান্ট', () => {
    expect(HEALTH_DEGRADED_LATENCY_MS).toBe(2500);
    expect(HEALTH_PROBE_TIMEOUT_MS).toBe(5000);
  });
});
