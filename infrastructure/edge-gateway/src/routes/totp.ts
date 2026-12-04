import { Hono } from 'hono';
import type { ApiDeps, ApiEnv } from '../types';
import {
  PagesContext,
  handleCorsPreflight,
  jsonEdgeResponse,
  resolveUpstreamOrigin,
  fetchWithTimeout,
  generateEdgeBase32Secret,
  verifyEdgeTotpTokenDetailed,
} from '../lib/edgeRuntime';

const TOTP_ISSUER = 'SupremeAI Studio';
// #1590: authenticator label when the caller sends no userEmail. A neutral
// label, never a real mailbox — admin identities live only in env/vault.
const DEFAULT_TOTP_ACCOUNT = 'admin';

async function loadTotpSecretFromPrefs(
  upstreamOrigin: string,
  authHeader: string
): Promise<{ secret: string; enrolled: boolean; lastAcceptedStep: number | null } | null> {
  if (!authHeader) return null;
  try {
    const res = await fetchWithTimeout(
      `${upstreamOrigin}/api/v1/user/preferences`,
      {
        headers: { Authorization: authHeader, Accept: 'application/json' },
      },
      5000
    );
    if (!res.ok) return null;
    const data = (await res.json().catch(() => null)) as {
      preferences?: {
        security_totp?: { secret?: string; enrolled?: boolean; lastAcceptedStep?: number };
      };
      security_totp?: { secret?: string; enrolled?: boolean; lastAcceptedStep?: number };
    } | null;
    const prefs = data?.preferences || data;
    const totp = prefs?.security_totp;
    if (totp && typeof totp.secret === 'string' && totp.secret.trim()) {
      return {
        secret: totp.secret.trim(),
        enrolled: Boolean(totp.enrolled),
        lastAcceptedStep: typeof totp.lastAcceptedStep === 'number' ? totp.lastAcceptedStep : null,
      };
    }
    return null;
  } catch (err) {
    console.warn('[edge/totp] Failed to load TOTP secret from preferences:', err);
    return null;
  }
}

async function saveTotpToPrefs(
  upstreamOrigin: string,
  authHeader: string,
  secret: string,
  enrolled: boolean,
  lastAcceptedStep?: number | null
): Promise<void> {
  if (!authHeader) return;
  await fetchWithTimeout(
    `${upstreamOrigin}/api/v1/user/preferences`,
    {
      method: 'POST',
      headers: {
        Authorization: authHeader,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        security_totp: {
          secret,
          enrolled,
          ...(typeof lastAcceptedStep === 'number' ? { lastAcceptedStep } : {}),
          updatedAt: new Date().toISOString(),
        },
      }),
    },
    5000
  ).catch((err) => {
    console.warn('[edge/totp] Failed to save TOTP preferences:', err);
  });
}

