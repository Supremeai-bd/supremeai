/**
 * Unit tests for the #1250 path-relevance fix in parity.tools.ts.
 *
 * বাংলা: #1250-এ পাওয়া গিয়েছিল system_parity_audit raw git-SHA মিল/অমিল দেখে
 * drift_detected রিপোর্ট করত — কিন্তু এই প্রজেক্টের ডিপ্লয়-প্ল্যানার
 * (scripts/ci/plan_render_deploys.py) ইচ্ছাকৃতভাবে path-filtered: একটি সার্ভিস
 * নিজের watch_paths-এ কোনো পরিবর্তন না থাকলে রিডিপ্লয় পায় না, যা সঠিক আচরণ
 * (Render free-tier বিল্ড-মিনিট সাশ্রয়)। অডিটর সেটা জানত না, তাই প্রতিটি
 * "irrelevant" কমিটকে মিথ্যা P0 বানাত। এই টেস্ট দুটো জিনিস পিন করে:
 *   ১. globToRegExp/pathMatchesAnyGlob Python-এর fnmatch.fnmatchcase-এর হুবহু
 *      আয়না (ডিপ্লয়ার ও অডিটর কখনো দুই সিদ্ধান্তে পৌঁছাবে না) — ফিক্সচার
 *      সরাসরি `python3 -c "from fnmatch import fnmatchcase; ..."` দিয়ে তৈরি।
 *   ২. fetchChangedFiles fail-closed আচরণ বজায় রাখে (API ব্যর্থ/ট্রাঙ্কেটেড
 *      হলে null, কখনো "কিছুই বদলায়নি" অনুমান করে না)।
 */
import assert from "node:assert/strict";
import { loadAuthoritativeServices } from "./src/diagnostics/service_manifest.js";
import {
  globToRegExp,
  pathMatchesAnyGlob,
  pathIsRelevant,
  fetchChangedFiles,
  isDeployableCommitMessage,
  resolveLastDeployableSha,
} from "./src/tools/parity.tools.js";

// Fixture generated verbatim from:
//   python3 -c "from fnmatch import fnmatchcase; print(fnmatchcase(path, pattern))"
// for every (path, pattern) pair below — see PR #1250 description for the raw output.
const FNMATCH_FIXTURE: Array<[path: string, pattern: string, expected: boolean]> = [
  ["gateway/services/rbac.py", "gateway/**", true],
  ["gateway/a/b/c.py", "gateway/**", true],
  ["core/contracts/canonical.py", "core/**", true],
  ["config/routing_policy_v2.yaml", "config/routing_policy*", true],
  ["render.yaml", "render.yaml", true],
  ["somethingelse.py", "gateway/**", false],
  ["docs/generated/architecture_gap_map.json", "core/**", false],
  ["scripts/lib/retry.py", "scripts/lib/**", true],
  ["scripts/lib/render_client.py", "scripts/lib/render_client.py", true],
  ["mcp.json", "mcp.json", true],
  ["infrastructure/mcp-control-plane/src/index.ts", "infrastructure/mcp-control-plane/**", true],
  ["browser/web_scraper.py", "browser/**", true],
  ["tests/ci/test_foo.py", "scripts/ci/**", false],
  [".github/workflows/ci.yml", ".github/**", true],
];

function testGlobMatchesFnmatchcase(): void {
  for (const [path, pattern, expected] of FNMATCH_FIXTURE) {
    const actual = globToRegExp(pattern).test(path);
    assert.equal(actual, expected, `globToRegExp("${pattern}").test("${path}") expected ${expected}, got ${actual}`);
  }
}

function testPathMatchesAnyGlob(): void {
  const watchPaths = ["gateway/**", "config/routing_policy*", "render.yaml"];
  assert.equal(pathMatchesAnyGlob("gateway/services/rbac.py", watchPaths), true);
  assert.equal(pathMatchesAnyGlob("docs/README.md", watchPaths), false);
  assert.equal(pathMatchesAnyGlob("render.yaml", watchPaths), true);
  // The exact case that caused #1250's false P0 for `api`: the only recent
  // commits touched .agents/** and MCP config, neither in api's watch_paths.
  assert.equal(pathMatchesAnyGlob(".agents/notes.md", watchPaths), false);

  const mcpWatchPaths = ["infrastructure/mcp-control-plane/**", "scripts/runtime/infisical_bootstrap.py", "render.yaml"];
  const mcpExcludePaths = [
    "infrastructure/mcp-control-plane/test_*.ts",
    "infrastructure/mcp-control-plane/test/**",
    "infrastructure/mcp-control-plane/*.md",
    "infrastructure/mcp-control-plane/**/*.md",
  ];
  assert.equal(pathIsRelevant("infrastructure/mcp-control-plane/src/index.ts", mcpWatchPaths, mcpExcludePaths), true);
  assert.equal(pathIsRelevant("infrastructure/mcp-control-plane/test_registry.ts", mcpWatchPaths, mcpExcludePaths), false);
  assert.equal(pathIsRelevant("infrastructure/mcp-control-plane/test/test_semantic_router.ts", mcpWatchPaths, mcpExcludePaths), false);
  assert.equal(pathIsRelevant("infrastructure/mcp-control-plane/docs/FEDERATION.md", mcpWatchPaths, mcpExcludePaths), false);
  assert.equal(pathIsRelevant("infrastructure/mcp-control-plane/README.md", mcpWatchPaths, mcpExcludePaths), false);

  const targets = loadAuthoritativeServices();
  assert.deepEqual(targets.api.watchPaths, ["gateway/**", "render.yaml", "scripts/runtime/infisical_bootstrap.py"]);
  assert.deepEqual(targets.api.excludePaths, ["scripts/lib/render_client.py", "gateway/tests/**"]);
  assert.deepEqual(targets.mcp.watchPaths, mcpWatchPaths);
  assert.deepEqual(targets.mcp.excludePaths, mcpExcludePaths);
}

