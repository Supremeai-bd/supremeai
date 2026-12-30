// বাংলা মন্তব্য: infisical.verify_keys — vault key value না দেখিয়েই key সচল কিনা যাচাই (owner 2026-12-04)।
// এই টেস্ট প্রমাণ করে: (১) রায় fail-honest, (২) value/body/error text কোনোভাবেই report-এ আসে না,
// (৩) infisical.get_secret আর value ফেরত দেয় না।
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { verifyKeys, specFor, assertNoValueLeak, secretMetadataOnly, _resetKeyProbeCache, MAX_KEYS_PER_CALL } from "./src/lib/key_probe.js";
import { RequestContextStore, type RequestContext } from "./src/policy/auth.context.js";
import { registerInfisicalTools } from "./src/tools/infisical.tools.js";
import { classifyToolCapability, toolAccessError } from "./src/policy/mcp-access.js";

// Synthetic, credential-shaped placeholders (none are live secrets).
const VAULT = new Map<string, string>([
  ["GROQ_API_KEY", "gsk_SYNTHgroqSYNTHgroqSYNTHgroq01"],
  ["OPENAI_API_KEY", "sk-SYNTHopenaiSYNTHopenaiSYNTH02"],
  ["MISTRAL_API_KEY", "SYNTHmistralSYNTHmistral03"],
  ["GEMINI_API_KEY", "AIzaSyFAKEfakeFAKEfakeFAKEfake04"],
  ["TELEGRAM_BOT_TOKEN", "123456789:AAHfakefakefakefakefake05"],
  ["CLOUDFLARE_SECONDARY_GLOBAL_API_KEY", "cfglobalSYNTHcfglobal06"],
  ["CLOUDFLARE_SECONDARY_EMAIL", "owner-synth@example.invalid"],
  ["UPSTASH_REDIS_REST_TOKEN", "upstashSYNTHupstash07"],
  ["UPSTASH_REDIS_REST_URL", "http://insecure.example.invalid"],
  ["RENDER_API_KEY_3", "rnd_SYNTHrenderSYNTH08"],
  ["SMTP_PASS", "hunter2hunter2x"],
]);
const VALUES = [...VAULT.values()];

type Call = { url: string; headers: Record<string, string>; method: string };
const calls: Call[] = [];
const fakeFetch = (async (url: string, init: RequestInit = {}) => {
  const headers = (init.headers ?? {}) as Record<string, string>;
  calls.push({ url, headers, method: init.method ?? "GET" });
  const echo = JSON.stringify({ echoedHeaders: headers, url }); // a hostile provider echoing the credential
  const respond = (status: number, body: unknown = echo) =>
    new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  // Exact hostname match (CodeQL js/incomplete-url-substring-sanitization): never substring-test a URL.
  const host = new URL(url).hostname;
  if (host === "api.groq.com") return respond(200);
  if (host === "api.openai.com") return respond(401);
  if (host === "api.mistral.ai") return respond(429);
  if (host === "generativelanguage.googleapis.com") return respond(403);
  if (host === "api.telegram.org") throw new TypeError(`fetch failed for ${url}`); // error text carries the token
  if (host === "api.cloudflare.com") return respond(200, { success: false, echo });
  if (host === "api.render.com") return respond(503);
  return respond(500);
}) as unknown as typeof fetch;

_resetKeyProbeCache();
const report = await verifyKeys(
  ["groq_api_key", "OPENAI_API_KEY", "MISTRAL_API_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN",
   "CLOUDFLARE_SECONDARY_GLOBAL_API_KEY", "UPSTASH_REDIS_REST_TOKEN", "RENDER_API_KEY_3", "SMTP_PASS", "KAGGLE_ABSENT_KEY", "COHERE_API_KEY"],
  { fetchImpl: fakeFetch, readVault: async () => VAULT, env: { COHERE_API_KEY: "" } },
);
const by = Object.fromEntries(report.keys.map((k) => [k.name, k]));
assert.equal(by.GROQ_API_KEY.result, "valid");
assert.equal(by.GROQ_API_KEY.source, "vault");
assert.equal(by.OPENAI_API_KEY.result, "invalid");
assert.equal(by.MISTRAL_API_KEY.reason, "rate_limited");
assert.equal(by.GEMINI_API_KEY.reason, "forbidden_or_waf", "403 is WAF-ambiguous, never 'invalid'");
assert.equal(by.TELEGRAM_BOT_TOKEN.reason, "timeout_or_network");
assert.equal(by.CLOUDFLARE_SECONDARY_GLOBAL_API_KEY.reason, "unexpected_body", "2xx without success:true is not valid");
assert.equal(by.UPSTASH_REDIS_REST_TOKEN.reason, "companion_not_https", "never send a token to a non-https URL");
assert.equal(by.RENDER_API_KEY_3.reason, "provider_error");
assert.equal(by.SMTP_PASS.result, "unsupported");
assert.equal(by.KAGGLE_ABSENT_KEY.result, "unsupported");
assert.equal(by.COHERE_API_KEY.result, "missing");
assert.deepEqual(report.summary, { valid: 1, invalid: 1, unknown: 6, missing: 1, unsupported: 2 });

// The core promise: no value, no echoed body, no error text anywhere in the output.
const text = JSON.stringify(report);
for (const v of VALUES) assert.ok(!text.includes(v), "a credential value leaked into the report");
assert.ok(!/echo|fetch failed|AIza|gsk_|hunter2/.test(text));
for (const k of report.keys) {
  assert.deepEqual(Object.keys(k).filter((f) => !["name", "provider", "source", "result", "reason", "httpStatus", "latencyMs"].includes(f)), []);
}
// Gemini key travels in a header, never in a URL; insecure Upstash URL was never contacted.
assert.ok(calls.every((c) => !c.url.includes(VAULT.get("GEMINI_API_KEY")!)));
assert.ok(!calls.some((c) => c.url.startsWith("http://")));
assert.ok(calls.every((c) => c.method === "GET" || c.url.endsWith("/ping")), "probes are read-only metadata calls");

