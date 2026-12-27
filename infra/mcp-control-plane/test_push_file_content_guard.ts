// বাংলা মন্তব্য (#2911): github.push_file content-এনকোডিং গার্ড — সম্পূর্ণ offline (fetch stub)।
// প্রমাণ করে:
//   1. আগে-এনকোড-করা base64-টেক্সট push fail-closed (স্পষ্ট বার্তা, কোনো HTTP PUT নয়);
//   2. একই কনটেন্ট content_encoding: 'base64' ঘোষণা করলে সঠিকভাবে PUT হয় (হোয়াইটস্পেস-ছাঁটা);
//   3. সাধারণ মাল্টি-লাইন টেক্সট/কোড আগের মতোই যায় (regression guard);
//   4. content_encoding='base64' কিন্তু অবৈধ base64 → fail-closed;
//   5. HITL-gated লেখার আগেই গার্ড চলে (বিকৃত কনটেন্টে অনুমোদন-প্রবাহ নয়)।
import assert from "node:assert/strict";
import {
  looksLikeDoubleEncodedBase64,
  registerIntegrationTools,
} from "./src/tools/integrations.tools.js";
import { captureTools, withMockFetch, jsonResponse } from "./test_integration_harness.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

// ── পিওর শনাক্তকারী ──────────────────────────────────────────────────────────
// বাস্তব ইনসিডেন্ট-আকৃতি: একটি লম্বা টেক্সট-ফাইলের এনকোড-করা base64 (প্রমাণ: #2911-এর ৪ কমিট)
const longText =
  ("#!/usr/bin/env python3\n# বাংলা মন্তব্য: এটি একটি বাস্তব ইস্যু-ফিক্স ফাইল\n" +
    "print('hello world from a real fix file')\n").repeat(6);
const longB64 = Buffer.from(longText, "utf8").toString("base64");
assert.ok(longB64.length >= 64, "fixture must exceed the small-string threshold");
assert.equal(
  looksLikeDoubleEncodedBase64(longB64),
  true,
  "pre-encoded base64 text must be detected",
);

// সাধারণ কনটেন্ট — কখনো ধরা হবে না (false-positive সীমানা)
const plainSamples: string[] = [
  longText,                                        // মাল্টি-লাইন টেক্সট/কোড
  '{"tiers":{"free":{"monthly_credits_usd":0}}}',  // JSON
  "const x = (a, b) => a + b; export default x;",  // পাংচুয়েশন-যুক্ত এক-লাইন কোড
  "aGVsbG8gd29ybGQK",                              // ছোট base64 (<64 অক্ষর) — অবাধ
  "v1.2+beta=ok",                                  // ছোট স্ট্রিং যা base64-বর্ণমালায় বসে — অবাধ
  "a long single-line sentence with spaces that exceeds sixty four characters for the boundary check", // স্পেস → বর্ণমালা-টেস্ট ব্যর্থ — অবাধ
];
for (const s of plainSamples) {
  assert.equal(
    looksLikeDoubleEncodedBase64(s),
    false,
    `plain content must not be flagged: ${s.slice(0, 40)}...`,
  );
}

// বাইনারি-ডিকোড হওয়া base64 (ডিকোড-পরে টেক্সট-সদৃশ নয়) — ধরা হবে না
const binaryB64 = Buffer.from(
  Uint8Array.from({ length: 256 }, (_, i) => (i * 7 + 1) & 0xff),
).toString("base64");
assert.equal(
  looksLikeDoubleEncodedBase64(binaryB64),
  false,
  "binary-decoded base64 must not be flagged",
);

// অবৈধ base64 — strict round-trip ব্যর্থ → গার্ড-আকৃতি নয়
assert.equal(looksLikeDoubleEncodedBase64("A".repeat(80) + "!"), false, "non-alphabet char breaks the shape");
assert.equal(looksLikeDoubleEncodedBase64("!".repeat(80)), false);
console.log("push_file content guard (pure) PASS");

