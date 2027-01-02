/**
 * বাংলা মন্তব্য (#3309): `/v1/models` (OpenAI-compatible মডেল-লিস্ট এজ প্রক্সি — SDK/IDE/VSIX
 * ক্লায়েন্টের `client.models.list()`)। গেটওয়ে core-contract-এ `GET /v1/models` একটি
 * CORE_CONTRACT_ROUTES সদস্য (supremeai#3259 মার্জকৃত dual-app guard), অথচ Pages Functions
 * পৃষ্ঠে ছিল কেবল `v1/chat/completions.ts` — বাকি সব `/v1/*` পাথ SPA-র HTML-shell
 * (HTTP 200, text/html) ফেরত দিচ্ছিল। এই ফাইল স্ট্যান্ডঅলোন চেইন-শ্রেণিতে (chat/completions.ts
 * এর মতোই) শুধু GET-কে গেটওয়েতে ফরওয়ার্ড করে:
 * ১) কলারের নিজস্ব Bearer / X-SupremeAI-Key / সেশন-কুকি বাধ্যতামূলক (#377 চুক্তি — সার্ভারের
 *    মাস্টার-কি কখনোই এখানে যোগ বা ফাঁস হয় না; ফাংশন কেবল কলারের টোকেন হুবহু ফরওয়ার্ড করে);
 * ২) ব্রাউজার ক্রস-অরিজিন কলে কঠোর CORS allowlist (`403`);
 * ৩) গেটওয়ের সৎ 401/403/429 হুবহু passthrough; নেটওয়ার্ক ব্যর্থতায় সৎ `502` — বানানো মডেল-তালিকা কখনো নয়।
 * রেট-লিমিট এখানে দেওয়া হয়নি: এটি সস্তা read; upstream গেটওয়ে নিজস্ব লিমিট প্রয়োগ করে।
 * সম্পূর্ণ `/v1/*` catch-all (`[[path]].ts`) এই স্কোপে নয় — owner-সিদ্ধান্তে পৃথক প্রস্তাব হবে।
 */
import {
  applyCorsHeaders,
  handleCorsPreflight,
  isAllowedEdgeOrigin,
  jsonEdgeResponse,
  resolveEdgeGatewayOrigin,
  resolveUpstreamOrigin,
  type PagesContext,
} from '../../_lib/edgeHelpers';

const PLACEHOLDER_KEYS = new Set(['guest', 'demo', 'public-guest', 'anonymous', 'null', 'undefined']);

// বাংলা মন্তব্য: chat/completions.ts-এর হুবহু চুক্তি — প্লেসহোল্ডার ("guest", "demo") প্রত্যাখ্যান
// করে কেবল কলারের প্রকৃত টোকেন বা সেশন কুকি গ্রহণ করে; সার্ভার-মালিকানাধীন কোনো কি এখানে আসে না।
function extractCallerAuthHeaders(request: Request): Record<string, string> | null {
  const rawAuth = (request.headers.get('Authorization') || '').trim();
  const bearer = rawAuth.toLowerCase().startsWith('bearer ') ? rawAuth.slice(7).trim() : '';
  const apiKey = (
    request.headers.get('X-SupremeAI-Key') ||
    request.headers.get('X-API-Key') ||
    ''
  ).trim();
  const cookie = (request.headers.get('Cookie') || '').trim();

  const cleanBearer =
    bearer && !PLACEHOLDER_KEYS.has(bearer.toLowerCase()) && bearer.length <= 2048 ? bearer : '';
  const cleanKey =
    apiKey && !PLACEHOLDER_KEYS.has(apiKey.toLowerCase()) && apiKey.length <= 2048 ? apiKey : '';

  if (!cleanBearer && !cleanKey && !cookie) {
    return null;
  }

  const headers: Record<string, string> = {
    Accept: 'application/json',
  };
  if (cleanBearer) {
    headers['Authorization'] = `Bearer ${cleanBearer}`;
  } else if (cleanKey) {
    headers['Authorization'] = `Bearer ${cleanKey}`;
  }
  if (cleanKey) {
    headers['X-SupremeAI-Key'] = cleanKey;
  }
  if (cookie) {
    headers['Cookie'] = cookie;
  }
  return headers;
}

