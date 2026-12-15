/**
 * Task-wise 2nd-factor OTP channels (owner directive 2026-12-15)।
 *
 * বাংলা মন্তব্য: admin/supremeadmin-এর privileged কাজের জন্য ২য় যাচাই —
 * TOTP-এর পাশাপাশি "admin pre-set" WhatsApp বা Telegram OTP। প্রতি চ্যানেল
 * env-কনফিগ (না থাকলে fail-closed `not-configured`); কোড ৬-অঙ্কের, sha256-এ
 * হ্যাশড থাকে (plaintext কখনো নয়), TTL-সীমিত, single-use + ভুল-চেষ্টা-বাউন্ড।
 *
 *   Telegram: MCP_STEPUP_TELEGRAM_BOT_TOKEN + MCP_STEPUP_TELEGRAM_CHAT_ID
 *   WhatsApp: MCP_STEPUP_WHATSAPP_TOKEN + MCP_STEPUP_WHATSAPP_TO
 *             (Meta Cloud API; ঐচ্ছিক MCP_STEPUP_WHATSAPP_PHONE_ID)
 *
 * পাঠানোর ফাংশন ইনজেক্টেবল — টেস্ট fake sender দিয়ে চলে, কোনো নেটওয়ার্ক নয়।
 */
import { createHash, randomInt, timingSafeEqual } from "node:crypto";

export type OtpChannel = "whatsapp" | "telegram";

export interface ChannelOtpIssueResult {
  ok: boolean;
  reason?: "unknown-channel" | "not-configured" | "send-failed";
}

export interface ChannelOtpVerifyResult {
  ok: boolean;
  reason?: "unknown-channel" | "not-configured" | "no-otp" | "expired" | "invalid-format" | "invalid-code" | "too-many-attempts";
}

export type ChannelOtpSender = (channel: OtpChannel, code: string) => Promise<boolean>;

interface PendingOtp {
  hash: string;
  expiresAtMs: number;
  attempts: number;
}

const MAX_ATTEMPTS = 5;

/** principalId|channel → pending code (hash)। মেমরি-বাউন্ড, per-instance (step_up grant-এর মতোই)। */
const pending = new Map<string, PendingOtp>();

function pendingKey(principalId: string, channel: OtpChannel): string {
  return `${principalId}|${channel}`;
}

function otpTtlMs(timeMs: number): number {
  const ttlSec = Math.max(30, Math.min(900, Number(process.env.MCP_STEP_UP_OTP_TTL_S ?? 300)));
  return timeMs + ttlSec * 1000;
}

function hashCode(code: string): Buffer {
  return createHash("sha256").update(code).digest();
}

export function channelConfigured(channel: OtpChannel): boolean {
  if (channel === "telegram") {
    return Boolean((process.env.MCP_STEPUP_TELEGRAM_BOT_TOKEN ?? "").trim() && (process.env.MCP_STEPUP_TELEGRAM_CHAT_ID ?? "").trim());
  }
  if (channel === "whatsapp") {
    return Boolean((process.env.MCP_STEPUP_WHATSAPP_TOKEN ?? "").trim() && (process.env.MCP_STEPUP_WHATSAPP_TO ?? "").trim());
  }
  return false;
}

function isOtpChannel(value: string): value is OtpChannel {
  return value === "telegram" || value === "whatsapp";
}

/** প্রকৃত পাঠানো — Telegram Bot API / Meta Cloud API। শুধু কোডের সংখ্যা ও চ্যানেল তথ্য যায়। */
export async function sendOtpToChannel(channel: OtpChannel, code: string): Promise<boolean> {
  if (channel === "telegram") {
    const token = (process.env.MCP_STEPUP_TELEGRAM_BOT_TOKEN ?? "").trim();
    const chatId = (process.env.MCP_STEPUP_TELEGRAM_CHAT_ID ?? "").trim();
    if (!token || !chatId) return false;
    const res = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, text: `SupremeAI step-up OTP: ${code} (5 মিনিট বৈধ)` }),
    });
    return res.ok;
  }
  const token = (process.env.MCP_STEPUP_WHATSAPP_TOKEN ?? "").trim();
  const to = (process.env.MCP_STEPUP_WHATSAPP_TO ?? "").trim();
  const phoneId = (process.env.MCP_STEPUP_WHATSAPP_PHONE_ID ?? "").trim();
  if (!token || !to || !phoneId) return false;
  const res = await fetch(`https://graph.facebook.com/v21.0/${phoneId}/messages`, {
    method: "POST",
    headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
    body: JSON.stringify({
      messaging_product: "whatsapp",
      to,
      type: "text",
      text: { body: `SupremeAI step-up OTP: ${code} (5 মিনিট বৈধ)` },
    }),
  });
  return res.ok;
}

/**
 * প্রিসেট চ্যানেলে নতুন OTP তৈরি ও পাঠানো। কোড কখনো echo করা হয় না —
 * শুধু send-ফলাফল (fail-closed)।
 */
export async function issueChannelOtp(
  principalId: string,
  channel: string,
  sender: ChannelOtpSender = sendOtpToChannel,
  timeMs: number = Date.now(),
): Promise<ChannelOtpIssueResult> {
  if (!isOtpChannel(channel)) return { ok: false, reason: "unknown-channel" };
  if (!channelConfigured(channel)) return { ok: false, reason: "not-configured" };
  const code = String(randomInt(0, 1_000_000)).padStart(6, "0");
  const ok = await sender(channel, code);
  if (!ok) return { ok: false, reason: "send-failed" };
  pending.set(pendingKey(principalId, channel), {
    hash: hashCode(code),
    expiresAtMs: otpTtlMs(timeMs),
    attempts: 0,
  });
  return { ok: true };
}

/** প্রকাশিত OTP যাচাই — TTL, ভুল-চেষ্টা-বাউন্ড, single-use (সফল হলেই মুছে যায়)। */
export function verifyChannelOtp(
  principalId: string,
  channel: string,
  code: string,
  timeMs: number = Date.now(),
): ChannelOtpVerifyResult {
  if (!isOtpChannel(channel)) return { ok: false, reason: "unknown-channel" };
  if (!channelConfigured(channel)) return { ok: false, reason: "not-configured" };
  const key = pendingKey(principalId, channel);
  const entry = pending.get(key);
  if (!entry) return { ok: false, reason: "no-otp" };
  if (timeMs >= entry.expiresAtMs) {
    pending.delete(key);
    return { ok: false, reason: "expired" };
  }
  const clean = String(code ?? "").trim().replace(/\s+/g, "");
  if (!/^\d{6}$/.test(clean)) return { ok: false, reason: "invalid-format" };
  entry.attempts += 1;
  if (entry.attempts > MAX_ATTEMPTS) {
    pending.delete(key);
    return { ok: false, reason: "too-many-attempts" };
  }
  const candidate = hashCode(clean);
  const equal = candidate.length === entry.hash.length && timingSafeEqual(candidate, entry.hash);
  if (!equal) return { ok: false, reason: "invalid-code" };
  pending.delete(key);
  return { ok: true };
}

/** টেস্ট হার্নেসের জন্য পূর্ণ state reset (prod-এ ব্যবহার নয়)। */
export function resetOtpChannelsForTests(): void {
  pending.clear();
}
