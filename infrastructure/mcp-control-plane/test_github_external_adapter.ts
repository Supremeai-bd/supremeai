/**
 * Latency/correctness regression tests for the external GitHub source adapter
 * (#1208): collectRepoHighlights() previously fetched file contents serially,
 * each call re-resolving getRepoInfo()/license/branch that the caller had
 * already resolved once. Offline, no network, no credentials.
 */
import assert from "node:assert/strict";

async function withMockFetch(
  mockFetch: (url: string, init?: { method?: string }) => Promise<Response>,
  run: () => Promise<void>,
): Promise<void> {
  const originalFetch = globalThis.fetch;
  (globalThis as unknown as { fetch: typeof fetch }).fetch = mockFetch as typeof fetch;
  try {
    await run();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

function repoInfoResponse(): Response {
  return new Response(
    JSON.stringify({
      stargazers_count: 10,
      forks_count: 2,
      license: { spdx_id: "MIT" },
      default_branch: "main",
      description: "fixture repo",
    }),
    { status: 200, headers: { "content-type": "application/json" } },
  );
}

function treeResponse(paths: string[]): Response {
  return new Response(
    JSON.stringify({ tree: paths.map((p) => ({ path: p, type: "blob", size: 100 })) }),
    { status: 200, headers: { "content-type": "application/json" } },
  );
}

function fileContentResponse(text: string): Response {
  return new Response(
    JSON.stringify({ path: "fixture", sha: "abc123", size: text.length, content: Buffer.from(text).toString("base64"), encoding: "base64" }),
    { status: 200, headers: { "content-type": "application/json" } },
  );
}

async function run(): Promise<void> {
  console.log("Running GitHub external adapter latency/correctness tests (#1208)...");

  // 1. getRepoInfo is resolved exactly once per collectRepoHighlights call,
  //    not once per file (the redundant-round-trip finding from #1208).
  {
    const { collectRepoHighlights } = await import("./src/adapters/github/external.js");
    let repoInfoFetchCount = 0;
    await withMockFetch(
      async (url: string) => {
        if (url.includes("/git/trees/")) return treeResponse(["src/a.ts", "src/b.ts", "src/c.ts"]);
        if (url.includes("/contents/")) return fileContentResponse("const x = 1;\n");
        repoInfoFetchCount++;
        return repoInfoResponse();
      },
      async () => {
        await collectRepoHighlights({ owner: "octo", repo: "demo" }, 10);
      },
    );
    assert.equal(repoInfoFetchCount, 1, "getRepoInfo must resolve exactly once per collectRepoHighlights call, not once per file");
  }
  console.log("  ✅ getRepoInfo resolved once, not per-file");

  // 2. File content fetches run concurrently (bounded), not strictly sequentially.
  {
    const { collectRepoHighlights } = await import("./src/adapters/github/external.js");
    let inFlight = 0;
    let maxConcurrent = 0;
    const releaseFns: Array<() => void> = [];

    await withMockFetch(
      async (url: string) => {
        if (url.includes("/git/trees/")) return treeResponse(["a.ts", "b.ts", "c.ts", "d.ts"]);
        if (url.includes("/contents/")) {
          inFlight++;
          maxConcurrent = Math.max(maxConcurrent, inFlight);
          await new Promise<void>((resolve) => releaseFns.push(resolve));
          inFlight--;
          return fileContentResponse("x".repeat(40));
        }
        return repoInfoResponse();
      },
      async () => {
        const pending = collectRepoHighlights({ owner: "octo", repo: "demo" }, 4);
        // Give the event loop a tick to let all concurrent fetches start.
        await new Promise((r) => setTimeout(r, 20));
        releaseFns.forEach((fn) => fn());
        await pending;
      },
    );
    assert.ok(maxConcurrent >= 2, `expected concurrent file fetches, saw max concurrency ${maxConcurrent}`);
  }
  console.log("  ✅ file-content fetches overlap (bounded concurrency), not purely sequential");

  // 3. readExternalFile still handles a regular file and a directory listing
  //    correctly after being refactored to delegate to fetchFileContentOnly().
  await withMockFetch(
    async (url: string) => {
      if (url.includes("/contents/dir")) {
        return new Response(JSON.stringify([{ name: "x.ts", path: "dir/x.ts", type: "file" }]), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.includes("/contents/")) return fileContentResponse("hello world\n");
      return repoInfoResponse();
    },
    async () => {
      const { readExternalFile } = await import("./src/adapters/github/external.js");
      const file = (await readExternalFile({ owner: "octo", repo: "demo" }, "src/a.ts")) as { content: string; path: string };
      assert.equal(file.content, "hello world\n");
      const dir = (await readExternalFile({ owner: "octo", repo: "demo" }, "dir")) as { isDirectory: boolean; entries: unknown[] };
      assert.equal(dir.isDirectory, true);
      assert.equal(dir.entries.length, 1);
    },
  );
  console.log("  ✅ readExternalFile: regular file and directory listing both still correct");

  console.log("All GitHub external adapter tests passed.");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
