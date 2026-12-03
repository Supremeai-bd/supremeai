import assert from "node:assert/strict";
import test from "node:test";
import {
  generateTotpCode,
  resetTotpReplayCacheForTests,
  verifyTotpWithReplayProtection,
} from "./src/policy/totp.js";

const TEST_SECRET = "JBSWY3DPEHPK3PXP";

test("verifyTotpWithReplayProtection accepts valid code once and rejects replay", () => {
  resetTotpReplayCacheForTests();
  const nowMs = 1_700_000_000_000;
  const counter = Math.floor(nowMs / 1000 / 30);
  const code = generateTotpCode(TEST_SECRET, counter);

  assert.equal(verifyTotpWithReplayProtection(code, TEST_SECRET, "admin-1", 1, nowMs), true);
  assert.equal(verifyTotpWithReplayProtection(code, TEST_SECRET, "admin-1", 1, nowMs), false);
});

test("verifyTotpWithReplayProtection rejects invalid or malformed codes", () => {
  resetTotpReplayCacheForTests();
  const nowMs = 1_700_000_000_000;
  assert.equal(verifyTotpWithReplayProtection("000000", TEST_SECRET, "admin-1", 1, nowMs), false);
  assert.equal(verifyTotpWithReplayProtection("abc", TEST_SECRET, "admin-1", 1, nowMs), false);
});
