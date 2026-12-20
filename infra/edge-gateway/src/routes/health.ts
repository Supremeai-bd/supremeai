import { Hono } from 'hono';
import { readEnv, type ApiEnv } from '../types';

/**
 * বাংলা মন্তব্য: প্রাইভেট এজ গেটওয়ে লাইভনেস হেলথ রুট (`GET /api/health`)।
 * কোনো গোপন কী প্রকাশ না করে ক্যানোনিকাল স্ট্যাটাস ও রিপো মেটাডেটা ফেরত দেয়।
 */
export function createHealthRoutes(): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();

  routes.get('/api/health', (c) => {
    const appVersion = readEnv(c, 'SUPREMEAI_APP_VERSION') ?? '2.5.4';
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
