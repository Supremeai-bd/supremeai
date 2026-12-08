import { env } from "../../lib/env.js";
import { httpRequest, bearerAuth } from "../../lib/http.js";

const INFISICAL_URL = "https://app.infisical.com";

let cachedToken: string | null = null;
let tokenExpiresAt = 0;

async function getAccessToken(): Promise<string> {
  if (cachedToken && Date.now() < tokenExpiresAt) {
    return cachedToken;
  }

  const directToken = env.infisical.token;
  if (directToken) {
    return directToken;
  }

  const { clientId, clientSecret } = env.infisical;
  if (!clientId || !clientSecret) {
    throw new Error("Missing INFISICAL_CLIENT_ID or INFISICAL_CLIENT_SECRET");
  }

  const res = await httpRequest(`${INFISICAL_URL}/api/v1/auth/universal-auth/login`, {
    method: "POST",
    body: {
      clientId,
      clientSecret,
    },
    timeoutMs: 6000,
    retries: 1,
  });

  const data = res.data as any;
  if (data.accessToken) {
    const token = String(data.accessToken);
    cachedToken = token;
    // Default expiry 15 minutes (or data.expiresIn - 60s)
    const ttlSec = typeof data.expiresIn === "number" ? Math.max(data.expiresIn - 60, 300) : 900;
    tokenExpiresAt = Date.now() + ttlSec * 1000;
    return token;
  }
  throw new Error("Failed to get Infisical access token");
}

const workspaceIdCache = new Map<string, string>();

async function resolveWorkspaceId(projectOrSlug: string, token: string): Promise<string> {
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(projectOrSlug)) {
    return projectOrSlug;
  }
  const cached = workspaceIdCache.get(projectOrSlug);
  if (cached) {
    return cached;
  }
  try {
    const res = await httpRequest(`${INFISICAL_URL}/api/v1/workspace`, {
      headers: bearerAuth(token),
      timeoutMs: 8000,
      retries: 0,
    });
    const workspaces = Array.isArray((res.data as any)?.workspaces) ? (res.data as any).workspaces : [];
    for (const ws of workspaces) {
      if (ws.id === projectOrSlug || ws.slug === projectOrSlug) {
        const resolved = String(ws.id);
        workspaceIdCache.set(projectOrSlug, resolved);
        return resolved;
      }
    }
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  return projectOrSlug;
}

/**
 * Distinguishes the two Infisical API surfaces (issue #700 / #434):
 *  - RAW path (`/api/v3/secrets/raw`): the interface production backends use.
 *    Healthy for the machine identity — 174 prod secrets read/write verified
 *    2026-09-19 (see docs/security/INFISICAL_IDENTITY_SCOPE.md).
 *  - STANDARD encrypted path (`/api/v3/secrets`): known vendor blind-index
 *    defect returns 0 rows (issue #434). Probed in parallel and reported in a
 *    DISTINCT `standardPath` field so the vendor fix becomes visible the
 *    moment it lands — without polluting the raw-path health signal.
 */
function describeError(reason: unknown): string {
  return (reason as Error)?.message || String(reason);
}

function standardPathResult(settled: PromiseSettledResult<any>): Record<string, unknown> {
  if (settled.status === "rejected") {
    return {
      status: "error",
      count: 0,
      message: `standard encrypted list failed: ${describeError(settled.reason)}`,
      trackedBy: "issue #434",
    };
  }
  const data = (settled.value as any)?.data as any;
  const count = Array.isArray(data?.secrets) ? data.secrets.length : 0;
  if (count > 0) {
    return {
      status: "ok",
      count,
      message: "standard encrypted list serving secrets — vendor blind-index fixed; re-run parity and retire the raw-path workaround deliberately (issue #434 acceptance)",
    };
  }
  return {
    status: "empty",
    count: 0,
    message: "standard encrypted list returned 0 secrets — known vendor blind-index defect; the raw path is authoritative",
    trackedBy: "issue #434",
  };
}

export async function auditSecrets({ includeSecretList = false }: { includeSecretList?: boolean } = {}): Promise<unknown> {
  const { projectId, environment } = env.infisical;
  if (!projectId) {
    throw new Error("Missing INFISICAL_PROJECT_ID");
  }

  const envSlug = !environment || environment === "production" ? "prod" : environment;

  let token: string;
  try {
    token = await getAccessToken();
  } catch (e) {
  console.error(e instanceof Error ? e.name : "error");
    return {
      status: "down",
      path: "universal-auth",
      message: `Infisical auth error: ${(e as Error).message}`,
    };
  }

  const workspaceId = await resolveWorkspaceId(projectId, token);

  // Both probes run in parallel (with retries disabled) so the whole audit
  // stays inside the health engine's 15s sweep budget (health/engine.ts).
  const [rawSettled, standardSettled] = await Promise.allSettled([
    httpRequest(`${INFISICAL_URL}/api/v3/secrets/raw?workspaceId=${workspaceId}&environment=${envSlug}&secretPath=/`, {
      headers: bearerAuth(token),
      timeoutMs: 10000,
      retries: 0,
    }),
    httpRequest(`${INFISICAL_URL}/api/v3/secrets?workspaceId=${workspaceId}&environment=${envSlug}&secretPath=/`, {
      headers: bearerAuth(token),
      timeoutMs: 10000,
      retries: 0,
    }),
  ]);

  // Raw path is the authoritative signal: "down" only when IT fails.
  if (rawSettled.status === "rejected") {
    return {
      status: "down",
      path: "raw",
      message: `Infisical raw-path error: ${describeError(rawSettled.reason)}`,
      standardPath: standardPathResult(standardSettled),
    };
  }

  const raw = (rawSettled.value as any)?.data as any;
  const rawSecrets = Array.isArray(raw?.secrets) ? raw.secrets : [];
  const rawList = rawSecrets.map((s: any) => ({
    id: s._id,
    secretKey: s.secretKey,
    version: s.version,
    createdAt: s.createdAt,
  }));

  return {
    status: rawList.length > 0 ? "healthy" : "degraded",
    path: "raw",
    rawCount: rawList.length,
    // Metadata only — secret values are never surfaced through health/tools.
    ...(includeSecretList ? { secrets: rawList } : {}),
    standardPath: standardPathResult(standardSettled),
  };
}

