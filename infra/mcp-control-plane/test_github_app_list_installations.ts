/**
 * V.9 (2027-01-02) — github_app.list_installations: pool listInstallations()
 * live-state honesty (fetch-stubbed, no network, no real credentials).
 *
 * বাংলা মন্তব্য: ephemeral RSA keypair দিয়ে দুটি slot সাজাই — একটি active
 * installation (200), অন্যটি 404। যাচাই: suspended/account সৎভাবে আসে,
 * ব্যর্থ slot error ফিল্ডে (অন্য slot থামে না), আর PEM কোথাও output-এ নেই।
 */
import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import { GitHubAppPool } from "./src/lib/githubAppPool.js";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const pem = privateKey.export({ type: "pkcs8", format: "pem" }) as string;

const env: Record<string, string> = {
  GITHUB_APP_ID: "111001",
  GITHUB_APP_INSTALLATION_ID: "222002",
  GITHUB_APP_PRIVATE_KEY: pem,
  GITHUB_APP_2_ID: "333003",
  GITHUB_APP_2_INSTALLATION_ID: "444004",
  GITHUB_APP_2_PRIVATE_KEY: pem,
};

const requested: string[] = [];
const realFetch = globalThis.fetch;
globalThis.fetch = (async (input: unknown) => {
  const url = String(input);
  requested.push(url);
  if (url.endsWith("/app/installations/222002")) {
    return new Response(
      JSON.stringify({ suspended_at: null, account: { login: "Supremeai-bd" } }),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  }
  return new Response(JSON.stringify({ message: "Not Found" }), { status: 404 });
}) as typeof fetch;

try {
  const pool = new GitHubAppPool(env as NodeJS.ProcessEnv);
  assert.equal(pool.size, 2, "two configured slots");

  const infos = await pool.listInstallations();
  assert.equal(infos.length, 2);

  const [first, second] = infos;
  assert.equal(first.slot, "GITHUB_APP");
  assert.equal(first.installation_id, "222002");
  assert.equal(first.suspended, false, "live active state reported");
  assert.equal(first.account_login, "Supremeai-bd");
  assert.equal(first.error, null);

  assert.equal(second.slot, "GITHUB_APP_2");
  assert.equal(second.error, "http_404", "failed slot reports honest error, does not abort the list");
  assert.equal(second.suspended, null, "unknown state stays null — never fabricated");

  const serialized = JSON.stringify(infos);
  assert.ok(!serialized.includes("PRIVATE KEY"), "PEM header must never appear in output");
  assert.ok(!serialized.includes(pem), "PEM body must never appear in output");
  assert.ok(requested.every((u) => u.startsWith("https://api.github.com/app/installations/")));

  const empty = new GitHubAppPool({} as NodeJS.ProcessEnv);
  assert.equal(empty.size, 0);
  assert.deepEqual(await empty.listInstallations(), [], "unconfigured pool lists empty (tool layer reports configured:false)");
} finally {
  globalThis.fetch = realFetch;
}

console.log("github_app.list_installations (V.9) tests passed");