async function handleTotpSubRoute(context: PagesContext): Promise<Response> {
  const { request, env } = context;
  if (request.method === 'OPTIONS') return handleCorsPreflight(request, env);

  const incomingUrl = new URL(request.url);
  const subPath = incomingUrl.pathname.replace(/^\/api\/auth\/totp\/?/, '').trim();
  const upstreamOrigin = resolveUpstreamOrigin(env);
  const authHeader = (request.headers.get('Authorization') || '').trim();
  const bearer = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
  const envSecret = env?.ADMIN_TOTP_SECRET?.trim() || '';

  if (!bearer || bearer.startsWith('tok_guest_') || bearer.startsWith('sk-supreme-guest')) {
    return jsonEdgeResponse(
      { error: 'Authenticated administrator session is required for TOTP operations.' },
      401,
      request,
      undefined,
      env
    );
  }

  if (subPath === 'status' && request.method === 'GET') {
    const userEmail =
      (incomingUrl.searchParams.get('userEmail') || '').trim().toLowerCase() ||
      DEFAULT_TOTP_ACCOUNT;
    const vaultEntry = await loadTotpSecretFromPrefs(upstreamOrigin, authHeader);
    const enrolled = Boolean(envSecret || vaultEntry?.enrolled);
    const source = envSecret ? 'env' : vaultEntry?.enrolled ? 'user_vault' : 'none';
    return jsonEdgeResponse(
      {
        enrolled,
        source,
        issuer: TOTP_ISSUER,
        accountName: userEmail,
      },
      200,
      request,
      undefined,
      env
    );
  }

  if (subPath === 'setup' && request.method === 'POST') {
    const body = (await request.json().catch(() => ({}))) as {
      userEmail?: string;
      currentToken?: string;
    };
    const existingVault = await loadTotpSecretFromPrefs(upstreamOrigin, authHeader);
    const existingSecret = envSecret || (existingVault?.enrolled ? existingVault.secret : '');
    if (existingSecret) {
      const currentCode = String(body.currentToken || '').trim();
      const checkCurrent = await verifyEdgeTotpTokenDetailed(existingSecret, currentCode, 1, {
        lastAcceptedStep: existingVault?.lastAcceptedStep ?? null,
        replayKey: `totp_rotate:${existingSecret}`,
      });
      if (!checkCurrent.valid) {
        return jsonEdgeResponse(
          {
            error:
              checkCurrent.reason === 'replayed_step'
                ? 'This 6-digit TOTP code has already been used. Wait for the next 30-second code.'
                : 'TOTP is already enrolled. Enter your current 6-digit Authenticator code to rotate your TOTP key.',
            requiresCurrentToken: true,
          },
          401,
          request,
          undefined,
          env
        );
      }
    }

    const userEmail = (body.userEmail || DEFAULT_TOTP_ACCOUNT).trim().toLowerCase();
    const secret = generateEdgeBase32Secret(20);
    await saveTotpToPrefs(upstreamOrigin, authHeader, secret, false);

    fetchWithTimeout(
      `${upstreamOrigin}/api/admin/totp-setup`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: authHeader,
        },
        body: JSON.stringify({ userEmail }),
      },
      3500
    ).catch(() => {});

    const label = encodeURIComponent(`${TOTP_ISSUER}:${userEmail}`);
    const otpauthUrl = `otpauth://totp/${label}?secret=${secret}&issuer=${encodeURIComponent(
      TOTP_ISSUER
    )}&algorithm=SHA1&digits=6&period=30`;

    return jsonEdgeResponse(
      {
        success: true,
        secret,
        otpauthUrl,
        qrDataUrl: '',
        issuer: TOTP_ISSUER,
        accountName: userEmail,
      },
      200,
      request,
      undefined,
      env
    );
  }

  if (subPath === 'confirm' && request.method === 'POST') {
    const body = (await request.json().catch(() => ({}))) as {
      userEmail?: string;
      token?: string;
      trustFor7Days?: boolean;
    };
    const code = String(body.token || '').trim();
    if (!code || !/^\d{6}$/.test(code)) {
      return jsonEdgeResponse({ success: false, error: 'Invalid request body: token — Enter the 6-digit code from your authenticator app.', issues: [{ path: 'token', message: 'Enter the 6-digit code from your authenticator app.' }] }, 400, request, undefined, env);
    }
    const vaultEntry = await loadTotpSecretFromPrefs(upstreamOrigin, authHeader);
    const activeSecret = envSecret || vaultEntry?.secret || '';

    if (!activeSecret) {
      return jsonEdgeResponse(
        { error: 'No pending TOTP setup secret found. Please initiate setup first.' },
        400,
        request,
        undefined,
        env
      );
    }

    const check = await verifyEdgeTotpTokenDetailed(activeSecret, code, 1, {
      lastAcceptedStep: vaultEntry?.lastAcceptedStep ?? null,
      replayKey: `totp_confirm:${activeSecret}`,
    });
    if (!check.valid) {
      return jsonEdgeResponse(
        {
          error:
            check.reason === 'replayed_step'
              ? 'This 6-digit TOTP code has already been used. Wait for the next 30-second code.'
              : 'Invalid 6-digit Authenticator verification code.',
        },
        401,
        request,
        undefined,
        env
      );
    }

    if (vaultEntry?.secret) {
      await saveTotpToPrefs(
        upstreamOrigin,
        authHeader,
        vaultEntry.secret,
        true,
        check.matchedStep
      );
    }

    const trustUntil = body.trustFor7Days ? Date.now() + 7 * 24 * 60 * 60 * 1000 : null;
    return jsonEdgeResponse(
      {
        success: true,
        verified: true,
        authMethod: 'totp',
        trustedBrowser: Boolean(body.trustFor7Days),
        trustedUntil: trustUntil,
        deviceId: `cf_dev_${Date.now().toString(36)}`,
        message: 'Two-factor authentication verified and enabled.',
      },
      200,
      request,
      undefined,
      env
    );
  }

  return jsonEdgeResponse({ error: 'Unknown TOTP endpoint' }, 404, request, undefined, env);
}


