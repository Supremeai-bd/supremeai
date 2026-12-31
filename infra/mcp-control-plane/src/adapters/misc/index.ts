import { env } from "../../lib/env.js";
import { httpRequest, bearerAuth } from "../../lib/http.js";
import { SimpleKeyPool } from "../../lib/key-pool.js";

export async function checkStripe(): Promise<unknown> {
  const { secretKey } = env.stripe;
  if (!secretKey) throw new Error("STRIPE_SECRET_KEY is not configured.");

  const start = Date.now();
  // Fetch account details to verify the key
  const res = await httpRequest(`https://api.stripe.com/v1/account`, {
    headers: bearerAuth(secretKey)
  });

  return {
    status: "healthy",
    accountId: (res.data as any).id,
    latencyMs: Date.now() - start
  };
}

export async function checkQdrant(): Promise<unknown> {
  const { url, apiKey } = env.qdrant;
  if (!url) throw new Error("QDRANT_URL is not configured.");

  const start = Date.now();
  const headers = apiKey ? { "api-key": apiKey } : undefined;
  
  // Qdrant health endpoint
  const res = await httpRequest(`${url}/healthz`, { headers });

  return {
    status: "healthy",
    message: res.data,
    latencyMs: Date.now() - start
  };
}

export async function checkVercel(): Promise<unknown> {
  const { token, projectId } = env.vercel;
  if (!token) throw new Error("VERCEL_TOKEN is not configured.");

  const start = Date.now();
  // Fetch deployments for the project or just verify auth
  let url = "https://api.vercel.com/v6/deployments?limit=1";
  if (projectId) url += `&projectId=${projectId}`;

  const res = await httpRequest(url, { headers: bearerAuth(token) });
  const data = res.data as any;

  return {
    status: "healthy",
    latestDeployments: data.deployments ? data.deployments.length : 0,
    latencyMs: Date.now() - start
  };
}

let firecrawlPoolInstance: SimpleKeyPool | undefined;
function firecrawlPool(): SimpleKeyPool {
  const keys = env.firecrawl.apiKeys;
  if (!firecrawlPoolInstance || (firecrawlPoolInstance.length === 0 && keys.length > 0)) {
    firecrawlPoolInstance = new SimpleKeyPool(keys);
  }
  return firecrawlPoolInstance;
}

export async function checkFirecrawl(): Promise<unknown> {
  const pool = firecrawlPool();
  if (pool.length === 0) throw new Error("FIRECRAWL_API_KEY is not configured.");

  const start = Date.now();
  await pool.execute(
    async (key: string) => {
      let res = await httpRequest("https://api.firecrawl.dev/v2/team/credit-usage", {
        method: "GET",
        headers: bearerAuth(key)
      });
      if (res.status === 404) {
        res = await httpRequest("https://api.firecrawl.dev/v2/scrape", {
          method: "POST",
          headers: bearerAuth(key),
          body: { url: "https://example.com" }
        });
      }

      if (!res.ok) {
        if (res.status === 401) {
          throw new Error("Firecrawl API Error: Unauthorized");
        }
        throw new Error(`Firecrawl API Error (${res.status}): ${JSON.stringify(res.data)}`);
      }
      return res;
    },
    (err: any) => {
      const msg = (err?.message || "").toLowerCase();
      return msg.includes("429") || msg.includes("402") || msg.includes("credit") || msg.includes("quota") || msg.includes("rate limit");
    }
  );

  return {
    status: "healthy",
    poolSize: pool.length,
    latencyMs: Date.now() - start
  };
}

// Lazy singleton: env.kaggle.tokens must be read AFTER the Infisical secrets
// pull (main() -> pullSecretsIntoProcessEnv).
let kagglePoolInstance: SimpleKeyPool | undefined;
let kagglePoolSignature: string | undefined;
function kagglePool(): SimpleKeyPool {
  const tokens = env.kaggle.tokens;
  const signature = JSON.stringify(tokens);
  if (!kagglePoolInstance || kagglePoolSignature !== signature) {
    kagglePoolInstance = new SimpleKeyPool(tokens);
    kagglePoolSignature = signature;
  }
  return kagglePoolInstance;
}

export class KaggleApiError extends Error {
  constructor(operation: string, readonly httpStatus: number, data: unknown) {
    super(`Kaggle ${operation} error (${httpStatus}): ${JSON.stringify(data)}`);
    this.name = "KaggleApiError";
  }
}

export function isKaggleRetryableError(error: unknown): boolean {
  if (error instanceof KaggleApiError) return [401, 403, 429].includes(error.httpStatus);
  const message = String(error instanceof Error ? error.message : error).toLowerCase();
  return /\b(401|403|429)\b/.test(message) ||
    ["unauthorized", "forbidden", "rate limit", "quota"].some((marker) => message.includes(marker));
}

