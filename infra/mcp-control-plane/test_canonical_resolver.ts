import assert from "node:assert/strict";
import { resolveServiceTarget, resolveServiceIdentity, loadAuthoritativeServices, findServiceRegistryPath, listResolvableServiceNames } from "./src/diagnostics/service_manifest.js";
import { pingRedis } from "./src/adapters/redis/index.js";
import { probeServiceDependencies, probeSchemaParity } from "./src/diagnostics/dependency_graph.js";

// বাংলা মন্তব্য (#1596): hermetic — CI-তে production URL ping করে free Render instance
// জাগানো নয়। লাইভ যাচাই চাইলে CANONICAL_RESOLVER_LIVE=1।
if (!process.env.CANONICAL_RESOLVER_LIVE) {
  globalThis.fetch = (async () => {
    throw new TypeError("network disabled in hermetic test");
  }) as typeof fetch;
}

async function runTests() {
  console.log("Running Canonical Resolver & Diagnostic Fidelity Verification...");

  // 1. One Canonical Service Resolver - core target resolution
  const core = resolveServiceTarget("core");
  assert.ok(core, "core target must be resolved");
  assert.equal(core.name, "core");
  assert.equal(core.renderAccountId, "render-primary");
  assert.ok(core.runtimeUrl && core.runtimeUrl.includes("supremeai-primary"), "core runtimeUrl must be non-empty and valid");
  assert.ok(core.renderServiceId && core.renderServiceId.startsWith("srv-"), "core renderServiceId must be valid srv- ID");

  const coreIdentity = resolveServiceIdentity("core");
  assert.ok(coreIdentity, "core identity must be resolved");
  assert.equal(coreIdentity.verified, true, `core identity must be verified: ${coreIdentity.verificationError}`);
  assert.ok(["registry", "env", "default"].includes(coreIdentity.source));

  // 2. Alias resolution
  const primaryAlias = resolveServiceTarget("primary");
  assert.ok(primaryAlias, "primary alias must resolve to core");
  assert.equal(primaryAlias.name, "core");

  const apiTarget = resolveServiceTarget("backend-api");
  assert.ok(apiTarget, "backend-api alias must resolve to api");
  assert.equal(apiTarget.name, "api");
  assert.equal(apiTarget.renderAccountId, "render-api");
  assert.ok(apiTarget.runtimeUrl && apiTarget.runtimeUrl.includes("supremeai-api"));

  // ── #3147 (লাইভ-অডিট Fix 1): টাওয়ারের observe-tools যে render-* আইডি ফেরায়, সেগুলোই resolve হবে ──
  // লাইভ-প্রমাণ: system_health/resources_dashboard "render-primary" ইত্যাদি ফেরালে এজেন্ট
  // ডায়াগনস্টিকে ওই নাম পাস করে — আগে SERVICE_NOT_MAPPED-এ মরত, এখন canonical target পায়।
  assert.equal(resolveServiceTarget("render-primary")?.name, "core", "render-primary → core");
  assert.equal(resolveServiceTarget("render-mcp-green")?.name, "mcp_green", "render-mcp-green → mcp_green");
  assert.equal(resolveServiceTarget("render-mcp")?.name, "mcp", "render-mcp → mcp");
  assert.equal(resolveServiceTarget("render-api")?.name, "api", "render-api → api");
  assert.equal(resolveServiceTarget("render-worker")?.name, "worker", "render-worker → worker");
  assert.equal(resolveServiceTarget("render-scraper")?.name, "scraper", "render-scraper → scraper");
  assert.equal(resolveServiceTarget("render-brain")?.name, "brain", "render-brain → brain");
  assert.equal(resolveServiceTarget("render-browser")?.name, "browser", "render-browser → browser");
  assert.equal(resolveServiceTarget("mcp-green")?.name, "mcp_green", "mcp-green → mcp_green (kebab)");
  const mcpBlue = resolveServiceTarget("mcp_blue");
  assert.ok(mcpBlue, "mcp_blue resolves (registry slot entry)");
  assert.equal(mcpBlue.renderAccountId, "render-mcp", "mcp_blue uses the render-mcp account (ACCOUNT_MAP fix)");
  assert.equal(resolveServiceTarget("render-mcp-blue")?.renderAccountId, "render-mcp", "render-mcp-blue → blue slot account");
  const mcpGreenAccount = resolveServiceTarget("mcp_green")?.renderAccountId;
  assert.equal(mcpGreenAccount, "render-mcp-green", "mcp_green uses the render-mcp-green account (ACCOUNT_MAP fix)");
  assert.equal(resolveServiceTarget("render-nonexistent-xyz"), null, "অজানা নাম null — কখনো guessed target নয়");

  // ── #3147: SERVICE_NOT_MAPPED এররে বৈধ-নামের তালিকা — এজেন্ট self-correct করতে পারবে ──
  const names = listResolvableServiceNames();
  for (const expectedName of ["core", "mcp_green", "render-primary", "render-mcp-green", "backend-api", "tiny-brain"]) {
    assert.ok(names.includes(expectedName), `validServices must list ${expectedName}`);
  }

  // 3. Container-safety: even if registry file path was mocked as missing, defaults hold
  const catalog = loadAuthoritativeServices();
  assert.ok(catalog.core, "catalog must contain core");
  assert.ok(catalog.api, "catalog must contain api");
  assert.ok(catalog.worker, "catalog must contain worker");
  assert.ok(catalog.mcp, "catalog must contain mcp");
  assert.ok(catalog.scraper, "catalog must contain scraper");
  assert.ok(catalog.brain, "catalog must contain brain");

  // 4. Redis normalized probe
  // বাংলা মন্তব্য (#1596): CI/offline-এ Redis credential নেই — তখন pingRedis-এর একমাত্র
  // গ্রহণযোগ্য আচরণ স্পষ্ট "No Redis configuration" error; অন্য যেকোনো error এখনো লাল।
  let redisConfigured = true;
  try {
    const redisRes = await pingRedis();
    assert.ok(redisRes.status === "healthy" || redisRes.status === "fail", "Redis ping status must be healthy or fail");
    assert.ok(typeof redisRes.probe === "string", "Redis probe must be a string");
    assert.ok(typeof redisRes.latencyMs === "number", "Redis latencyMs must be a number");
  } catch (err) {
    assert.match(String((err as Error).message), /No Redis configuration found/);
    redisConfigured = false;
    console.log("[4] Redis not configured — live ping assertions skipped (documented env-skip)");
  }

  // 5. Dependency graph resolution for backend-api
  const depReport = await probeServiceDependencies("backend-api");
  assert.equal(depReport.service, "backend-api");
  const coreDep = depReport.dependencies.find((d) => d.id === "core");
  assert.ok(coreDep, "core must be in backend-api dependencies");
  assert.notEqual(coreDep.error, "No runtime URL configured for service: core", "core must resolve runtime URL");

  const redisDep = depReport.dependencies.find((d) => d.id === "redis");
  assert.ok(redisDep, "redis must be in backend-api dependencies");
  if (redisConfigured) {
    assert.notEqual(redisDep.error, "Redis ping failed", "redis probe must not fail when PONG is returned");
  }

  // 6. Supabase schema parity does not falsely report migration breach when unverified
  const schemaParity = await probeSchemaParity("api");
  assert.ok(schemaParity, "schema parity check must return result");
  assert.ok(["pass", "unknown", "fail"].includes(schemaParity.status));
  if (schemaParity.status === "unknown") {
    assert.ok(
      schemaParity.explanation.includes("unverified") ||
      schemaParity.explanation.includes("inconclusive") ||
      schemaParity.explanation.includes("unauthorized"),
      "unverified schema must give clear non-migration reason",
    );
  }

  console.log("Canonical Resolver & Diagnostic Fidelity Verification passed successfully!");
}

runTests().catch((err) => {
  console.error("Test failure:", err);
  process.exit(1);
});
