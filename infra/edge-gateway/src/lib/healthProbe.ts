/**
 * বাংলা মন্তব্য (#2230 A13): প্রাইভেট এজ গেটওয়ের সব হেলথ/লেটেন্সি প্রোবের একক সহায়ক।
 * আগে তিনটি রুটে (control-plane, edge-utility, mcp-tower) আলাদা threshold (২২০০/২৫০০ ms) ছিল
 * এবং control-plane প্রোব বানানো CPU/মেমরি মেট্রিক (5%, 192 MB, 19%) দেখাত। এখন এক helper,
 * এক threshold। রিমোট সার্ভিসের CPU/মেমরি এজ থেকে মাপা যায় না — কলাররা তাই `null` দেয়
 * (mcp-tower রুট আগেই এটি সৎভাবে করত; পাবলিক ক্লায়েন্টও `— (remote)` দেখায়)।
 */
import { fetchWithTimeout } from './edgeRuntime';

export const HEALTH_PROBE_TIMEOUT_MS = 5000;
export const HEALTH_DEGRADED_LATENCY_MS = 2500;

export interface HealthProbeResult {
  /** রেসপন্স এসেছে কি না (নেটওয়ার্ক/টাইমআউট এররে false)। */
  reachable: boolean;
  ok: boolean;
  httpStatus: number;
  latencyMs: number;
  error?: string;
}

export async function probeHealthEndpoint(
  url: string,
  fetchImpl: typeof fetch = fetch
): Promise<HealthProbeResult> {
  const started = Date.now();
  try {
    const res = await fetchWithTimeout(
      url,
      { method: 'GET', headers: { Accept: 'application/json' } },
      HEALTH_PROBE_TIMEOUT_MS,
      fetchImpl
    );
    return {
      reachable: true,
      ok: res.ok,
      httpStatus: res.status,
      latencyMs: Date.now() - started,
    };
  } catch (err: unknown) {
    return {
      reachable: false,
      ok: false,
      httpStatus: 0,
      latencyMs: Date.now() - started,
      error: err instanceof Error ? err.message : 'Probe unreachable',
    };
  }
}