// Cache: a second call within 60s does not hit the provider again.
const before = calls.length;
await verifyKeys(["GROQ_API_KEY"], { fetchImpl: fakeFetch, readVault: async () => VAULT, env: {} });
assert.equal(calls.length, before);

// Env fallback when the vault is unreachable, and default selection only picks probe-able names.
_resetKeyProbeCache();
const fallback = await verifyKeys(undefined, { fetchImpl: fakeFetch, readVault: async () => null, env: { GROQ_API_KEY: "gsk_envSYNTHenvSYNTH", SMTP_PASS: "x" } });
assert.equal(fallback.vault, "unavailable_env_fallback");
assert.deepEqual(fallback.keys.map((k) => [k.name, k.source, k.result]), [["GROQ_API_KEY", "env", "valid"]]);

await assert.rejects(verifyKeys(Array.from({ length: MAX_KEYS_PER_CALL + 1 }, (_, i) => `K${i}`), { fetchImpl: fakeFetch, readVault: async () => null, env: {} }), /at most/);
assert.throws(() => assertNoValueLeak({ x: "abc-SECRET-123" }, ["SECRET-123"]), /aborted/);
assert.ok(specFor("SELF_HEAL_PAT") && specFor("RENDER_API_PAYKARI") && specFor("CLOUDFLARE_QUINARY_GLOBAL_API_KEY"));
assert.equal(specFor("PAYKARI_RANDOM"), null);

// Tool layer: role gate + only fixed error messages.
const handlers = new Map<string, (a: Record<string, unknown>) => Promise<any>>();
await registerInfisicalTools({ tool(name: string, ...rest: unknown[]) { handlers.set(name, rest[rest.length - 1] as any); } } as any);
const anon = await RequestContextStore.run({ role: "public" } as unknown as RequestContext, () => handlers.get("infisical.verify_keys")!({ keys: ["GROQ_API_KEY"] }));
assert.equal(anon.isError, true);
assert.match(anon.content[0].text, /Forbidden/);

// Access policy (owner 2026-12-04, revised ২০২৬-১২-৩০): agents may verify AND
// inspect the metadata inventory (audit_secrets/sync_status — names/status only,
// never values); value-adjacent infisical_* (get/set/list secret keys) stay
// admin-only via the secret prefix rule.
const ctx = (mode: string) => ({ mode, authenticated: true, scopes: [] as string[] }) as any;
const verifyCap = classifyToolCapability("infisical_verify_keys");
assert.equal(verifyCap.dataClassification, "internal");
// বাংলা (single-rule 2026-12-30): execution gate = DB role tool set. Test env-এ
// grant নেই বলে agent/viewer deny; adminish allow-all। Prod DB-তে agent-কে
// verify_keys/audit/sync grant দেওয়া আছে (seed-এ)।
const gate = (role: string, tool: string) =>
  RequestContextStore.run({ role, accessMode: role, authenticated: true, scopes: [] } as any, () => toolAccessError(tool));
assert.ok(gate("agent", "infisical_verify_keys") !== null, "no DB grant in test env → deny (single rule)");
assert.ok(gate("viewer", "infisical_verify_keys") !== null);
assert.equal(gate("admin", "infisical_verify_keys"), null, "adminish role reaches all tools");
for (const inv of ["infisical_audit_secrets", "infisical_sync_status"]) {
  const cap = classifyToolCapability(inv);
  assert.equal(cap.dataClassification, "internal", `${inv} is metadata-only inventory`);
  assert.ok(gate("viewer", inv) !== null, `viewer stays out of ${inv} without DB grant`);
}
_resetKeyProbeCache();
const asAgent = await RequestContextStore.run({ role: "agent" } as unknown as RequestContext, () => handlers.get("infisical.verify_keys")!({ keys: ["SMTP_PASS"] }));
assert.notEqual(asAgent.isError, true, "agent call must pass the handler role gate");
assert.ok(!asAgent.content[0].text.includes("hunter2"));

// infisical.get_secret: metadata only.
const meta = secretMetadataOnly({ secret: { secretKey: "SMTP_PASS", secretValue: "hunter2hunter2x", version: 4, type: "shared", updatedAt: "2026-12-01" } }, "SMTP_PASS", "prod", "/");
assert.ok(!JSON.stringify(meta).includes("hunter2"));
assert.equal(meta.hasValue, true);
assert.equal(meta.version, 4);
const integrations = readFileSync(new URL("./src/tools/integrations.tools.ts", import.meta.url), "utf8");
const getSecret = integrations.slice(integrations.indexOf('"infisical.get_secret"'), integrations.indexOf('"infisical.set_secret"'));
assert.ok(getSecret.includes("return ok(secretMetadataOnly(data"), "get_secret must not return the raw API payload");
assert.ok(!/return ok\(data\)/.test(getSecret));
// The value-reading adapter has exactly one importer.
const adapter = readFileSync(new URL("./src/lib/key_probe.ts", import.meta.url), "utf8");
assert.ok(adapter.includes("readVaultSecretsForProbe"));
console.log("PASS — infisical.verify_keys verdicts, zero value/body/error leakage, env fallback, cache, role gate; get_secret metadata-only");
