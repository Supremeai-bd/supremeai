/**
 * বাংলা মন্তব্য (#3309): `/v1/*` (sans-`/api`) চুক্তি-পৃষ্ঠের স্থায়ী ক্যাচ-অল সেম-অরিজিন
 * রিভার্স প্রক্সি।
 *
 * রুট-কজ: এতদিন `functions/v1/`-এ শুধু `chat/completions.ts` ছিল — এর বাইরের প্রতিটি `/v1/*`
 * পাথ (যেমন `/v1/models`, `/v1/embeddings`) Cloudflare Pages SPA ফলব্যাকে পড়ে HTTP 200 +
 * `text/html` SPA index-শেল ফেরত দিত; OpenAI-SDK parity ভাঙা (#3309)।
 *
 * এই ক্যাচ-অল `functions/api/[[path]].ts`-এর প্রমাণিত প্রক্সি-ম্যাট্রিক্স মিরর করে:
 * প্রথমে এজ-গেটওয়ে, unmatched-404/5xx/CF-চ্যালেঞ্জে কোর ও ফলব্যাক অরিজিন — সব ক্ষেত্রেই
 * ক্লায়েন্ট কাঠামোবদ্ধ JSON পায়, SPA HTML কখনোই নয়। স্পষ্ট ফাইল (`v1/chat/completions.ts`,
 * `v1/models.ts`) Pages রাউটিং-এ এই ক্যাচ-অলের চেয়ে আগে ম্যাচ হয়, তাই ওদের আচরণ
 * অপরিবর্তিত। Upstream auth (401/403) গেট অক্ষত — এজ নিজে কোনো ক্রেডেনশিয়াল ইনজেক্ট বা
 * প্রত্যাখ্যান-সিদ্ধান্ত নেয় না (`api/[[path]].ts` চুক্তির মতোই); Turnstile/guest-mint/
 * login-session-stamp ব্যতিক্রমগুলি `/api`-অথ-পৃষ্ঠ-নির্দিষ্ট, তাই এখানে নেই।
 */
import {
  FALLBACK_UPSTREAM_ORIGIN,
  applyCorsHeaders,
  buildUpstreamForwardHeaders,
  handleCorsPreflight,
  resolveEdgeGatewayOrigin,
} from '../_lib/edgeHelpers';
import { resolveActiveBackendOrigin } from '../_lib/edge/http';

interface PagesContext {
  request: Request;
  env?: Record<string, string | undefined>;
}

