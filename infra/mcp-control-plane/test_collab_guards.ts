/**
 * #1099 multi-agent hardening — guard tests (no network).
 *
 * বাংলা মন্তব্য: লাইভ-প্রমাণিত মাল্টি-এজেন্ট বাগ-ক্লাসগুলোর রিগ্রেশন-গেট:
 * (১) branch-ownership lock — অন্য-এজেন্টের জীবিত ক্লেইমে পুশ বাধা, নিজেরটা রিনিউ,
 *     মেয়াদোত্তীর্ণ/পরিচয়হীন কল সবসময় অনুমোদিত (এজেন্টরা কাজ চালাতে পারে);
 * (২) unified_diff EOL-diagnosis — CRLF-বনাম-LF context-mismatch-এ স্পষ্ট হিন্ট।
 */
import assert from "node:assert/strict";
import {
  assertBranchWriteAllowed,
  claimBranch,
  getBranchClaim,
  releaseBranch,
  resetBranchClaims,
} from "./src/lib/branch_claim.js";
import { applyUnifiedDiff } from "./src/lib/unified_diff.js";

async function main(): Promise<void> {
  console.log("=== Testing multi-agent guards (#1099) ===");

  // ── ১. branch-ownership lock ──────────────────────────────────────────────
  resetBranchClaims();

  // ক্লেইম ছাড়া → সবার লেখা স্বাধীন (এজেন্টরা বাধা পাবে না)
  const open = assertBranchWriteAllowed("agent/x-fix");
  assert.equal(open.allowed, true);
  assert.equal(open.renewed, false);

  // এজেন্ট-এ ক্লেইম → এজেন্ট-এ স্বাচ্ছন্দ্যে পুশ
  claimBranch("agent/x-fix", "agent-alpha");
  const own = assertBranchWriteAllowed("agent/x-fix", "agent-alpha");
  assert.equal(own.allowed, true);
  assert.equal(own.renewed, true, "নিজের ক্লেইমে প্রতি-পুশে রিনিউ হবে");

  // এজেন্ট-বি-র পুশ → স্পষ্ট বার্তায় বাধা (রেস-প্রতিরোধ)
  assert.throws(
    () => assertBranchWriteAllowed("agent/x-fix", "agent-beta"),
    /Branch ownership conflict: 'agent\/x-fix' is claimed by agent 'agent-alpha'/,
  );
  assert.throws(
    () => assertBranchWriteAllowed("agent/x-fix", "agent-beta"),
    /github\.create_branch/,
    "বার্তায় সঠিক পথ (নিজের ব্রাঞ্চ) দেখানো বাধ্যতামূলক",
  );

  // agentId ছাড়া লিগ্যাসি-কল → কখনো ব্লক নয় (backward-compat)
  assert.equal(assertBranchWriteAllowed("agent/x-fix").allowed, true);

  // releaseBranch: মালিক ছাড়া কেউ মুক্ত করতে পারে না
  assert.equal(releaseBranch("agent/x-fix", "agent-beta"), false);
  assert.equal(releaseBranch("agent/x-fix", "agent-alpha"), true);
  assert.equal(getBranchClaim("agent/x-fix"), undefined);
  assert.equal(assertBranchWriteAllowed("agent/x-fix", "agent-beta").allowed, true);

  // TTL-ফ্লোর (anti-footgun): এক-মিনিটের নিচে ক্লেইম বানানো যায় না —
  // ভুলবশত মাইক্রো-TTL দিলেও ক্লেইম অন্তত ৬০ সেকেন্ড জীবিত থাকে
  const tiny = claimBranch("agent/y-fix", "agent-alpha", 1);
  assert.ok(tiny.expiresAt - tiny.claimedAt >= 60_000, "৬০-সেকেন্ড TTL-ফ্লোর বাধ্যতামূলক");
  assert.notEqual(getBranchClaim("agent/y-fix"), undefined, "ফ্লোরের মধ্যে ক্লেইম জীবিত");
  releaseBranch("agent/y-fix", "agent-alpha");

  // refs/heads/ প্রিফিক্স normalize
  claimBranch("refs/heads/agent/z-fix", "agent-alpha");
  assert.throws(() => assertBranchWriteAllowed("agent/z-fix", "agent-beta"), /claimed by agent 'agent-alpha'/);

  // ভ্যালিডেশন
  assert.throws(() => claimBranch("", "agent-a"), /branch name is required/);
  assert.throws(() => claimBranch("agent/q", ""), /agentId is required/);

  resetBranchClaims();

  // ── ২. unified_diff EOL-diagnosis ─────────────────────────────────────────
  const baseLf = ["line one", "line two", "line three"].join("\n") + "\n";

  // CRLF-diff বনাম LF-base → হিন্টসহ এরর
  const crlfDiff = [
    "--- a/f.txt",
    "+++ b/f.txt",
    "@@ -1,3 +1,3 @@",
    " line one\r",
    "-line two\r",
    "+line two changed",
    " line three",
  ].join("\n");
  try {
    applyUnifiedDiff(baseLf, crlfDiff);
    assert.fail("CRLF-diff context-mismatch হওয়াই স্বাভাবিক");
  } catch (e) {
    const msg = (e as Error).message;
    assert.match(msg, /context mismatch/);
    assert.match(msg, /EOL mismatch suspected/, "EOL-কারণ এখন এররেই ধরা পড়বে");
    assert.match(msg, /diff carries CRLF/, "দিক-নির্দেশ (diff=CRLF) থাকতে হবে");
  }

  // CRLF-base বনাম LF-diff → বিপরীত দিক-নির্দেশ
  const baseCrlf = ["line one", "line two", "line three"].join("\r\n") + "\r\n";
  const lfDiff = [
    "--- a/f.txt",
    "+++ b/f.txt",
    "@@ -1,3 +1,3 @@",
    " line one",
    "-line two",
    "+line two changed",
    " line three",
  ].join("\n");
  try {
    applyUnifiedDiff(baseCrlf, lfDiff);
    assert.fail("LF-diff on CRLF-base-ও context-mismatch হওয়াই স্বাভাবিক");
  } catch (e) {
    const msg = (e as Error).message;
    assert.match(msg, /EOL mismatch suspected/);
    assert.match(msg, /branch file carries CRLF/, "বিপরীত-দিক হিন্ট");
  }

  // সত্যিকারের অমিল (EOL নয়, কনটেন্ট) → হিন্ট নেই (false-positive শূন্য)
  const baseOther = ["line one", "completely different", "line three"].join("\n") + "\n";
  try {
    applyUnifiedDiff(baseOther, lfDiff);
    assert.fail("context-mismatch প্রত্যাশিত");
  } catch (e) {
    assert.doesNotMatch((e as Error).message, /EOL mismatch suspected/, "সত্যিকারের অমিলে হিন্ট নিষিদ্ধ");
  }

  // সুখী-পথ অক্ষত: EOL-diagnosis বৈধ diff কখনো ভাঙে না
  const applied = applyUnifiedDiff(baseLf, [
    "--- a/f.txt",
    "+++ b/f.txt",
    "@@ -1,3 +1,3 @@",
    " line one",
    "-line two",
    "+line two changed",
    " line three",
  ].join("\n"));
  assert.ok(applied.result.includes("line two changed"));

  console.log("✅ All multi-agent guard tests PASSED!");
}

main().catch((e) => {
  console.error("multi-agent guard test suite failed:", e);
  process.exit(1);
});
