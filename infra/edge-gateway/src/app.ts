import { createI18nRoutes } from './routes/i18n';
/**
 * বাংলা মন্তব্য: SupremeAI প্রাইভেট এজ গেটওয়ে অ্যাপ (`infra/edge-gateway/src/app.ts`)।
 * Batch 1–5 (Complete Private Edge Gateway): Health, Passkey, TOTP 2FA, Remote MCP Memory, Model Registry,
 * Infisical Vault, Admin Suite, Control Plane, MCP Tower, Pool Vault, Deep Research, ReAct Agent, User Team,
 * Credit Packages, Latency Probes, API Keys, Workspace Shell, Share, Feedback, Telemetry, এবং কোর ব্যাকএন্ডের
 * জন্য Same-Origin SSE/REST রিভার্স প্রক্সি (গেস্ট ট্রায়াল টোকেন মিন্টিং + প্রাইমারি ফেইলওভার + Turnstile + সেশন স্ট্যাম্পিং সহ)।
 */

import { Hono } from 'hono';
import {
  applyCorsHeaders,
  applySecurityHeaders,
  buildUpstreamForwardHeaders,
  enforceAuthCaptcha,
  isLoginSessionRoute,
  resolveActiveBackendOrigin,
  resolveFallbackBackendOrigin,
  stampLoginSession,
} from './lib/edgeRuntime';
import { createAdminAndVaultRoutes } from './routes/adminRoutes';
import { createAgentExecuteRoutes } from './routes/agentExecute';
import { createCaptchaConfigRoutes } from './routes/captchaConfig';
import { createControlPlaneRoutes } from './routes/controlPlane';
import { createEdgeUtilityRoutes } from './routes/edgeUtilityRoutes';
import { createFeedbackRoutes } from './routes/feedback';
import { createHealthRoutes } from './routes/health';
import { createHomeRelayRoutes } from './routes/homeRelay';
import { createMcpMemoryRoutes } from './routes/mcpMemory';
import { createMcpModelRegistryRoutes } from './routes/mcpModelRegistry';
import { createMcpTowerRoutes } from './routes/mcpTower';
import { createPasskeyRoutes } from './routes/passkey';
import { createPoolRoutes } from './routes/pool';
import { createResearchRoutes } from './routes/research';
import { createShareRoutes } from './routes/share';
import { createTelemetryRoutes } from './routes/telemetry';
import { createTotpRoutes } from './routes/totp';
import { createUserMemoriesRoutes } from './routes/userMemories';
import { createUserTeamRoutes } from './routes/userTeam';
import type { ApiDeps, ApiEnv } from './types';

function isGuestChatTarget(method: string, pathname: string): boolean {
  return (
    method === 'POST' &&
    (pathname === '/api/v1/stream/chat' || pathname === '/v1/chat/completions')
  );
}

