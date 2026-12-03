/**
 * #1168 — github_* MCP tools (via adapters/github/index.ts getAccountConfig)
 * must fall back to the GitHub App installation token when no static PAT is
 * configured, matching the bridge_* tools' existing behavior (app_token.ts).
 *
 * Offline except for a mocked globalThis.fetch (no real network, no real
 * credentials) -- an ephemeral RSA keypair is generated in-process for the
 * App-JWT signing step (signAppJwt uses real RS256 crypto, so a syntactically
 * valid PEM is required; the keypair never leaves this process).
 */
import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import { getAccountConfig, resolveGitHubBaseUrl } from "./src/adapters/github/index.js";
import { resetGitHubAppTokenCache } from "./src/adapters/github/app_token.js";

const STATIC_PAT_KEYS = [
  "GITHUB_TOKEN",
  "GH_TOKEN",
  "GITHUB_PAT",
  "GITHUB_PAT_PAYKARIBAZARONLINE",
  "OPEN_SYNC_PAT",
  "SYNC_PAT",
  "SELF_HEAL_PAT",
] as const;
const APP_KEYS = ["GITHUB_APP_ID", "GITHUB_APP_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY"] as const;

function snapshotEnv(keys: readonly string[]): Map<string, string | undefined> {
  const snap = new Map<string, string | undefined>();
  for (const k of keys) snap.set(k, process.env[k]);
  return snap;
}

function restoreEnv(snap: Map<string, string | undefined>): void {
  for (const [k, v] of snap) {
    if (v === undefined) delete process.env[k];
    else process.env[k] = v;
  }
}

async function withMockFetch(mockFetch: typeof fetch, run: () => Promise<void>): Promise<void> {
  const original = globalThis.fetch;
  globalThis.fetch = mockFetch;
  try {
    await run();
  } finally {
    globalThis.fetch = original;
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

async function run(): Promise<void> {
  console.log("Running GitHub App-token fallback tests (#1168)...");

  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs1", format: "pem" },
    publicKeyEncoding: { type: "pkcs1", format: "pem" },
  });

  const allKeys = [...STATIC_PAT_KEYS, ...APP_KEYS];
  const snap = snapshotEnv(allKeys);
  for (const k of STATIC_PAT_KEYS) delete process.env[k];
  resetGitHubAppTokenCache();

  try {
    // 1. No static PAT, valid App credentials configured -> falls back to the
    //    App installation token minter, reports tokenSource "app".
    process.env.GITHUB_APP_ID = "123456";
    process.env.GITHUB_APP_INSTALLATION_ID = "987654";
    process.env.GITHUB_APP_PRIVATE_KEY = privateKey;

    let mintCalled = false;
    await withMockFetch(
      (async (url: string) => {
        if (String(url).includes("/app/installations/987654/access_tokens")) {
          mintCalled = true;
          return jsonResponse(
            { token: "ghs_minted_app_token_fixture", expires_at: new Date(Date.now() + 3600_000).toISOString() },
            201,
          );
        }
        return jsonResponse({}, 404);
      }) as typeof fetch,
      async () => {
        const cfg = await getAccountConfig("github-primary");
        assert.equal(cfg.tokenSource, "app");
        assert.equal(cfg.apiKey, "ghs_minted_app_token_fixture");
      },
    );
    assert.equal(mintCalled, true, "the App installation-token endpoint must actually be called when no static PAT is configured");
    console.log("  ✅ falls back to the App installation token when no static PAT is configured");

    // 2. A static PAT takes priority -- the App minter must never even be
    //    invoked (zero extra network cost when a PAT is already configured).
    resetGitHubAppTokenCache();
    process.env.GITHUB_TOKEN = "ghp_static_pat_fixture";
    let mintCalledAgain = false;
    await withMockFetch(
      (async (url: string) => {
        if (String(url).includes("access_tokens")) mintCalledAgain = true;
        return jsonResponse({}, 404);
      }) as typeof fetch,
      async () => {
        const cfg = await getAccountConfig("github-primary");
        assert.equal(cfg.tokenSource, "pat");
        assert.equal(cfg.apiKey, "ghp_static_pat_fixture");
      },
    );
    assert.equal(mintCalledAgain, false, "App token minting must not be attempted when a static PAT is already configured");
    console.log("  ✅ a configured static PAT takes priority and the App minter is never invoked");
    delete process.env.GITHUB_TOKEN;

    // 3. Neither a static PAT nor App credentials -> fails honestly (never a
    //    silent empty/unauthenticated token).
    resetGitHubAppTokenCache();
    delete process.env.GITHUB_APP_ID;
    delete process.env.GITHUB_APP_PRIVATE_KEY;
    await assert.rejects(() => getAccountConfig("github-primary"), /Missing GitHub Token/);
    console.log("  ✅ fails honestly (throws) when neither a static PAT nor App credentials are configured");

    // 4. resolveGitHubBaseUrl stays fully synchronous and needs no credentials
    //    at all (used by GitHubGuardianClient.repo()).
    const baseUrl = resolveGitHubBaseUrl("github-primary");
    assert.equal(baseUrl, "https://api.github.com/repos/Supremeai-bd/supremeai");
    console.log("  ✅ resolveGitHubBaseUrl resolves synchronously without any credential");
  } finally {
    restoreEnv(snap);
    resetGitHubAppTokenCache();
  }

  console.log("All GitHub App-token fallback tests passed.");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