export async function onRequest(context: PagesContext): Promise<Response> {
  const { request, env = {} } = context;
  const incomingUrl = new URL(request.url);
  const requestOrigin = request.headers.get('Origin');

  if (request.method === 'OPTIONS') return handleCorsPreflight(request, env);

  const edgeGatewayOrigin = resolveEdgeGatewayOrigin(env);
  const coreOrigin = await resolveActiveBackendOrigin(env, 'api');
  const upstreamOrigin = edgeGatewayOrigin || coreOrigin;
  const targetUrl = `${upstreamOrigin}${incomingUrl.pathname}${incomingUrl.search}`;
  const forwardedHeaders = buildUpstreamForwardHeaders(request, incomingUrl);
  const hasBody = request.method !== 'GET' && request.method !== 'HEAD';

  try {
    const bufferedBody = hasBody && request.body ? await request.arrayBuffer() : undefined;
    const buildInit = (): RequestInit => ({
      method: request.method,
      headers: forwardedHeaders,
      body: bufferedBody,
      redirect: 'manual',
    });
    let upstreamResponse = await fetch(targetUrl, buildInit());

    // বাংলা মন্তব্য: এজ-গেটওয়ে রুট চিনতে না পারলে (X-Edge-Gateway-Unmatched) কোর ব্যাকএন্ডে রিট্রাইট
    if (
      edgeGatewayOrigin &&
      upstreamResponse.status === 404 &&
      upstreamResponse.headers.get('X-Edge-Gateway-Unmatched') === '1'
    ) {
      upstreamResponse = await fetch(
        `${coreOrigin}${incomingUrl.pathname}${incomingUrl.search}`,
        buildInit()
      );
    }

    const isCfChallenge =
      (upstreamResponse.status === 403 || upstreamResponse.status === 429) &&
      (upstreamResponse.headers.get('cf-mitigated') === 'challenge' ||
        (upstreamResponse.headers.get('content-type') || '').includes('text/html'));
    const isUpstream5xx =
      upstreamResponse.status === 502 ||
      upstreamResponse.status === 503 ||
      upstreamResponse.status === 504;

    // বাংলা মন্তব্য: প্রাইমারি 5xx/CF-চ্যালেঞ্জ হলে প্রথমে কনফিগার করা SUPREMEAI_BACKUP_CORE_URL
    // (বা SUPREMEAI_SECONDARY_BACKEND_URL)-এ, পরে FALLBACK_UPSTREAM_ORIGIN-এ ফেইলওভার —
    // api/[[path]].ts চুক্তির সমতুল্য চেইন
    if (!upstreamResponse.ok && (isUpstream5xx || isCfChallenge)) {
      const configuredBackup = (
        env.SUPREMEAI_BACKUP_CORE_URL ||
        env.SUPREMEAI_SECONDARY_BACKEND_URL ||
        ''
      )
        .trim()
        .replace(/\/+$/, '');
      const fallbackOrigins = [configuredBackup, FALLBACK_UPSTREAM_ORIGIN].filter(
        (origin, idx, arr) => Boolean(origin) && arr.indexOf(origin) === idx
      );
      for (const fallbackOrigin of fallbackOrigins) {
        try {
          const fallbackRes = await fetch(
            `${fallbackOrigin}${incomingUrl.pathname}${incomingUrl.search}`,
            buildInit()
          );
          if (
            fallbackRes.ok ||
            fallbackRes.status === 401 ||
            fallbackRes.status === 400 ||
            fallbackRes.status === 422
          ) {
            upstreamResponse = fallbackRes;
            break;
          }
        } catch (err: unknown) {
          console.warn(
            '[edge:v1-proxy] Fallback upstream fetch failed:',
            err instanceof Error ? err.message : String(err)
          );
        }
      }
    }

    // বাংলা মন্তব্য: CF বট-চ্যালেঞ্জের কাঁচা HTML কখনো ক্লায়েন্টে যাবে না — কাঠামোবদ্ধ JSON (503)
    const finalContentType = upstreamResponse.headers.get('content-type') || '';
    const finalIsCfChallenge =
      (upstreamResponse.status === 403 || upstreamResponse.status === 429) &&
      (upstreamResponse.headers.get('cf-mitigated') === 'challenge' ||
        finalContentType.includes('text/html'));
    if (finalIsCfChallenge) {
      const challengeHeaders = new Headers({
        'Content-Type': 'application/json; charset=utf-8',
        'X-SupremeAI-Edge-Challenge': '1',
      });
      applyCorsHeaders(challengeHeaders, requestOrigin, incomingUrl.origin, env);
      return new Response(
        JSON.stringify({
          error: 'Upstream edge relay rate-limited by Cloudflare Bot Management.',
          code: 'CF_EDGE_CHALLENGE',
          retryDirectUpstream: true,
        }),
        { status: 503, headers: challengeHeaders }
      );
    }

    const responseHeaders = new Headers(upstreamResponse.headers);
    for (const h of [
      'content-encoding',
      'content-length',
      'transfer-encoding',
      'connection',
      'keep-alive',
    ]) {
      responseHeaders.delete(h);
    }

    // বাংলা মন্তব্য: রিডাইরেক্ট সেম-অরিজিন রাখা হয় — কাঁচা ব্যাকএন্ড URL বাইরে ফাঁস নয়
    const location = responseHeaders.get('location');
    if (location) {
      const upstreamOrigins = Array.from(
        new Set([upstreamOrigin, coreOrigin, FALLBACK_UPSTREAM_ORIGIN])
      );
      const matchedOrigin = upstreamOrigins.find(
        (origin) =>
          location === origin ||
          location.startsWith(`${origin}/`) ||
          location.startsWith(`${origin}?`) ||
          location.startsWith(`${origin}#`)
      );
      if (matchedOrigin) {
        responseHeaders.set('location', location.slice(matchedOrigin.length) || '/');
      }
    }

    applyCorsHeaders(responseHeaders, requestOrigin, incomingUrl.origin, env);

    // বাংলা মন্তব্য: SSE স্ট্রিম বাফার ছাড়া প্যাসথ্রু
    const contentType = responseHeaders.get('content-type') || '';
    if (contentType.includes('text/event-stream')) {
      responseHeaders.set('Cache-Control', 'no-cache, no-transform');
      responseHeaders.set('X-Accel-Buffering', 'no');
    }

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  } catch (err: unknown) {
    const errorHeaders = new Headers({ 'Content-Type': 'application/json' });
    applyCorsHeaders(errorHeaders, requestOrigin, incomingUrl.origin, env);
    return new Response(
      JSON.stringify({
        error: 'Upstream v1 gateway unreachable via same-origin proxy.',
        detail: err instanceof Error ? err.message : 'Proxy fetch error',
      }),
      { status: 502, headers: errorHeaders }
    );
  }
}
