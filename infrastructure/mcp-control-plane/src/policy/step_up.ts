/**
 * Admin/super-admin TOTP step-up enforcement (#1135 ফেজ ২)।
 *
 * বাংলা মন্তব্য: ইস্যুর নিরাপত্তা-সীমারেখা — primary authentication-এর পাশাপাশি
 * privileged (admin/supremeadmin) কলে TOTP step-up বাধ্যতামূলক; স্বল্পমেয়াদি
 * grant, replay protection (একই ৩০-সে কাউন্টার পুনঃব্যবহার অস্বীকৃত), expiry,
 * revoke — সব fail-closed।
 *
 * চুক্তি:
 *  • `MCP_ADMIN_TOTP_SECRET` (Base32) কনফিগার্ড হলে enforcement ON (default) —
 *    registry/slot-বাউন্ড admin principal-কে বৈধ কোড দিয়ে grant নিতে হবে।
 *  • `MCP_ADMIN_TOTP_REQUIRED=false` = ডকুমেন্টেড break-glass (boot-এ সৎ
 *    সতর্কবার্তা) — নীরব বাইপাস নয়।
 *  • env `MCP_ADMIN_KEY` হলো recovery lane (deployment-gated revoke) — step-up
 *    ভুল-কনফিগ হলেও সিস্টেম ব্রিক হয় না (#2720-পাঠ; ইস্যুর "recovery" দাবি)।
 *  • grant ইন-মেমরি (per-instance): step-up বাই-ডিফলিট ৫ মিনিটের সেশন-বাউন্ড
 *    অবস্থা; multi-instance হলে প্রতি ইনস্ট্যান্সে পুনঃপ্রমাণ — সীমারেখা লঙ্ঘন নয়।
 */
import { generateTotpCode } from "./totp.js";

const STEP_WINDOW = 1; // ±30s drift margin (RFC 6238 মান)
const USED_COUNTERS_PER_PRINCIPAL = 8; // replay-cache bound (memory hygiene)

export interface StepUpVerifyResult {
  ok: boolean;
  reason?: "not-configured" | "invalid-format" | "invalid-code" | "replayed-code";
}

interface StepUpGrant {
  expiresAtMs: number;
}

const grants = new Map<string, StepUpGrant>();
/** ব্যবহৃত কাউন্টার (replay বাসাবৃত্তি): principalId → Set<counter> */
const usedCounters = new Map<string, Set<number>>();

export function getAdminTotpSecret(): string | null {
  const secret = (process.env.MCP_ADMIN_TOTP_SECRET ?? "").trim();
  return secret ? secret : null;
}

/** Enforcement ON যখন সিক্রেট আছে এবং break-glass পতাকা স্পষ্টভাবে false নয়। */
export function isStepUpEnforced(): boolean {
  return Boolean(getAdminTotpSecret()) && process.env.MCP_ADMIN_TOTP_REQUIRED !== "false";
}

function stepSeconds(timeMs: number): number {
  return Math.floor(timeMs / 1000 / 30);
}

/**
 * TOTP কোড যাচাই → সফল হলে principal-এর জন্য স্বল্পমেয়াদি grant জারি।
 * সব ব্যর্থতা সৎ-কারণসহ deny (fail-closed)।
 */
export function verifyStepUpCode(
  principalId: string,
  code: string,
  timeMs: number = Date.now(),
): StepUpVerifyResult {
  const secret = getAdminTotpSecret();
  if (!secret) return { ok: false, reason: "not-configured" };
  const clean = String(code ?? "").trim().replace(/\s+/g, "");
  if (!/^\d{6}$/.test(clean)) return { ok: false, reason: "invalid-format" };

  const nowStep = stepSeconds(timeMs);
  let matchedCounter: number | null = null;
  for (let i = -STEP_WINDOW; i <= STEP_WINDOW; i++) {
    const candidate = generateTotpCode(secret, nowStep + i);
    if (candidate === clean) {
      matchedCounter = nowStep + i;
      break;
    }
  }
  if (matchedCounter === null) return { ok: false, reason: "invalid-code" };

  // Replay protection: একই principal একই ৩০-সে কাউন্টারের কোড একবারই।
  let used = usedCounters.get(principalId);
  if (!used) {
    used = new Set();
    usedCounters.set(principalId, used);
  }
  if (used.has(matchedCounter)) return { ok: false, reason: "replayed-code" };
  used.add(matchedCounter);
  if (used.size > USED_COUNTERS_PER_PRINCIPAL) {
    // সবচেয়ে পুরনো কাউন্টার ফেলে দাও — কাউন্টার একমুখী বাড়ে, তাই বাউন্ড নিরাপদ।
    const oldest = Math.min(...used);
    used.delete(oldest);
  }

  const ttlSec = Math.max(30, Math.min(3600, Number(process.env.MCP_ADMIN_STEP_UP_TTL_S ?? 300)));
  grants.set(principalId, { expiresAtMs: timeMs + ttlSec * 1000 });
  return { ok: true };
}

/** সচল (মেয়াদ-মধ্যস্থ) grant আছে কি না — মেয়াদোত্তীর্ণ হলে নীরবে পরিষ্কার। */
export function hasActiveStepUp(principalId: string, timeMs: number = Date.now()): boolean {
  const grant = grants.get(principalId);
  if (!grant) return false;
  if (timeMs >= grant.expiresAtMs) {
    grants.delete(principalId);
    return false;
  }
  return true;
}

/** তাৎক্ষণিক revoke — পরবর্তী privileged চেকেই কার্যকর (#1135 দাবি)। */
export function revokeStepUp(principalId: string): void {
  grants.delete(principalId);
}

/** টেস্ট হার্নেসের জন্য পূর্ণ state reset (prod-এ ব্যবহার নয়)। */
export function resetStepUpStateForTests(): void {
  grants.clear();
  usedCounters.clear();
}