// ── registered handler, offline ─────────────────────────────────────────────
async function handlerTests(): Promise<void> {
  const saved = { token: process.env.GITHUB_TOKEN, mode: process.env.TOWER_PUSH_FILE_HITL };
  process.env.GITHUB_TOKEN = "offline-fixture-token";
  delete process.env.TOWER_PUSH_FILE_HITL;
  const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
  const push = handlers.get("github.push_file")!;
  assert.ok(push, "github.push_file must be registered");
  const contentsUrl = (path: string) =>
    `https://api.github.com/repos/Supremeai-bd/supremeai/contents/${path}`;

  try {
    let dispatched: string[] = [];
    let lastBody: Record<string, unknown> = {};
    await withMockFetch(async (input, init) => {
      assert.equal(init?.method, "PUT");
      dispatched.push(String(input));
      lastBody = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      return jsonResponse({ content: { path: "ok" } });
    }, async () => {
      // 1. আগে-এনকোড-করা base64 টেক্সট → fail-closed, কোনো HTTP নয়
      const bad = await runAs("agent", () =>
        push({ owner: "Supremeai-bd", repo: "supremeai", message: "m", path: "docs/a.md", branch: "agent/9-docs", content: longB64 }));
      assert.equal(bad.isError, true, "double-encoded base64 must fail closed");
      assert.match(bad.content[0].text, /plain UTF-8, not base64-encoded text/);
      assert.deepEqual(dispatched, [], "no HTTP write for corrupted content");

      // 2. একই কনটেন্ট explicit content_encoding='base64' → PUT, body-তে ঘোষিত base64
      const explicit = await runAs("agent", () =>
        push({ owner: "Supremeai-bd", repo: "supremeai", message: "m", path: "docs/a.b64", branch: "agent/9-docs", content: longB64, contentEncoding: "base64" }));
      assert.equal(explicit.isError, undefined, explicit.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl("docs/a.b64")]);
      assert.equal(lastBody.content, longB64, "base64 mode writes the declared base64 as-is");

      // 3. সাধারণ টেক্সট → আগের মতোই (regression): আমাদের utf8→base64 এনকোডিং
      dispatched = [];
      const plain = await runAs("agent", () =>
        push({ owner: "Supremeai-bd", repo: "supremeai", message: "m", path: "docs/a.md", branch: "agent/9-docs", content: "hello\nworld" }));
      assert.equal(plain.isError, undefined, plain.content[0]?.text);
      assert.deepEqual(dispatched, [contentsUrl("docs/a.md")]);
      assert.equal(lastBody.content, Buffer.from("hello\nworld", "utf8").toString("base64"));

      // 4. content_encoding='base64' কিন্তু অবৈধ base64 → fail-closed
      const invalid = await runAs("agent", () =>
        push({ owner: "Supremeai-bd", repo: "supremeai", message: "m", path: "docs/a.b64", branch: "agent/9-docs", content: "not-valid-base64!!!", contentEncoding: "base64" }));
      assert.equal(invalid.isError, true, "invalid base64 declaration must fail closed");
      assert.match(invalid.content[0].text, /not valid base64/);
      assert.deepEqual(dispatched, [contentsUrl("docs/a.md")], "invalid base64 write must not reach GitHub");

      // 5. HITL-gated লেখায়ও গার্ড আগে চলে (বিকৃত কনটেন্টে অনুমোদন-প্রবাহ নয়)
      const gated = await runAs("agent", () =>
        push({ owner: "Supremeai-bd", repo: "supremeai", message: "m", path: "core/x.py", branch: "arena/abc-supremeai", content: longB64 }));
      assert.equal(gated.isError, true);
      assert.match(
        gated.content[0].text,
        /plain UTF-8, not base64-encoded text/,
        "encoding guard must fire before HITL flow",
      );
      assert.deepEqual(dispatched, [contentsUrl("docs/a.md")], "no additional HTTP from gated attempt");
    });
    console.log("push_file content guard (registered handler, offline) PASS");
  } finally {
    if (saved.token === undefined) delete process.env.GITHUB_TOKEN; else process.env.GITHUB_TOKEN = saved.token;
    if (saved.mode === undefined) delete process.env.TOWER_PUSH_FILE_HITL; else process.env.TOWER_PUSH_FILE_HITL = saved.mode;
  }
}

handlerTests().catch((e) => {
  console.error("push_file content guard test suite failed:", e);
  process.exit(1);
});
