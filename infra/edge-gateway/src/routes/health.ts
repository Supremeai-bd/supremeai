import { Hono } from 'hono';
import { readEnv, type ApiEnv } from '../types';

export interface BrowserLiveHealth {
  status: 'ok' | 'degraded' | 'not-configured';
  checklist: string;
  missing: string[];
}

/**
 * বাংলা মন্তব্য (#2695 G2 Admin Gap): browser-live সার্ভিং হপ-এর কনফিগ ও
 * রিচেবিলিটি সারসংক্ষেপ — কোনো গোপন মান প্রকাশ না করে শুধু উপস্থিতি যাচাই করে।
 */
export function evaluateBrowserLiveHealth(
  reader: (key: string) => string | undefined
): BrowserLiveHealth {
  const hasCoreUrl = Boolean(reader('SUPREMEAI_CORE_URL') || reader('SUPREMEAI_BACKEND_URL'));
  const hasWsUrl = Boolean(reader('BROWSER_LIVE_WS_URL'));
  const hasMasterKey = Boolean(reader('SUPREMEAI_MASTER_KEY'));
  const hasAllowedOrigins = Boolean(reader('BROWSER_LIVE_ALLOWED_ORIGINS'));

  const missing: string[] = [];
  if (!hasCoreUrl) missing.push('SUPREMEAI_CORE_URL');
  if (!hasWsUrl) missing.push('BROWSER_LIVE_WS_URL');
  if (!hasMasterKey) missing.push('SUPREMEAI_MASTER_KEY');
  if (!hasAllowedOrigins) missing.push('BROWSER_LIVE_ALLOWED_ORIGINS');

  const status: BrowserLiveHealth['status'] =
    missing.length === 0 ? 'ok' : missing.length === 4 ? 'not-configured' : 'degraded';

  const checklist = [
    `core_url=${hasCoreUrl ? 'set' : 'missing'}`,
    `ws_url=${hasWsUrl ? 'set' : 'missing'}`,
    `master_key=${hasMasterKey ? 'set' : 'missing'}`,
    `allowed_origins=${hasAllowedOrigins ? 'set' : 'missing'}`,
  ].join(' ');

  return { status, checklist, missing };
}

/**
 * বাংলা মন্তব্য: প্রাইভেট এজ গেটওয়ে লাইভনেস হেলথ রুট (`GET /api/health`)।
 * কোনো গোপন কী প্রকাশ না করে ক্যানোনিকাল স্ট্যাটাস ও রিপো মেটাডেটা ফেরত দেয়।
 */
export function createHealthRoutes(): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();

  routes.get('/api/health', (c) => {
    const appVersion = readEnv(c, 'SUPREMEAI_APP_VERSION') ?? '2.5.4';
    const browserLive = evaluateBrowserLiveHealth((key) => readEnv(c, key));
    return c.json(
      {
        status: 'healthy',
        app: 'SupremeAI Edge Gateway',
        organization: 'Supremeai-bd',
        version: appVersion.startsWith('v') ? appVersion : `v${appVersion}`,
        repositories: {
          primary: 'https://github.com/Supremeai-bd/supremeai',
          studio: 'https://github.com/Supremeai-bd/supremeai-public',
        },
        providerReadiness: readEnv(c, 'GEMINI_API_KEY') ? 'ready' : 'relay-only',
        browserLive,
      },
      200,
      { 'Cache-Control': 'no-store' }
    );
  });

  routes.all('/api/health', (c) =>
    c.json({ error: 'Method not allowed' }, 405, {
      Allow: 'GET, HEAD',
      'Cache-Control': 'no-store',
    })
  );

  return routes;
}
