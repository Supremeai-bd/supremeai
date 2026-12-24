import { describe, expect, it } from 'vitest';
import { createHealthRoutes, evaluateBrowserLiveHealth } from './health';

describe('evaluateBrowserLiveHealth (#2695 G2 admin gap)', () => {
  it('returns not-configured when no browser-live env vars are set', () => {
    const res = evaluateBrowserLiveHealth(() => undefined);
    expect(res.status).toBe('not-configured');
    expect(res.missing).toEqual([
      'SUPREMEAI_CORE_URL',
      'BROWSER_LIVE_WS_URL',
      'SUPREMEAI_MASTER_KEY',
      'BROWSER_LIVE_ALLOWED_ORIGINS',
    ]);
    expect(res.checklist).toBe(
      'core_url=missing ws_url=missing master_key=missing allowed_origins=missing'
    );
  });

  it('returns degraded when only a subset of browser-live env vars are set', () => {
    const map: Record<string, string> = {
      SUPREMEAI_BACKEND_URL: 'https://core.example.com',
      BROWSER_LIVE_WS_URL: 'wss://core.example.com/ws/browser-live',
    };
    const res = evaluateBrowserLiveHealth((k) => map[k]);
    expect(res.status).toBe('degraded');
    expect(res.missing).toEqual(['SUPREMEAI_MASTER_KEY', 'BROWSER_LIVE_ALLOWED_ORIGINS']);
    expect(res.checklist).toBe(
      'core_url=set ws_url=set master_key=missing allowed_origins=missing'
    );
  });

  it('returns ok when all 4 browser-live env vars are configured', () => {
    const map: Record<string, string> = {
      SUPREMEAI_CORE_URL: 'https://core.example.com',
      BROWSER_LIVE_WS_URL: 'wss://core.example.com/ws/browser-live',
      SUPREMEAI_MASTER_KEY: 'super-secret-value',
      BROWSER_LIVE_ALLOWED_ORIGINS: 'https://supremeai-studio.pages.dev',
    };
    const res = evaluateBrowserLiveHealth((k) => map[k]);
    expect(res.status).toBe('ok');
    expect(res.missing).toEqual([]);
    expect(res.checklist).toBe('core_url=set ws_url=set master_key=set allowed_origins=set');
    expect(JSON.stringify(res)).not.toContain('super-secret-value');
  });
});

describe('GET /api/health browserLive payload', () => {
  it('surfaces browserLive status and checklist without leaking secrets', async () => {
    const app = createHealthRoutes();
    const res = await app.request(
      '/api/health',
      { method: 'GET' },
      {
        SUPREMEAI_CORE_URL: 'https://core.example.com',
        BROWSER_LIVE_WS_URL: 'wss://core.example.com/ws/browser-live',
        SUPREMEAI_MASTER_KEY: 'do-not-leak',
        BROWSER_LIVE_ALLOWED_ORIGINS: 'https://supremeai-studio.pages.dev',
      } as never
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as { browserLive: { status: string; checklist: string; missing: string[] } };
    expect(body.browserLive.status).toBe('ok');
    expect(body.browserLive.missing).toEqual([]);
    expect(JSON.stringify(body)).not.toContain('do-not-leak');
  });
});
