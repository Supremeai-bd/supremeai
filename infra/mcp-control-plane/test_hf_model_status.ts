import assert from "node:assert/strict";
import {
  DEFAULT_HF_MODELS,
  fetchHfModelStatus,
  isValidHfRepoId,
} from "./src/tools/huggingface.tools.js";

async function run(): Promise<void> {
  assert.equal(isValidHfRepoId("njelitltd/tiny-brain-adapter"), true);
  assert.equal(isValidHfRepoId("njelitltd/tiny-brain-minilm"), true);
  assert.equal(isValidHfRepoId("../etc/passwd"), false);
  assert.equal(isValidHfRepoId("no-slash"), false);
  assert.equal(isValidHfRepoId("a/b/c"), false);
  assert.equal(DEFAULT_HF_MODELS.length, 2);

  // 1. Invalid repo_id rejected before network call
  let called = false;
  const bad = await fetchHfModelStatus("../bad", (async () => {
    called = true;
    throw new Error("should not call fetch");
  }) as typeof fetch, "hf_secret_123");
  assert.equal(bad.ok, false);
  assert.equal(called, false);
  assert.ok(!JSON.stringify(bad).includes("hf_secret_123"));

  // 2. Successful fetch parses metadata and never leaks token
  let seenAuth = "";
  const ok = await fetchHfModelStatus(
    "njelitltd/tiny-brain-adapter",
    (async (_url: unknown, init?: RequestInit) => {
      seenAuth = String((init?.headers as Record<string, string>)?.Authorization || "");
      return new Response(
        JSON.stringify({
          private: true,
          sha: "c299aa4a0611223344",
          lastModified: "2026-12-27T00:36:42.000Z",
          downloads: 3,
          siblings: [{ rfilename: "adapter_config.json" }, { rfilename: "adapter_model.safetensors" }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }) as typeof fetch,
    "hf_secret_123",
  );
  assert.equal(seenAuth, "Bearer hf_secret_123");
  assert.equal(ok.ok, true);
  assert.equal(ok.private, true);
  assert.equal(ok.sha, "c299aa4a0611");
  assert.equal(ok.downloads, 3);
  assert.equal(ok.file_count, 2);
  assert.ok(!JSON.stringify(ok).includes("hf_secret_123"));

  // 3. HTTP 401 returns honest error
  const unauth = await fetchHfModelStatus(
    "njelitltd/tiny-brain-minilm",
    (async () => new Response("Unauthorized", { status: 401 })) as typeof fetch,
    undefined,
  );
  assert.equal(unauth.ok, false);
  assert.equal(unauth.error, "http_401");

  console.log("test_hf_model_status: PASS (all assertions)");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