/**
 * Lists Infisical workspace integrations (e.g. Render/framework secret syncs).
 * Verified 2026-09-19 (issue #700): the integrations list is EMPTY — no
 * secret-sync integrations are configured; secrets reach services via the
 * machine identity (raw path) instead. An empty list is the expected state.
 * See docs/security/INFISICAL_IDENTITY_SCOPE.md.
 */
export async function getSyncStatus(): Promise<unknown> {
  const { projectId } = env.infisical;
  const token = await getAccessToken();
  const workspaceId = await resolveWorkspaceId(projectId, token);

  try {
    const res = await httpRequest(`${INFISICAL_URL}/api/v1/workspace/${workspaceId}/integrations`, {
      headers: bearerAuth(token),
      timeoutMs: 15000,
    });

    return res.data;
  } catch (e) {
  console.error(e instanceof Error ? e.name : "error");
    return {
      status: "error",
      message: `Infisical API Error: ${(e as Error).message}`
    };
  }
}

/**
 * Dynamically loads production secrets from Infisical and populates process.env.
 * Does not overwrite existing environment variables.
 */
export async function pullSecretsIntoProcessEnv(): Promise<{ loaded: number; skipped: boolean }> {
  const { clientId, clientSecret, projectId, environment, token: directToken } = env.infisical;
  if ((!clientId || !clientSecret) && !directToken) {
    return { loaded: 0, skipped: true };
  }
  if (!projectId) {
    return { loaded: 0, skipped: true };
  }

  try {
    const token = await getAccessToken();
    const workspaceId = await resolveWorkspaceId(projectId, token);
    const envSlug = !environment || environment === "production" ? "prod" : environment;
    const res = await httpRequest(
      `${INFISICAL_URL}/api/v3/secrets/raw?workspaceId=${workspaceId}&environment=${envSlug}&secretPath=/`,
      {
        headers: bearerAuth(token),
        timeoutMs: 20000,
      }
    );

    const data = res.data as { secrets?: Array<{ secretKey: string; secretValue: string }> };
    const secrets = data.secrets || [];
    let count = 0;

    for (const secret of secrets) {
      if (secret.secretKey && !process.env[secret.secretKey]) {
        process.env[secret.secretKey] = secret.secretValue;
        count++;
      }
    }

    return { loaded: count, skipped: false };
  } catch (err: any) {
    console.warn(`[Infisical] Warning: unable to auto-load secrets: ${err?.message || err}`);
    return { loaded: 0, skipped: true };
  }
}

/**
 * INTERNAL ONLY — the single value-reading path for `infisical.verify_keys` (src/lib/key_probe.ts).
 * Values stay inside the Tower process: they go into provider auth headers and nowhere else.
 * Never return the result of this function from a tool (test_infisical_verify_keys.ts pins the
 * only importer). null = vault not configured/unreachable; the caller then falls back to env.
 */
export async function readVaultSecretsForProbe(): Promise<Map<string, string> | null> {
  const { clientId, clientSecret, projectId, environment, token: directToken } = env.infisical;
  if (((!clientId || !clientSecret) && !directToken) || !projectId) return null;
  try {
    const token = await getAccessToken();
    const workspaceId = await resolveWorkspaceId(projectId, token);
    const envSlug = !environment || environment === "production" ? "prod" : environment;
    const qs = new URLSearchParams({ workspaceId, environment: envSlug, secretPath: "/", includeImports: "true", recursive: "true" });
    const res = await httpRequest(`${INFISICAL_URL}/api/v3/secrets/raw?${qs}`, {
      headers: bearerAuth(token), timeoutMs: 15000, retries: 0,
    });
    if (!res.ok) return null;
    const out = new Map<string, string>();
    for (const s of ((res.data as any)?.secrets ?? []) as Array<Record<string, unknown>>) {
      const key = String(s.secretKey ?? s.key ?? "").toUpperCase();
      const value = s.secretValue ?? s.value;
      if (key && typeof value === "string" && value) out.set(key, value);
    }
    return out;
  } catch (err: any) {
    console.warn(`[Infisical] secret list fetch failed: ${err?.message || err}`);
    return null;
  }
}