export function createEdgeGatewayApp(deps: ApiDeps = {}): Hono<ApiEnv> {
  const fetchImpl = deps.fetch ?? fetch;
  const app = new Hono<ApiEnv>();

  // বাংলা মন্তব্য: গ্লোবাল CORS প্রিফ্লাইট এবং সমস্ত রেসপন্সে CORS ও সিকিউরিটি হেডার প্রয়োগ।
  app.use('*', async (c, next) => {
    const incomingUrl = new URL(c.req.url);
    const requestOrigin = c.req.header('Origin');

    if (c.req.method === 'OPTIONS') {
      const preflightHeaders = new Headers({ 'Access-Control-Max-Age': '86400' });
      applyCorsHeaders(preflightHeaders, requestOrigin, incomingUrl.origin, c.env);
      applySecurityHeaders(preflightHeaders);
      return new Response(null, { status: 204, headers: preflightHeaders });
    }

    await next();

    const mergedHeaders = new Headers(c.res.headers);
    applyCorsHeaders(mergedHeaders, requestOrigin, incomingUrl.origin, c.env);
    applySecurityHeaders(mergedHeaders);
    c.res = new Response(c.res.body, {
      status: c.res.status,
      statusText: c.res.statusText,
      headers: mergedHeaders,
    });
  });

  app.route('/', createI18nRoutes(deps));
  app.route('/', createHealthRoutes());
  app.route('/', createCaptchaConfigRoutes());
  app.route('/', createPasskeyRoutes(deps));
  app.route('/', createUserMemoriesRoutes(deps));
  app.route('/', createUserTeamRoutes(deps));
  app.route('/', createMcpMemoryRoutes(deps));
  app.route('/', createMcpModelRegistryRoutes(deps));
  app.route('/', createPoolRoutes(deps));
  app.route('/', createTotpRoutes(deps));
  app.route('/', createShareRoutes(deps));
  app.route('/', createFeedbackRoutes(deps));
  app.route('/', createTelemetryRoutes());
  app.route('/', createResearchRoutes(deps));
  app.route('/', createAgentExecuteRoutes(deps));
  app.route('/', createControlPlaneRoutes(deps));
  app.route('/', createMcpTowerRoutes(deps));
  app.route('/', createHomeRelayRoutes(deps));
  app.route('/', createEdgeUtilityRoutes(deps));
  app.route('/', createAdminAndVaultRoutes(deps));

  // বাংলা মন্তব্য: `/api/*` ও `/v1/*` ক্যাচ-অল প্রক্সি (গেস্ট ট্রায়াল টোকেন মিন্টিং, প্রাইমারি ফেইলওভার, ও আনবাফার্ড SSE স্ট্রিমসহ)।
  const proxyToCoreUpstream = async (request: Request, env: Record<string, unknown>) => {
    const incomingUrl = new URL(request.url);
    const upstreamOrigin = await resolveActiveBackendOrigin(env, 'api');
    const targetUrl = `${upstreamOrigin}${incomingUrl.pathname}${incomingUrl.search}`;
    const forwardedHeaders = buildUpstreamForwardHeaders(request, incomingUrl);

    const captchaRejection = await enforceAuthCaptcha(
      request,
      incomingUrl.pathname,
      env as Record<string, string | undefined>,
      forwardedHeaders,
      fetchImpl
    );
    if (captchaRejection) return captchaRejection;

    // Transparent guest trial token minting on cold chat calls
    const hasAuthHeader = Boolean(forwardedHeaders.get('authorization'));
    const hasApiKeyHeader = Boolean(
      forwardedHeaders.get('x-supremeai-key') || forwardedHeaders.get('x-api-key')
    );
    const cookieHeader = forwardedHeaders.get('cookie') || '';
    const hasGuestCookie = cookieHeader.includes('supremeai_guest');
    let mintedGuestSetCookie: string | null = null;

    if (
      isGuestChatTarget(request.method, incomingUrl.pathname) &&
      !hasAuthHeader &&
      !hasApiKeyHeader &&
      !hasGuestCookie
    ) {
      try {
        const guestHeaders = new Headers({
          Accept: 'application/json',
          'Content-Type': 'application/json',
        });
        for (const h of ['user-agent', 'x-forwarded-for', 'x-real-ip', 'cookie']) {
          const val = forwardedHeaders.get(h);
          if (val) guestHeaders.set(h, val);
        }
        const guestRes = await fetchImpl(`${upstreamOrigin}/api/v1/auth/guest`, {
          method: 'POST',
          headers: guestHeaders,
        });
        if (guestRes.ok) {
          mintedGuestSetCookie = guestRes.headers.get('set-cookie');
          const guestJson = (await guestRes.json().catch(() => null)) as {
            access_token?: string;
            token?: string;
          } | null;
          const guestToken = guestJson?.access_token || guestJson?.token;
          if (guestToken) {
            forwardedHeaders.set('Authorization', `Bearer ${guestToken}`);
            forwardedHeaders.set('X-SupremeAI-Key', guestToken);
          }
        }
      } catch (err) {
        console.debug('[edge-gateway] guest token probe failed:', err);
        // Proceed cleanly and let upstream decide
      }
    }

    const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
    try {
      const bufferedBody = hasBody && request.body ? await request.arrayBuffer() : undefined;
      const buildInit = (): RequestInit => ({
        method: request.method,
        headers: forwardedHeaders,
        body: bufferedBody,
        redirect: 'manual',
      });

      let upstreamRes = await fetchImpl(targetUrl, buildInit());

      const isCfChallenge =
        (upstreamRes.status === 403 || upstreamRes.status === 429) &&
        (upstreamRes.headers.get('cf-mitigated') === 'challenge' ||
          (upstreamRes.headers.get('content-type') || '').includes('text/html'));
      const isCoreRoute404 =
        upstreamRes.status === 404 &&
        (incomingUrl.pathname.startsWith('/api/v1/ecosystem') ||
          incomingUrl.pathname.startsWith('/api/v1/agents') ||
          incomingUrl.pathname.startsWith('/api/v1/memory') ||
          incomingUrl.pathname.startsWith('/api/v1/evolution') ||
          incomingUrl.pathname === '/api/v1/status' ||
          incomingUrl.pathname === '/api/v1/dashboard' ||
          incomingUrl.pathname === '/api/v1/health/live');

      if (
        !upstreamRes.ok &&
        ([502, 503, 504].includes(upstreamRes.status) || isCfChallenge || isCoreRoute404)
      ) {
        try {
          const fallbackOrigin = resolveFallbackBackendOrigin(upstreamOrigin);
          const fallbackTarget = `${fallbackOrigin}${incomingUrl.pathname}${incomingUrl.search}`;
          const fallbackRes = await fetchImpl(fallbackTarget, buildInit());
          if (
            fallbackRes.ok ||
            fallbackRes.status === 401 ||
            fallbackRes.status === 400 ||
            fallbackRes.status === 422
          ) {
            upstreamRes = fallbackRes;
          }
        } catch (err) {
          console.warn('[edge-gateway] upstream fallback failed:', err);
          // Retain original response
        }
      }

      const finalContentType = upstreamRes.headers.get('content-type') || '';
      const finalIsCfChallenge =
        (upstreamRes.status === 403 || upstreamRes.status === 429) &&
        (upstreamRes.headers.get('cf-mitigated') === 'challenge' ||
          finalContentType.includes('text/html'));
      if (finalIsCfChallenge) {
        return Response.json(
          {
            error: 'Upstream edge relay rate-limited by Cloudflare Bot Management.',
            code: 'CF_EDGE_CHALLENGE',
            retryDirectUpstream: true,
          },
          {
            status: 503,
            headers: {
              'Cache-Control': 'no-store',
              'X-SupremeAI-Edge-Challenge': '1',
            },
          }
        );
      }

      if (upstreamRes.ok && isLoginSessionRoute(request.method, incomingUrl.pathname)) {
        const stampPromise = stampLoginSession(env as Record<string, string | undefined>, request, upstreamRes.clone(), fetchImpl);
        if (deps.waitUntil) deps.waitUntil(stampPromise);
      }

      const resHeaders = new Headers(upstreamRes.headers);
      if (mintedGuestSetCookie && !resHeaders.has('set-cookie')) {
        resHeaders.set('set-cookie', mintedGuestSetCookie);
      }
      resHeaders.delete('content-encoding');
      resHeaders.delete('content-length');
      resHeaders.delete('transfer-encoding');
      resHeaders.delete('connection');
      resHeaders.delete('keep-alive');

      const location = resHeaders.get('location');
      if (location && location.startsWith(upstreamOrigin)) {
        resHeaders.set('location', location.slice(upstreamOrigin.length) || '/');
      }
      if ((resHeaders.get('content-type') || '').includes('text/event-stream')) {
        resHeaders.set('Cache-Control', 'no-cache, no-transform');
        resHeaders.set('X-Accel-Buffering', 'no');
      }
      if (
        upstreamRes.status === 404 &&
        !incomingUrl.pathname.startsWith('/api/v1/') &&
        !incomingUrl.pathname.startsWith('/v1/')
      ) {
        resHeaders.set('X-Edge-Gateway-Unmatched', '1');
      }

      return new Response(upstreamRes.body, {
        status: upstreamRes.status,
        statusText: upstreamRes.statusText,
        headers: resHeaders,
      });
    } catch {
      return Response.json(
        {
          error: 'Upstream core gateway unreachable',
          code: 'UPSTREAM_UNREACHABLE',
        },
        {
          status: 502,
          headers: { 'Cache-Control': 'no-store' },
        }
      );
    }
  };

  app.all('/api/*', (c) => proxyToCoreUpstream(c.req.raw, c.env ?? {}));
  app.all('/v1/*', (c) => proxyToCoreUpstream(c.req.raw, c.env ?? {}));

  return app;
}