export async function onRequest(
  context: PagesContext,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  const request = context.request;
  const env = context.env || {};
  const incomingUrl = new URL(request.url);
  const requestOrigin = request.headers.get('Origin');

  // বাংলা মন্তব্য: GET/OPTIONS-ই একমাত্র অনুমোদিত মেথড — POST/PUT এখানে 405
  if (request.method === 'OPTIONS') {
    return handleCorsPreflight(request, env);
  }
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return jsonEdgeResponse(
      { error: { message: 'Method not allowed. Use GET.', type: 'invalid_request_error' } },
      405,
      request,
      undefined,
      env
    );
  }

  // বাংলা মন্তব্য: অবিশ্বস্ত থার্ড-পার্টি অরিজিন থেকে ব্রাউজার কল hard-block (chat চুক্তির মতোই)
  if (requestOrigin && !isAllowedEdgeOrigin(requestOrigin, incomingUrl.origin, env)) {
    return jsonEdgeResponse(
      {
        error: {
          message: 'Origin is not permitted for /v1/models.',
          type: 'permission_error',
          code: 'forbidden_origin',
        },
      },
      403,
      request,
      undefined,
      env
    );
  }

  const callerHeaders = extractCallerAuthHeaders(request);
  if (!callerHeaders) {
    return jsonEdgeResponse(
      {
        error: {
          message: 'Authentication required. Provide a valid Bearer token or X-SupremeAI-Key header.',
          type: 'authentication_error',
          code: 'missing_api_key',
        },
      },
      401,
      request,
      undefined,
      env
    );
  }

  const upstreamOrigin = resolveEdgeGatewayOrigin(env) || resolveUpstreamOrigin(env);

  try {
    // বাংলা মন্তব্য: গেটওয়ের `/v1/models` সরাসরি কল — কলারের চৌকস টোকেন সহ; উত্তর হুবহু passthrough
    const upstreamRes = await fetchImpl(`${upstreamOrigin}/v1/models`, {
      method: 'GET',
      headers: callerHeaders,
    }).catch(() => null);

    if (upstreamRes && upstreamRes.ok) {
      const textBody = await upstreamRes.text();
      const headers = new Headers({ 'Content-Type': 'application/json; charset=utf-8' });
      applyCorsHeaders(headers, requestOrigin, incomingUrl.origin, env);
      return new Response(textBody, { status: 200, headers });
    }

    if (upstreamRes && (upstreamRes.status === 401 || upstreamRes.status === 403 || upstreamRes.status === 429)) {
      const errText = await upstreamRes.text().catch(() => '');
      const headers = new Headers({ 'Content-Type': 'application/json; charset=utf-8' });
      applyCorsHeaders(headers, requestOrigin, incomingUrl.origin, env);
      return new Response(
        errText ||
          JSON.stringify({
            error: {
              message: `Upstream rejected request (${upstreamRes.status}).`,
              type: upstreamRes.status === 429 ? 'rate_limit_error' : 'authentication_error',
            },
          }),
        { status: upstreamRes.status, headers }
      );
    }

    return jsonEdgeResponse(
      {
        error: {
          message: `Upstream gateway unavailable (${upstreamRes ? upstreamRes.status : 'network error'}).`,
          type: 'api_error',
        },
      },
      502,
      request,
      undefined,
      env
    );
  } catch (err: unknown) {
    return jsonEdgeResponse(
      {
        error: {
          message: err instanceof Error ? err.message : 'Model list fetch failed.',
          type: 'api_error',
        },
      },
      502,
      request,
      undefined,
      env
    );
  }
}