async function testFetchChangedFilesSameSha(): Promise<void> {
  // base === head (case-insensitively) must short-circuit to an empty diff
  // without a network call — no fetch stub installed, so a real call here
  // would throw/hang if the short-circuit were missing.
  const result = await fetchChangedFiles("Supremeai-bd/supremeai", "tok", "ABCDEF1", "abcdef1");
  assert.deepEqual(result, []);
}

async function testFetchChangedFilesMissingArgsFailsClosed(): Promise<void> {
  assert.equal(await fetchChangedFiles("", "tok", "a", "b"), null);
  assert.equal(await fetchChangedFiles("repo", "", "a", "b"), null);
  assert.equal(await fetchChangedFiles("repo", "tok", "", "b"), null);
}

async function testFetchChangedFilesHttpFailureIsNullNotEmpty(): Promise<void> {
  const originalFetch = globalThis.fetch;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async () =>
    new Response("rate limited", { status: 403 })) as typeof fetch;
  try {
    const result = await fetchChangedFiles("Supremeai-bd/supremeai", "tok", "aaa1111", "bbb2222");
    assert.equal(result, null, "an API failure must report null (undetermined), never [] (nothing changed) - fail-closed");
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

async function testFetchChangedFilesLargeDiffFailsClosed(): Promise<void> {
  // বাংলা মন্তব্য: ৩০০+ ফাইলের compare রেসপন্স GitHub ট্রাঙ্কেট করতে পারে —
  // অসম্পূর্ণ তালিকাকে "প্রাসঙ্গিক কিছু নেই" ভাবলে সাইলেন্ট ফলস-নেগেটিভ হবে।
  const originalFetch = globalThis.fetch;
  const manyFiles = Array.from({ length: 300 }, (_, i) => ({ filename: `file${i}.py` }));
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async () =>
    new Response(JSON.stringify({ files: manyFiles }), { status: 200, headers: { "content-type": "application/json" } })) as typeof fetch;
  try {
    const result = await fetchChangedFiles("Supremeai-bd/supremeai", "tok", "aaa1111", "bbb2222");
    assert.equal(result, null, "a possibly-truncated file list must fail closed (null), not report an incomplete list as the truth");
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

async function testFetchChangedFilesHappyPath(): Promise<void> {
  const originalFetch = globalThis.fetch;
  let requestedUrl = "";
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async (input: unknown) => {
    requestedUrl = String(input);
    return new Response(
      JSON.stringify({ files: [{ filename: ".agents/notes.md" }, { filename: "mcp.json" }] }),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  }) as typeof fetch;
  try {
    const result = await fetchChangedFiles("Supremeai-bd/supremeai", "tok", "aaa1111", "bbb2222");
    assert.deepEqual(result, [".agents/notes.md", "mcp.json"]);
    assert.equal(requestedUrl, "https://api.github.com/repos/Supremeai-bd/supremeai/compare/aaa1111...bbb2222");
    // This is the exact #1250 scenario: api's watch_paths (gateway/**) do not
    // overlap this changed-file set, so it must resolve as not-relevant.
    assert.equal(pathMatchesAnyGlob(result![0], ["gateway/**"]), false);
    assert.equal(pathMatchesAnyGlob(result![1], ["gateway/**"]), false);
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

// ── #1054: [skip ci] অটো-কমিট HEAD সরায় → স্থায়ী ভুয়া drift ─────────────
function testSkipCiMessageDetection(): void {
  // #1054-এর লাইভ নিদর্শন — এই বার্তাই main HEAD দখল করে রেখেছিল
  assert.equal(
    isDeployableCommitMessage("chore(ci): auto-regenerate architecture gap baseline [skip ci]"),
    false,
    "skip-ci auto-commits must never be the parity baseline",
  );
  assert.equal(isDeployableCommitMessage("chore(ci): baseline [CI SKIP]"), false, "marker match is case-insensitive");
  assert.equal(isDeployableCommitMessage("feat(gateway): real-time sync hub on /api/v1/sync"), true);
  assert.equal(isDeployableCommitMessage(""), true, "empty message cannot prove a skip — deployable");
  assert.equal(
    isDeployableCommitMessage("fix: mentions skip ci without brackets"),
    true,
    "bare prose without bracketed markers must not match",
  );
}

async function testResolveLastDeployableShaSkipsAutoCommit(): Promise<void> {
  // #1054-এর হুবহু টাইমলাইন: HEAD = [skip ci] অটো-কমিট, এক কমিট পিছনে
  // ডিপ্লয়েড ফিচার কমিট — বেসলাইন হবে সেটিই
  const originalFetch = globalThis.fetch;
  let requestedUrl = "";
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async (input: unknown) => {
    requestedUrl = String(input);
    return new Response(
      JSON.stringify([
        { sha: "abd04966ffffffffffffffffffffffffffffffff", commit: { message: "chore(ci): auto-regenerate architecture gap baseline [skip ci]" } },
        { sha: "dc7d85b8ffffffffffffffffffffffffffffffff", commit: { message: "feat(gateway): real-time sync hub on /api/v1/sync" } },
      ]),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  }) as typeof fetch;
  try {
    const resolved = await resolveLastDeployableSha("Supremeai-bd/supremeai", "tok", "abd04966");
    assert.ok(resolved, "a deployable commit exists one hop below HEAD");
    assert.ok(resolved.sha.startsWith("dc7d85b8"), `baseline must be the feature commit, got ${resolved.sha}`);
    assert.deepEqual(resolved.skippedCommits, ["abd0496"], "the skipped auto-commit is reported for transparency (7-char short sha)");
    assert.ok(requestedUrl.includes("/commits?sha=abd04966"), requestedUrl);
    assert.ok(requestedUrl.includes("per_page=30"), requestedUrl);
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

async function testResolveLastDeployableShaHeadDeployable(): Promise<void> {
  const originalFetch = globalThis.fetch;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async () =>
    new Response(
      JSON.stringify([{ sha: "abc1234ffffffffffffffffffffffffffffffff", commit: { message: "feat: normal commit" } }]),
      { status: 200, headers: { "content-type": "application/json" } },
    )) as typeof fetch;
  try {
    const resolved = await resolveLastDeployableSha("Supremeai-bd/supremeai", "tok", "abc1234");
    assert.ok(resolved);
    assert.ok(resolved.sha.startsWith("abc1234"), "deployable HEAD is returned as-is");
    assert.deepEqual(resolved.skippedCommits, []);
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

async function testResolveLastDeployableShaAllSkippedFailsHonest(): Promise<void> {
  const originalFetch = globalThis.fetch;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async () =>
    new Response(
      JSON.stringify([
        { sha: "aaa1111ffffffffffffffffffffffffffffffff", commit: { message: "chore: baseline [skip ci]" } },
        { sha: "bbb2222ffffffffffffffffffffffffffffffff", commit: { message: "chore: baseline2 [ci skip]" } },
      ]),
      { status: 200, headers: { "content-type": "application/json" } },
    )) as typeof fetch;
  try {
    const resolved = await resolveLastDeployableSha("Supremeai-bd/supremeai", "tok", "aaa1111");
    assert.equal(resolved, null, "all-skip history refuses to invent a baseline (caller keeps HEAD — old behavior)");
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
}

async function testResolveLastDeployableShaFailureHonest(): Promise<void> {
  const originalFetch = globalThis.fetch;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = (async () =>
    new Response("rate limited", { status: 403 })) as typeof fetch;
  try {
    assert.equal(
      await resolveLastDeployableSha("Supremeai-bd/supremeai", "tok", "aaa1111"),
      null,
      "API failure returns null — caller falls back to HEAD (no invented baseline)",
    );
  } finally {
    (globalThis as unknown as { fetch: typeof fetch }).fetch = originalFetch;
  }
  // missing args short-circuit
  assert.equal(await resolveLastDeployableSha("", "tok", "abc"), null);
  assert.equal(await resolveLastDeployableSha("Supremeai-bd/supremeai", "", ""), null);
}

async function main(): Promise<void> {
  console.log("Running #1250 path-relevance tests...");
  testGlobMatchesFnmatchcase();
  testPathMatchesAnyGlob();
  await testFetchChangedFilesSameSha();
  await testFetchChangedFilesMissingArgsFailsClosed();
  await testFetchChangedFilesHttpFailureIsNullNotEmpty();
  await testFetchChangedFilesLargeDiffFailsClosed();
  await testFetchChangedFilesHappyPath();
  console.log("Running #1054 deployable-baseline tests...");
  testSkipCiMessageDetection();
  await testResolveLastDeployableShaSkipsAutoCommit();
  await testResolveLastDeployableShaHeadDeployable();
  await testResolveLastDeployableShaAllSkippedFailsHonest();
  await testResolveLastDeployableShaFailureHonest();
  console.log("✅ All #1250 path-relevance + #1054 deployable-baseline tests PASSED!");
}

main().catch((err) => {
  console.error("Test failed:", err);
  process.exit(1);
});
