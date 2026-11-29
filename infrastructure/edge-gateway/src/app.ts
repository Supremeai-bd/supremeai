/**
 * বাংলা মন্তব্য: SupremeAI প্রাইভেট এজ গেটওয়ে অ্যাপ (`infrastructure/edge-gateway/src/app.ts`)।
 * Batch 1–4 (Complete Private Edge Gateway): Health, Passkey, TOTP 2FA, Remote MCP Memory, Model Registry, Infisical Vault, Admin Suite, Control Plane, MCP Tower, Pool Vault, Deep Research, ReAct Agent, Share, Feedback, Telemetry, এবং
 * কোর ব্যাকএন্ডের জন্য Same-Origin SSE/REST রিভার্স প্রক্সি (Turnstile + লগইন সেশন স্ট্যাম্পিং সহ)।
 */

import { Hono } from 'hono';
import {
  applyCorsHeaders,
  applySecurityHeaders,
  buildUpstreamForwardHeaders,
  enforceAuthCaptcha,
  isLoginSessionRoute,
  resolveUpstreamOrigin,
  stampLoginSession,
} from './lib/edgeRuntime';
import { createCaptchaConfigRoutes } from './routes/captchaConfig';
import { createHealthRoutes } from './routes/health';
import { createMcpMemoryRoutes } from './routes/mcpMemory';
import { createMcpModelRegistryRoutes } from './routes/mcpModelRegistry';
import { createPasskeyRoutes } from './routes/passkey';
import { createAdminAndVaultRoutes } from './routes/adminRoutes';
import { createAgentExecuteRoutes } from './routes/agentExecute';
import { createControlPlaneRoutes } from './routes/controlPlane';
import { createMcpTowerRoutes } from './routes/mcpTower';
import { createFeedbackRoutes } from './routes/feedback';
import { createResearchRoutes } from './routes/research';
import { createShareRoutes } from './routes/share';
import { createTelemetryRoutes } from './routes/telemetry';
import { createTotpRoutes } from './routes/totp';
import { createPoolRoutes } from './routes/pool';
import { createUserMemoriesRoutes } from './routes/userMemories';
import type { ApiDeps, ApiEnv } from './types';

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

  app.route('/', createHealthRoutes());
  app.route('/', createCaptchaConfigRoutes());
  app.route('/', createPasskeyRoutes(deps));
  app.route('/', createUserMemoriesRoutes(deps));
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
  app.route('/', createAdminAndVaultRoutes(deps));

  // বাংলা মন্তব্য: এখনো এজ-এ মাইগ্রেট না হওয়া `/api/*` রুটগুলো আনবাফার্ড SSE স্ট্রিমসহ কোর ব্যাকএন্ডে প্রক্সি করা।
  app.all('/api/*', async (c) => {
    const request = c.req.raw;
    const env = c.env ?? {};
    const incomingUrl = new URL(request.url);
    const upstreamOrigin = resolveUpstreamOrigin(env);
    const targetUrl = `${upstreamOrigin}${incomingUrl.pathname}${incomingUrl.search}`;
    const forwardedHeaders = buildUpstreamForwardHeaders(request, incomingUrl);

    const captchaRejection = await enforceAuthCaptcha(
      request,
      incomingUrl.pathname,
      env,
      forwardedHeaders,
      fetchImpl
    );
    if (captchaRejection) return captchaRejection;

    const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
    try {
      const upstreamRes = await fetchImpl(targetUrl, {
        method: request.method,
        headers: forwardedHeaders,
        body: hasBody ? request.body : undefined,
        redirect: 'manual',
      });

      if (upstreamRes.ok && isLoginSessionRoute(request.method, incomingUrl.pathname)) {
        const stampPromise = stampLoginSession(env, request, upstreamRes.clone(), fetchImpl);
        if (deps.waitUntil) deps.waitUntil(stampPromise);
      }

      const resHeaders = new Headers(upstreamRes.headers);
      resHeaders.delete('content-encoding');
      resHeaders.delete('content-length');
      return new Response(upstreamRes.body, {
        status: upstreamRes.status,
        statusText: upstreamRes.statusText,
        headers: resHeaders,
      });
    } catch {
      return c.json(
        {
          error: 'Upstream core gateway unreachable',
          code: 'UPSTREAM_UNREACHABLE',
        },
        502,
        { 'Cache-Control': 'no-store' }
      );
    }
  });

  return app;
}
