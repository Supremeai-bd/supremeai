/**
 * বাংলা মন্তব্য (#2164): এজ এজেন্ট রুটের per-identity sliding-window rate limit।
 *
 * চুক্তি (`agentToolContracts.ts` / `packages/contracts/studio-runtime-spec.json`):
 * `AGENT_EXECUTIONS_PER_5MIN = 10` — এক পরিচয়ের জন্য ৫ মিনিটে সর্বোচ্চ ১০টি এজেন্ট
 * এক্সিকিউশন। Node relay-এর per-IP 30 req/min সীমা এর সমতুল্য নয় (একই IP-তে অনেক
 * ব্যবহারকারী থাকতে পারেন, আর প্রতি-ব্যবহারকারীর নিজস্ব বাজেট আলাদা)।
 *
 * স্টোর স্তর (#2700 N5):
 *   - L1: মডিউল-লেভেল in-memory Map — isolate-এর ভেতরে কঠোর, সিঙ্ক্রোনাস fallback
 *     (KV binding না থাকলে বা KV ব্যর্থ হলেও সীমা কাজ করে)।
 *   - L2: `wrangler.toml`-এর `SUPREMEAI_KV` binding — ভিন্ন isolate/colo-তেও
 *     হিট ভাগ হয়। KV এখনও eventually-consistent, তাই L1+L2 union দিয়ে
 *     সমন্বিত সিদ্ধান্ত নেওয়া হয় (লোকাল হিট কখনো হারায় না)।
 *   - আগের সীমাবদ্ধতার মন্তব্য সত্য ছিল না: `wrangler.toml`-এ KV binding আছে
 *     (`[[kv_namespaces]] binding = "SUPREMEAI_KV"`) — এখন সেটি বাস্তবেই ব্যবহৃত হয়।
 */
import { AGENT_TOOL_LIMITS } from './agentToolContracts';

/** স্লাইডিং উইন্ডোর দৈর্ঘ্য — কনস্ট্যান্টের নামের সাথে মিল রেখে ৫ মিনিট। */
export const AGENT_RATE_LIMIT_WINDOW_MS = 5 * 60 * 1000;

/** স্টোর ফুলে গেলে একবারে এতগুলো পুরনো বাকেট ফেলে দেওয়া হয়। */
const MAX_TRACKED_IDENTITIES = 5000;

const buckets = new Map<string, number[]>();

/**
 * বাংলা (#2700 N5): KV-এর জন্য প্রয়োজনীয় ন্যূনতম সারফেস। Cloudflare KV binding
 * ও টেস্টের memory-KV দুটোই এই টাইপের সাথে structural- compatible।
 */
export interface RateLimitKvLike {
  get(key: string): Promise<string | null>;
  put(key: string, value: string, options?: { expirationTtl?: number }): Promise<void>;
}

export interface AgentRateLimitDecision {
  allowed: boolean;
  limit: number;
  remaining: number;
  /** 429 হলে কত সেকেন্ড পর আবার চেষ্টা করা যাবে (`Retry-After`)। */
  retryAfterSeconds: number;
  windowMs: number;
}

/** KV key: identity দিয়ে সরাসরি (route user_id পাস করে, email fallback)। */
function rateLimitKvKey(identityKey: string): string {
  return `agent-exec-rate:${identityKey}`;
}

async function readKvHits(kv: RateLimitKvLike, key: string, windowStart: number): Promise<number[]> {
  try {
    const raw = await kv.get(key);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((at): at is number => typeof at === 'number' && at > windowStart);
  } catch (err) {
    // KV পড়া ব্যর্থ → লোকাল হিট দিয়েই সিদ্ধান্ত (fail-open to L1, limit তবু প্রযোজ্য)।
    console.debug('[rate-limit] kv read failed, using local L1:', err);
    return [];
  }
}

async function writeKvHits(kv: RateLimitKvLike, key: string, hits: number[]): Promise<void> {
  try {
    await kv.put(key, JSON.stringify(hits), {
      // উইন্ডো + মার্জিন — KV নিজে থেকে পুরনো কী মুছে দেবে।
      expirationTtl: Math.ceil(AGENT_RATE_LIMIT_WINDOW_MS / 1000) + 120,
    });
  } catch (err) {
    // KV লেখা ব্যর্থ → লোকাল L1 তবু আছে; পরের কলে আবার চেষ্টা হবে।
    console.debug('[rate-limit] kv write failed, local L1 retained:', err);
  }
}