async function handleVerify2faRoute(context: PagesContext): Promise<Response> {
  const { request, env } = context;
  if (request.method === 'OPTIONS') return handleCorsPreflight(request, env);
  if (request.method !== 'POST') return jsonEdgeResponse({ error: 'Method not allowed' }, 405, request, undefined, env);
  const bearer = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '').trim();
  if (!bearer || bearer.startsWith('tok_guest_') || bearer.startsWith('sk-supreme-guest')) {
    return jsonEdgeResponse(
      {
        success: false,
        verified: false,
        error: 'Authentication is required for 2FA verification.',
      },
      401,
      request,
      undefined,
      env
    );
  }

  const parsed: unknown = await request.json().catch(() => ({}));
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return jsonEdgeResponse({ success: false, verified: false, error: 'Expected a JSON object' }, 400, request, undefined, env);
  }
  const body = parsed as {
    token?: string;
    method?: string;
    trustFor7Days?: boolean;
    userEmail?: string;
  };
  const method = body.method === undefined ? 'totp' : body.method;
  // বাংলা মন্তব্য (#1650): unsupported biometric কখনো vault/upstream/TOTP যাচাইয়ে যায় না।
  if (method !== 'totp') {
    return jsonEdgeResponse(
      { success: false, verified: false, error: method === 'biometric' ? 'Biometric verification is not supported on this endpoint. Use the dedicated passkey flow.' : 'Unsupported verification method' },
      method === 'biometric' ? 501 : 400, request, undefined, env
    );
  }
  const code = String(body.token || '').trim();
  if (!code || !/^\d{6}$/.test(code)) {
    return jsonEdgeResponse(
      {
        success: false,
        error: 'Invalid request body: token — Enter the 6-digit code from your authenticator app.',
        issues: [{ path: 'token', message: 'Enter the 6-digit code from your authenticator app.' }],
      },
      400,
      request,
      undefined,
      env
    );
  }
  const upstreamOrigin = resolveUpstreamOrigin(env);
  const authHeader = (request.headers.get('Authorization') || '').trim();

  // 1. Check user vault TOTP secret saved in preferences
  if (authHeader) {
    try {
      const prefRes = await fetchWithTimeout(
        `${upstreamOrigin}/api/v1/user/preferences`,
        { headers: { Authorization: authHeader, Accept: 'application/json' } },
        4500
      );
      if (prefRes.ok) {
        const data = (await prefRes.json().catch(() => null)) as {
          preferences?: { security_totp?: { secret?: string; lastAcceptedStep?: number } };
          security_totp?: { secret?: string; lastAcceptedStep?: number };
        } | null;
        const totpPref = data?.preferences?.security_totp || data?.security_totp;
        const secret = totpPref?.secret;
        const lastAcceptedStep =
          typeof totpPref?.lastAcceptedStep === 'number' ? totpPref.lastAcceptedStep : null;
        if (typeof secret === 'string' && secret.trim()) {
          // বাংলা মন্তব্য: রিপ্লে অ্যাটাক প্রতিরোধে lastAcceptedStep সহ TOTP যাচাই করা হচ্ছে
          const check = await verifyEdgeTotpTokenDetailed(secret.trim(), code, 1, {
            lastAcceptedStep,
            replayKey: `user_vault:${secret.trim()}`,
          });
          if (check.reason === 'replayed_step') {
            return jsonEdgeResponse(
              {
                success: false,
                verified: false,
                error:
                  'This 6-digit TOTP code has already been used. Wait for the next 30-second code.',
              },
              401,
              request,
              undefined,
              env
            );
          }
          if (check.valid) {
            if (check.matchedStep !== null) {
              await fetchWithTimeout(
                `${upstreamOrigin}/api/v1/user/preferences`,
                {
                  method: 'POST',
                  headers: {
                    Authorization: authHeader,
                    'Content-Type': 'application/json',
                  },
                  body: JSON.stringify({
                    security_totp: {
                      ...totpPref,
                      secret: secret.trim(),
                      enrolled: true,
                      lastAcceptedStep: check.matchedStep,
                      updatedAt: new Date().toISOString(),
                    },
                  }),
                },
                3500
              ).catch((err) => {
                console.warn('[edge/verify-2fa] Failed to persist lastAcceptedStep:', err);
              });
            }
            return jsonEdgeResponse({ success: true, verified: true, authMethod: 'totp', trustedBrowser: Boolean(body.trustFor7Days), trustedUntil: body.trustFor7Days ? Date.now() + 7 * 86400_000 : null, deviceId: `cf_dev_${Date.now().toString(36)}`, message: '2FA verified via user vault.' }, 200, request);
          }
        }
      }
    } catch (err) {
      console.warn('[edge/verify-2fa] User preference TOTP lookup failed:', err);
    }
  }

  // 2. Check Cloudflare Pages env ADMIN_TOTP_SECRET if configured
  const envSecret = env?.ADMIN_TOTP_SECRET?.trim();
  if (envSecret) {
    const check = await verifyEdgeTotpTokenDetailed(envSecret, code, 1, {
      replayKey: `env_totp:${envSecret}`,
    });
    if (check.reason === 'replayed_step') {
      return jsonEdgeResponse(
        {
          success: false,
          verified: false,
          error: 'This 6-digit TOTP code has already been used. Wait for the next 30-second code.',
        },
        401,
        request,
        undefined,
        env
      );
    }
    if (check.valid) {
      return jsonEdgeResponse({ success: true, verified: true, authMethod: 'totp', trustedBrowser: Boolean(body.trustFor7Days), trustedUntil: body.trustFor7Days ? Date.now() + 7 * 86400_000 : null, deviceId: `cf_dev_${Date.now().toString(36)}`, message: '2FA verified.' }, 200, request);
    }
  }

  // 3. Forward to Render /api/auth/verify-2fa or /api/admin/totp-verify
  for (const endpoint of ['/api/auth/verify-2fa', '/api/admin/totp-verify']) {
    try {
      const res = await fetchWithTimeout(
        `${upstreamOrigin}${endpoint}`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...(authHeader ? { Authorization: authHeader } : {}),
          },
          body: JSON.stringify({ ...body, code, totp_code: code }),
        },
        5000
      );
      if (res.ok) {
        const json = (await res.json().catch(() => null)) as {
          verified?: boolean;
          success?: boolean;
          valid?: boolean;
          deviceId?: string;
          message?: string;
        } | null;
        if (json?.verified || json?.success || json?.valid) {
          return jsonEdgeResponse(
            {
              success: true,
              verified: true,
              authMethod: 'totp',
              trustedBrowser: Boolean(body.trustFor7Days),
              trustedUntil: body.trustFor7Days ? Date.now() + 7 * 24 * 60 * 60 * 1000 : null,
              deviceId: json?.deviceId || `cf_dev_${Date.now().toString(36)}`,
              message: json?.message || '2FA verified.',
            },
            200,
            request,
            undefined,
            env
          );
        }
      }
    } catch (err) {
      console.warn('[edge-gateway] totp endpoint attempt failed:', err);
      // Try next endpoint
    }
  }

  return jsonEdgeResponse(
    {
      success: false,
      verified: false,
      error: 'Invalid or expired 6-digit verification code.',
    },
    401,
    request
  );
}

export function createTotpRoutes(deps: ApiDeps = {}): Hono<ApiEnv> {
  const routes = new Hono<ApiEnv>();
  routes.all('/api/auth/totp/*', (c) => {
    const sub = new URL(c.req.url).pathname.replace(/^\/api\/auth\/totp\/?/, '');
    return handleTotpSubRoute({ request: c.req.raw, env: c.env, params: { path: sub.split('/').filter(Boolean) }, waitUntil: deps.waitUntil });
  });
  routes.all('/api/auth/verify-2fa', (c) => handleVerify2faRoute({ request: c.req.raw, env: c.env, waitUntil: deps.waitUntil }));
  return routes;
}
