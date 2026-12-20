/**
 * Shared assertion helper for the tsx test scripts (house style: hard asserts,
 * exit code = verdict).
 *
 * Audit 2026-12-07: `test_step_up.ts` ও `test_step_up_deployment.ts` দুটোই হুবহু
 * একই `check()` + কাউন্টার ব্লক কপি করছিল — exact-clone gate (`detect_new_duplicates.py`)
 * সেটা ধরে ফেলেছে। এখন এক জায়গায়, দুই টেস্ট import করে (single source of logic)।
 */
import assert from "node:assert/strict";

export interface Checker {
  /** নাম + শর্ত; ব্যর্থ হলে assert ছোঁড়ে (exit code = verdict)। */
  check(name: string, cond: boolean, detail?: unknown): void;
  /** এখন পর্যন্ত পাস করা চেক-সংখ্যা। */
  readonly passed: number;
}

export function createChecker(): Checker {
  let passed = 0;
  return {
    check(name: string, cond: boolean, detail?: unknown): void {
      assert.ok(cond, `${name}${detail !== undefined ? ` — ${JSON.stringify(detail)}` : ""}`);
      passed += 1;
      console.log(`  ✅ ${name}`);
    },
    get passed(): number {
      return passed;
    },
  };
}
