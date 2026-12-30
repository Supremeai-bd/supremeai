// বাংলা মন্তব্য (২০২৬-১২-৩০): render env names-only টুলে agent role access —
// আসল registered handler-এ, সম্পূর্ণ offline (fetch stub)। প্রমাণ করে:
//   1. agent → render.get_env_var_keys সফল, শুধু নাম (মান কখনো ফেরত নয়);
//   2. agent → render.get_env_vars সফল, {key, hasValue} — মান absent;
//   3. viewer → দুটোতেই assertRenderAccess Forbidden (কোনো HTTP নয়);
//   4. unauthenticated → Forbidden।
import assert from "node:assert/strict";
import { registerRenderTools } from "./src/tools/render.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function main(): Promise<void> {
  const savedKey = process.env.RENDER_API_KEY;
  process.env.RENDER_API_KEY = "offline-fixture-render-key";
  const handlers = await captureTools(registerRenderTools as Parameters<typeof captureTools>[0]);
  const getKeys = handlers.get("render.get_env_var_keys")!;
  const getVars = handlers.get("render.get_env_vars")!;
  assert.ok(getKeys, "render.get_env_var_keys must be registered");
  assert.ok(getVars, "render.get_env_vars must be registered");
  const args = { accountId: "render-primary", serviceId: "srv-test123" };

  try {
    let dispatched = 0;
    await withMockFetch(async () => {
      dispatched += 1;
      return jsonResponse([
        { envVar: { key: "DATABASE_URL", value: "postgres://secret-tab-here" } },
        { envVar: { key: "EMPTY_FLAG", value: "" } },
      ]);
    }, async () => {
      // 1. agent names-only success — no value leaks.
      const keysRes = await runAs("agent", () => getKeys({ ...args }));
      assert.equal(keysRes.isError, undefined, keysRes.content[0]?.text);
      const keys = JSON.parse(keysRes.content[0].text);
      assert.deepEqual(keys, ["DATABASE_URL", "EMPTY_FLAG"]);
      assert.ok(!keysRes.content[0].text.includes("secret-tab-here"), "value must never surface");

      // 2. agent hasValue presence success.
      const varsRes = await runAs("agent", () => getVars({ ...args }));
      assert.equal(varsRes.isError, undefined, varsRes.content[0]?.text);
      assert.deepEqual(JSON.parse(varsRes.content[0].text), [
        { key: "DATABASE_URL", hasValue: true },
        { key: "EMPTY_FLAG", hasValue: false },
      ]);
      assert.ok(!varsRes.content[0].text.includes("secret-tab-here"), "value must never surface");

      // 3. viewer forbidden before any HTTP.
      const before = dispatched;
      for (const h of [getKeys, getVars]) {
        const res = await runAs("viewer", () => h({ ...args }));
        assert.equal(res.isError, true);
        assert.match(res.content[0].text, /Forbidden/);
      }
      assert.equal(dispatched, before, "viewer must not reach the Render API");

      // 4. unauthenticated forbidden.
      const anon = await getKeys({ ...args });
      assert.equal(anon.isError, true);
      assert.match(anon.content[0].text, /Forbidden/);
    });
    console.log("render env names/presence agent access (offline handler) PASS");
  } finally {
    if (savedKey === undefined) delete process.env.RENDER_API_KEY;
    else process.env.RENDER_API_KEY = savedKey;
  }
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