/**
 * বাংলা (#2700 N5): L1 (local) ও L2 (KV) হিট মার্জ — প্রতি-timestamp সর্বোচ্চ
 * সংখ্যক (multiset max)। কারণ:
 *  - একই isolate-এ local হিট আগে থেকেই KV-তে লেখা হয় (await) → kv ⊇ local;
 *    লেখা ব্যর্থ হলে local-এর বাড়তি হিট ফিরে আসে (max)।
 *  - নতুন isolate-এ local খালি → kv-এর হিটই ব্যবহৃত হয়।
 *  - `Set` দিয়ে union করলে একই ms-এর আলাদা হিট collapse হয়ে যেত (একাধিক
 *    request এক millisecond-এ) — তাই multiset।
 *  - একই ms-এ দুই isolate-এর concurrent হিট একটি হিসেবে গোনা হতে পারে —
 *    KV eventually-consistent হওয়ায় এটি জানা ও গৃহীত সীমা (best-effort)।
 */
function mergeHitCounts(localHits: number[], kvHits: number[]): number[] {
  if (kvHits.length === 0) return localHits.slice().sort((a, b) => a - b);
  const localCounts = new Map<number, number>();
  for (const at of localHits) localCounts.set(at, (localCounts.get(at) ?? 0) + 1);
  const kvCounts = new Map<number, number>();
  for (const at of kvHits) kvCounts.set(at, (kvCounts.get(at) ?? 0) + 1);
  const merged: number[] = [];
  for (const ts of new Set([...localCounts.keys(), ...kvCounts.keys()])) {
    const n = Math.max(localCounts.get(ts) ?? 0, kvCounts.get(ts) ?? 0);
    for (let i = 0; i < n; i += 1) merged.push(ts);
  }
  return merged.sort((a, b) => a - b);
}

/**
 * এক পরিচয়ের জন্য উইন্ডোর ভেতরে এক্সিকিউশন বাজেট আছে কি না দেখে ও খরচ করে।
 * `now` ইনজেক্ট করা যায় (টেস্টে সময় এগিয়ে নেওয়ার জন্য)। `kv` দিলে L1∪L2
 * (local ∪ KV) হিট মিলিয়ে সিদ্ধান্ত নেওয়া হয় — ভিন্ন isolate-ও একই বাজেট দেখে।
 */
export async function checkAgentExecutionRateLimit(
  identity: string,
  now: number = Date.now(),
  kv?: RateLimitKvLike
): Promise<AgentRateLimitDecision> {
  const limit = AGENT_TOOL_LIMITS.AGENT_EXECUTIONS_PER_5MIN;
  const windowStart = now - AGENT_RATE_LIMIT_WINDOW_MS;
  const key = identity.trim() || 'unknown';

  const localHits = (buckets.get(key) || []).filter((at) => at > windowStart);
  const kvHits = kv ? await readKvHits(kv, rateLimitKvKey(key), windowStart) : [];
  const hits = kv ? mergeHitCounts(localHits, kvHits) : localHits;

  if (hits.length >= limit) {
    // সবচেয়ে পুরনো হিটটি উইন্ডো ছাড়ালেই আবার একটি স্লট খালি হবে।
    const retryAfterSeconds = Math.max(1, Math.ceil((hits[0] + AGENT_RATE_LIMIT_WINDOW_MS - now) / 1000));
    buckets.set(key, hits);
    return { allowed: false, limit, remaining: 0, retryAfterSeconds, windowMs: AGENT_RATE_LIMIT_WINDOW_MS };
  }

  hits.push(now);
  buckets.set(key, hits);
  if (kv) await writeKvHits(kv, rateLimitKvKey(key), hits);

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

/** টেস্ট ও ডায়াগনস্টিকসের জন্য সব লোকাল বাকেট খালি করে (KV অপরিবর্তিত)। */
export function resetAgentExecutionRateLimits(): void {
  buckets.clear();
}
