/**
 * বাংলা মন্তব্য (#2164): এজ এজেন্ট রুটের per-identity sliding-window rate limit।
 *
 * চুক্তি (`agentToolContracts.ts` / `packages/contracts/studio-runtime-spec.json`):
 * `AGENT_EXECUTIONS_PER_5MIN = 10` — এক পরিচয়ের জন্য ৫ মিনিটে সর্বোচ্চ ১০টি এজেন্ট
 * এক্সিকিউশন। Node relay-এর per-IP 30 req/min সীমা এর সমতুল্য নয় (একই IP-তে অনেক
 * ব্যবহারকারী থাকতে পারেন, আর প্রতি ব্যবহারকারীর নিজস্ব বাজেট আলাদা)।
 *
 * সীমা (স্পষ্টভাবে): এই স্টোরটি মডিউল-লেভেল in-memory — Cloudflare Pages isolate-এর
 * ভেতরে টিকে থাকে, কিন্তু ভিন্ন isolate/instance-এর সাথে ভাগ হয় না। বর্তমান
 * `wrangler.toml`-এ KV/D1 binding নেই, তাই multi-isolate-এ এটি best-effort।
 * প্রতি-ব্যবহারকারী সীমা কঠোরভাবে বিশ্বব্যাপী প্রয়োগ করতে হলে binding যোগ করে
 * এই মডিউলের ভেতরেই স্টোর বদলাতে হবে — রুট কোড অপরিবর্তিত থাকবে।
 */
import { AGENT_TOOL_LIMITS } from './agentToolContracts';

/** স্লাইডিং উইন্ডোর দৈর্ঘ্য — কনস্ট্যান্টের নামের সাথে মিল রেখে ৫ মিনিট। */
export const AGENT_RATE_LIMIT_WINDOW_MS = 5 * 60 * 1000;

/** স্টোর ফুলে গেলে একবারে এতগুলো পুরনো বাকেট ফেলে দেওয়া হয়। */
const MAX_TRACKED_IDENTITIES = 5000;

const buckets = new Map<string, number[]>();

export interface AgentRateLimitDecision {
  allowed: boolean;
  limit: number;
  remaining: number;
  /** 429 হলে কত সেকেন্ড পর আবার চেষ্টা করা যাবে (`Retry-After`)। */
  retryAfterSeconds: number;
  windowMs: number;
}

/**
 * এক পরিচয়ের জন্য উইন্ডোর ভেতরে এক্সিকিউশন বাজেট আছে কি না দেখে ও খরচ করে।
 * `now` ইনজেক্ট করা যায় (টেস্টে সময় এগিয়ে নেওয়ার জন্য)।
 */
export function checkAgentExecutionRateLimit(
  identity: string,
  now: number = Date.now()
): AgentRateLimitDecision {
  const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
  const windowStart = now - AGENT_RATE_LIMIT_WINDOW_MS;
  const key = identity.trim() || 'unknown';
  const hits = (buckets.get(key) || []).filter((at) => at > windowStart);

  if (hits.length >= limit) {
    // সবচেয়ে পুরনো হিটটি উইন্ডো ছাড়ালেই আবার একটি স্লট খালি হবে।
    const retryAfterSeconds = Math.max(1, Math.ceil((hits[0] + AGENT_RATE_LIMIT_WINDOW_MS - now) / 1000));
    buckets.set(key, hits);
    return { allowed: false, limit, remaining: 0, retryAfterSeconds, windowMs: AGENT_RATE_LIMIT_WINDOW_MS };
  }

  hits.push(now);
  buckets.set(key, hits);

  if (buckets.size > MAX_TRACKED_IDENTITIES) {
    for (const [bucketKey, timestamps] of buckets) {
      if (!timestamps.some((at) => at > windowStart)) buckets.delete(bucketKey);
    }
  }

  return {
    allowed: true,
    limit,
    remaining: limit - hits.length,
    retryAfterSeconds: 0,
    windowMs: AGENT_RATE_LIMIT_WINDOW_MS,
  };
}

/** টেস্ট ও ডায়াগনস্টিকসের জন্য সব বাকেট খালি করে। */
export function resetAgentExecutionRateLimits(): void {
  buckets.clear();
}