export async function checkKaggle(): Promise<unknown> {
  if (kagglePool().length === 0) throw new Error("KAGGLE_API_TOKENS is not configured.");

  const start = Date.now();
  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 8): আগে শুধু competitions/list (reachability)
  // প্রোব করে "healthy" ঘোষণা করা হতো — অথচ pool টোকেনে kernel scope না থাকলে
  // kaggle_push_kernel/kernel_status সত্তর্কভাবে ব্যর্থ হতো (লাইভ প্রমাণ 2026-12-31:
  // push 400 "Invalid value for 'id'", status 403 "Permission 'kernels.get' was denied")।
  // এখন kernel-permission ক্লাসের প্রতিনিধিত্বকারী নিরীহ প্রোব (kernels/status, নন-এগজিস্ট্যান্ট slug):
  //   403 → scope অস্বীকৃত → status "degraded" + সুস্পষ্ট reason
  //   200/404 → scope উপস্থিত → kernel টুল-পরিবার সম্ভবত ব্যবহারযোগ্য
  const response = await kagglePool().execute(
    async (token) => {
      const isBearer = token.startsWith("KGAT_");
      const authHeader = isBearer ? `Bearer ${token}` : `Basic ${Buffer.from(token).toString('base64')}`;
      const res = await httpRequest("https://www.kaggle.com/api/v1/competitions/list?page=1&search=titanic", {
        headers: { Authorization: authHeader }
      });
      if (!res.ok) {
        throw new KaggleApiError("API", res.status, res.data);
      }
      return res;
    },
    isKaggleRetryableError,
  );

  // বাংলা মন্তব্য: object-holder — TS control-flow narrowing-এ let-লিটারেল তুল্যতা
  // (TS2367) এড়াতে অ্যাসাইনমেন্টগুলো ক্লোজারে হয়।
  const kernelProbe: { scope: "ok" | "denied" | "unverified"; detail: string } = { scope: "unverified", detail: "" };
  try {
    await kagglePool().execute(
      async (token) => {
        const isBearer = token.startsWith("KGAT_");
        const authHeader = isBearer ? `Bearer ${token}` : `Basic ${Buffer.from(token).toString('base64')}`;
        // নিরীহ প্রোব: নন-এগজিস্ট্যান্ট slug — অস্তিত্ব তো নেই-ই, পারমিশন চেক আগে হয়।
        const res = await httpRequest(
          "https://www.kaggle.com/api/v1/kernels/status?userName=supremeai-probe&kernelSlug=health-probe-nonexistent",
          { headers: { Authorization: authHeader }, retries: 0 },
        );
        if (res.status === 403) {
          const detail = typeof res.data === "object" && res.data !== null
            ? String((res.data as Record<string, unknown>).message ?? "")
            : "";
          kernelProbe.scope = "denied";
          kernelProbe.detail = detail || "kernels.get permission denied (403)";
        } else {
          kernelProbe.scope = "ok";
        }
        return res;
      },
      isKaggleRetryableError,
    );
  } catch (err) {
    kernelProbe.detail = (err as Error)?.message ?? "kernel scope probe failed";
  }

  return {
    status: kernelProbe.scope === "denied" ? "degraded" : "healthy",
    poolSize: kagglePool().length,
    httpStatus: response.status,
    latencyMs: Date.now() - start,
    kernelScope: kernelProbe.scope,
    ...(kernelProbe.scope === "denied"
      ? {
          reason: `Kaggle API reachable, but the pool token lacks kernel permissions (${kernelProbe.detail}) — misc_kaggle_push_kernel / misc_kaggle_kernel_status will fail. Rotate KAGGLE_API_TOKENS with kernels.push/kernels.get scopes.`,
        }
      : {}),
    ...(kernelProbe.scope === "unverified" && kernelProbe.detail
      ? { kernelScopeNote: kernelProbe.detail }
      : {}),
  };
}

export async function pushKaggleKernel(
  username: string,
  slug: string,
  title: string,
  code: string,
  isNotebook = false
): Promise<unknown> {
  if (kagglePool().length === 0) throw new Error("KAGGLE_API_TOKENS is not configured.");

  return await kagglePool().execute(
    async (token) => {
      const isBearer = token.startsWith("KGAT_");
      const authHeader = isBearer ? `Bearer ${token}` : `Basic ${Buffer.from(token).toString('base64')}`;
      const res = await httpRequest("https://www.kaggle.com/api/v1/kernels/push", {
        method: "POST",
        headers: {
          Authorization: authHeader,
          "Content-Type": "application/json"
        },
        body: {
          id: `${username}/${slug}`,
          title,
          text: code,
          language: "python",
          kernel_type: isNotebook ? "notebook" : "script",
          is_private: true,
          enable_gpu: true,
          enable_internet: true
        }
      });
      if (!res.ok) {
        throw new KaggleApiError("push", res.status, res.data);
      }
      return res.data;
    },
    isKaggleRetryableError,
  );
}

export async function getKaggleKernelStatus(username: string, slug: string): Promise<unknown> {
  if (kagglePool().length === 0) throw new Error("KAGGLE_API_TOKENS is not configured.");

  return await kagglePool().execute(
    async (token) => {
      const isBearer = token.startsWith("KGAT_");
      const authHeader = isBearer ? `Bearer ${token}` : `Basic ${Buffer.from(token).toString('base64')}`;
      const res = await httpRequest(
        `https://www.kaggle.com/api/v1/kernels/status?userName=${encodeURIComponent(username)}&kernelSlug=${encodeURIComponent(slug)}`,
        { headers: { Authorization: authHeader } }
      );
      if (!res.ok) {
        throw new KaggleApiError("status", res.status, res.data);
      }
      return res.data;
    },
    isKaggleRetryableError,
  );
}

