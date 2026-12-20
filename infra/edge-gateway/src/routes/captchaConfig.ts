import { Hono } from 'hono';
import { readEnv, type ApiEnv } from '../types';

/**
 * বাংলা মন্তব্য: সাইন-ইন ফর্মের জন্য পাবলিক Turnstile সাইট কী রুট (`GET /api/auth/captcha-config`)।
 * সিক্রেট কী সেট না থাকলে নিরাপদে `enabled: false` ফেরানো হয়।
 */
export function createCaptchaConfigRoutes(): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();

  routes.get('/api/auth/captcha-config', (c) => {
    const siteKey = readEnv(c, 'TURNSTILE_SITE_KEY') ?? '';
    const secretConfigured = Boolean(readEnv(c, 'TURNSTILE_SECRET_KEY'));
    const enabled = Boolean(siteKey) && secretConfigured;
    return c.json(
      {
        provider: 'turnstile',
        enabled,
        siteKey: enabled ? siteKey : '',
      },
      200,
      { 'Cache-Control': 'public, max-age=300' }
    );
  });

  routes.all('/api/auth/captcha-config', (c) =>
    c.json({ error: 'Method not allowed' }, 405, { Allow: 'GET, HEAD' })
  );

  return routes;
}
