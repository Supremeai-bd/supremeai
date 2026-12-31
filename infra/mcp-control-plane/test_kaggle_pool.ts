import assert from "node:assert/strict";
import { checkKaggle, isKaggleRetryableError, KaggleApiError } from "./src/adapters/misc/index.js";
import { env } from "./src/lib/env.js";
import { probeServiceHealth } from "./src/tools/system.tools.js";
import type { ProviderAccount } from "./src/registry/account.registry.js";

const originalFetch = globalThis.fetch;
const names = ["KAGGLE_API_TOKENS", "KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY",
  ...Array.from({ length: 6 }, (_, i) => `KAGGLE_API_TOKEN_${i + 1}`),
  ...Array.from({ length: 20 }, (_, i) => `KAGGLE_API_TOKENS_${i + 1}`)];
const original = new Map(names.map((name) => [name, process.env[name]]));
const clearCredentials = () => { for (const name of names) delete process.env[name]; };
const json = (status: number, data: unknown = {}) => new Response(JSON.stringify(data), {
  status, headers: { "content-type": "application/json" },
});
const service: ProviderAccount = {
  id: "kaggle-pool", provider: "kaggle", displayName: "Kaggle", role: "data-science",
  environment: "production", capabilities: ["health"], apiKeyRef: "KAGGLE_API_TOKENS", available: true,
};
try {
  clearCredentials();
  process.env.KAGGLE_API_TOKENS = "KGAT_invalid,KGAT_valid";
  const auth: string[] = [];
  globalThis.fetch = async (_input, init) => {
    auth.push(String((init?.headers as Record<string, string>).Authorization));
    return auth.length === 1 ? json(401, { message: "Unauthenticated" }) : json(200, []);
  };
  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 8): তৃতীয় কলটি kernel-scope প্রোব (নিরীহ নন-এগজিস্ট্যান্ট slug)।
  // প্রোব 200 পেলে kernelScope:"ok" → স্বাস্থ্য "healthy"।
  const result = await checkKaggle() as { status: string; poolSize: number; httpStatus: number; kernelScope: string };
  assert.deepEqual(auth, ["Bearer KGAT_invalid", "Bearer KGAT_valid", "Bearer KGAT_invalid"]);
  assert.equal(result.status, "healthy");
  assert.equal(result.kernelScope, "ok");
  assert.equal(result.poolSize, 2);
  assert.equal(result.httpStatus, 200);

  // kernel-scope denied (403) → সৎ "degraded" রিপোর্ট + পরিষ্কার reason।
  const deniedAuth: string[] = [];
  globalThis.fetch = async (_input, init) => {
    deniedAuth.push(String((init?.headers as Record<string, string>).Authorization));
    return deniedAuth.length <= 1 ? json(200, []) : json(403, { message: "Permission 'kernels.get' was denied" });
  };
  const denied = await checkKaggle() as { status: string; kernelScope: string; reason?: string };
  assert.equal(denied.status, "degraded");
  assert.equal(denied.kernelScope, "denied");
  assert.match(denied.reason ?? "", /kernels\.push/);
  for (const status of [401, 403, 429]) assert.equal(isKaggleRetryableError(new KaggleApiError("API", status, {})), true);
  assert.equal(isKaggleRetryableError(new Error("Kaggle API error (401): Unauthenticated")), true);
  assert.equal(isKaggleRetryableError(new Error("Kaggle API error (500): Internal")), false);
  assert.equal(isKaggleRetryableError(new KaggleApiError("API", 500, {})), false);

  clearCredentials();
  process.env.KAGGLE_USERNAME = "fixture-user";
  process.env.KAGGLE_KEY = "fixture-key";
  assert.deepEqual(env.kaggle.tokens, ["fixture-user:fixture-key"]);
  globalThis.fetch = async (_input, init) => {
    assert.equal((init?.headers as Record<string, string>).Authorization, `Basic ${Buffer.from("fixture-user:fixture-key").toString("base64")}`);
    return json(200, []);
  };
  assert.equal((await probeServiceHealth(service)).httpStatus, 200);

  process.env.KAGGLE_API_TOKENS = "KGAT_invalid";
  assert.deepEqual(env.kaggle.tokens, ["KGAT_invalid", "fixture-user:fixture-key"]);
  const fallbackAuth: string[] = [];
  globalThis.fetch = async (_input, init) => {
    fallbackAuth.push(String((init?.headers as Record<string, string>).Authorization));
    return fallbackAuth.length === 1 ? json(403, { message: "Forbidden" }) : json(200, []);
  };
  const fallback = await probeServiceHealth(service);
  // বাংলা মন্তব্য (#3147): তৃতীয় কল = kernel-scope প্রোব — pool আবার প্রথম টোকেন থেকে শুরু করে।
  assert.deepEqual(fallbackAuth, ["Bearer KGAT_invalid", `Basic ${Buffer.from("fixture-user:fixture-key").toString("base64")}`, "Bearer KGAT_invalid"]);
  assert.equal(fallback.status, "healthy");
  assert.equal(fallback.poolSize, 2);
  assert.equal(fallback.httpStatus, 200);

  clearCredentials();
  process.env.KAGGLE_API_TOKENS = "KGAT_invalid";
  globalThis.fetch = async () => json(401, { message: "Unauthenticated" });
  const failed = await probeServiceHealth(service);
  assert.equal(failed.status, "degraded");
  assert.equal(failed.httpStatus, 401);
  assert.equal(failed.poolSize, 1);
  assert.match(failed.error ?? "", /401/);

  clearCredentials();
  const unconfigured = await probeServiceHealth(service);
  assert.equal(unconfigured.status, "unconfigured");
  assert.equal(unconfigured.httpStatus, null);
} finally {
  globalThis.fetch = originalFetch;
  for (const [name, value] of original) {
    if (value === undefined) delete process.env[name]; else process.env[name] = value;
  }
}
console.log("Kaggle pool rotation, credential fallback, and health HTTP status passed");
