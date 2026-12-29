/**
 * agent_heartbeat_redis.ts — heartbeat-র Redis transport স্তর (Q5-refactor)।
 *
 * বাংলা: new_code_budget_guard-এর shrink-only ratchet মানতে (MONOLITH_GREW
 * allowance 26 for source) agent_heartbeat.ts থেকে Redis client/transport
 * + single-slot read এখানে বাসা বাঁধল — guard-এর নিজস্ব পরামর্শ: "extract a
 * helper and import it"। agent_heartbeat.ts এগুলো re-export করে — সব বাইরের
 * importer-এর পথ অপরিবর্তিত, দ্বিতীয় সত্য-উৎস নেই।
 *
 * Storage contract (মূল doc agent_heartbeat.ts-এ; সংক্ষেপ):
 *   Key:   supremeai:agent-heartbeat:<slot>   (slot = "<type>-N")
 *   Hash:  supremeai:agent-heartbeats         (field = slot)
 *   Value: JSON { slot, agentId, source, clientId?, updatedAtMs, updatedAt }
 */

import Redis from "ioredis";
import {
  activeAccountChain,
  noteQuotaErrorUsage,
  noteRedisCommands,
  RedisQuotaExhaustedError,
  responseIndicatesQuotaExhaustion,
  runWithAccountChain,
  type RedisAccountConfig,
} from "../lib/redis_chain.js";

export type { RedisAccountConfig };

// ── Storage contract constants (agent_heartbeat.ts re-export করে) ──────────

export const HEARTBEAT_KEY_PREFIX = "supremeai:agent-heartbeat:";
export const HEARTBEAT_HASH_KEY = "supremeai:agent-heartbeats";

export const SLOT_PATTERN = /^(agent|z\.ai|claude|chatgpt|cursor|gemini|copilot|coder|planner|ci|pr-helper|browser|platform|super)-\d+$/;

export type HeartbeatSource = "mcp-tower" | "backend" | "dashboard" | "cli";

export type HeartbeatRecord = {
  slot: string;
  agentId: string;
  source: HeartbeatSource;
  clientId?: string;
  updatedAtMs: number;
  updatedAt: string; // ISO-8601
};

/** Validates a slot id. Returns an error message, or null when valid. */
export function validateSlot(slot: string): string | null {
  if (!slot || typeof slot !== "string") return "slot is required";
  if (!SLOT_PATTERN.test(slot)) {
    return `slot must match /^(agent|z\\.ai|claude|chatgpt|cursor|gemini|copilot|coder|planner|ci|pr-helper|browser|platform|super)-\\d+$/ (e.g. "agent-4", "z.ai-1", "claude-2"); got "${slot}"`;
  }
  return null;
}

export function heartbeatKey(slot: string): string {
  return `${HEARTBEAT_KEY_PREFIX}${slot}`;
}

// ── Redis transport: Upstash multi-account fallback chain ──────────────────
// Chain construction lives in lib/redis_chain.ts (shared with the read-only
// health adapter so fleet health reflects real chain capability). This module
// keeps the write/read clients: walk the chain until one account accepts.

export type HeartbeatRedisClient = {
  mode: "upstash-rest" | "ioredis-tcp";
  account: string;
  get: (key: string) => Promise<string | null>;
  setEx: (key: string, ttlSeconds: number, value: string) => Promise<void>;
  keys: (pattern: string) => Promise<string[]>;
  hset: (key: string, field: string, value: string) => Promise<void>;
  hget: (key: string, field: string) => Promise<string | null>;
  hgetall: (key: string) => Promise<Record<string, string>>;
  /** #1641: lazy reaper — মরা hash ফিল্ড মোছে (fields খালি হলে no-op)। */
  hdel: (key: string, fields: string[]) => Promise<void>;
};

function makeRestClient(account: RedisAccountConfig): HeartbeatRedisClient {
  const restUrl = account.restUrl as string;
  const auth = `Bearer ${account.restToken}`;
  const call = async (body: unknown[]): Promise<unknown> => {
    const res = await fetch(restUrl, {
      method: "POST",
      headers: { Authorization: auth, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(10_000),
    });
    if (!res.ok) {
      // বাংলা মন্তব্য (#2613 R2): কোটা-ত্রুটি সনাক্ত হলে cooldown-marking এখন
      // runWithAccountChain ইঞ্জিন করে (#110) — client শুধু quota-শেপড error
      // throw করে, একটাই marking policy থাকে।
      const errText = await res.text().catch(() => "");
      // #646: error body-তে প্রকৃত usage থাকলে সত্যে সংশোধন (reactive fallback)।
      noteQuotaErrorUsage(account.label, errText);
      if (responseIndicatesQuotaExhaustion(res.status, errText)) {
        throw new RedisQuotaExhaustedError(
          account.label,
          `Upstash REST [${account.label}] দৈনিক কোটা শেষ — UTC রিসেট পর্যন্ত cooldown`,
        );
      }
      throw new Error(`Upstash REST [${account.label}] returned HTTP ${res.status}`);
    }
    const payload = (await res.json()) as { result?: unknown; error?: string };
    if (payload.error) {
      if (responseIndicatesQuotaExhaustion(res.status, String(payload.error))) {
        noteQuotaErrorUsage(account.label, String(payload.error));
        throw new RedisQuotaExhaustedError(
          account.label,
          `Upstash REST [${account.label}] দৈনিক কোটা শেষ (body) — UTC রিসেট পর্যন্ত cooldown`,
        );
      }
      throw new Error(`Upstash error [${account.label}]: ${payload.error}`);
    }
    // #646 AC1: সফল কমান্ড গণনা — preemptive rotation-এর প্রাথমিক সত্য-উৎস।
    noteRedisCommands(account.label, 1);
    return payload.result;
  };
  return {
    mode: "upstash-rest",
    account: account.label,
    get: async (key) => (await call(["GET", key])) as string | null,
    setEx: async (key, ttl, value) => {
      await call(["SET", key, value, "EX", String(ttl)]);
    },
    keys: async (pattern) => (await call(["KEYS", pattern])) as string[],
    hset: async (key, field, value) => {
      await call(["HSET", key, field, value]);
    },
    hget: async (key, field) => (await call(["HGET", key, field])) as string | null,
    hgetall: async (key) => {
      const raw = await call(["HGETALL", key]);
      const result: Record<string, string> = {};
      if (!raw) return result;
      if (Array.isArray(raw)) {
        for (let i = 0; i < raw.length; i += 2) {
          const k = String(raw[i]);
          const v = String(raw[i + 1] ?? "");
          if (k) result[k] = v;
        }
      } else if (typeof raw === "object") {
        for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
          if (v != null) result[k] = typeof v === "string" ? v : JSON.stringify(v);
        }
      }
      return result;
    },
    hdel: async (key, fields) => {
      if (!fields.length) return;
      await call(["HDEL", key, ...fields]);
    },
  };
}

function makeTcpClient(account: RedisAccountConfig): HeartbeatRedisClient {
  const connect = () =>
    new (Redis as unknown as new (
      url: string,
      opts?: object,
    ) => {
      get: (key: string) => Promise<string | null>;
      set: (key: string, value: string, mode: "EX", ttl: number) => Promise<void>;
      keys: (pattern: string) => Promise<string[]>;
      hset: (key: string, field: string, value: string) => Promise<number>;
      hget: (key: string, field: string) => Promise<string | null>;
      hgetall: (key: string) => Promise<Record<string, string>>;
      hdel: (key: string, ...fields: string[]) => Promise<number>;
      disconnect: () => void;
    })(account.tcpUrl as string, { maxRetriesPerRequest: 1, connectTimeout: 5000 });
  return {
    mode: "ioredis-tcp",
    account: account.label,
    get: async (key) => {
      const c = connect();
      try {
        return await c.get(key);
      } finally {
        c.disconnect();
      }
    },
    setEx: async (key, ttl, value) => {
      const c = connect();
      try {
        await c.set(key, value, "EX", ttl);
      } finally {
        c.disconnect();
      }
    },
    keys: async (pattern) => {
      const c = connect();
      try {
        return await c.keys(pattern);
      } finally {
        c.disconnect();
      }
    },
    hset: async (key, field, value) => {
      const c = connect();
      try {
        await c.hset(key, field, value);
      } finally {
        c.disconnect();
      }
    },
    hget: async (key, field) => {
      const c = connect();
      try {
        return await c.hget(key, field);
      } finally {
        c.disconnect();
      }
    },
    hgetall: async (key) => {
      const c = connect();
      try {
        return (await c.hgetall(key)) || {};
      } finally {
        c.disconnect();
      }
    },
    hdel: async (key, fields) => {
      if (!fields.length) return;
      const c = connect();
      try {
        await c.hdel(key, ...fields);
      } finally {
        c.disconnect();
      }
    },
  };
}

export function makeClient(account: RedisAccountConfig): HeartbeatRedisClient {
  return account.restUrl && account.restToken
    ? makeRestClient(account)
    : makeTcpClient(account);
}

/**
 * Q5: একটি slot-এর বর্তমান রেকর্ড best-effort পড়ে (chain-walk, L1 cache বাইপাস)।
 * রেকর্ড না পাওয়া গেলে/chain unconfigured হলে null — কখনো throw নয় (lease-info
 * সৎ-অজ্ঞতা; write পথ আগের মতোই চলবে)। Debounce/L1 স্পর্শ করে না — লেখার আগের
 * সত্য এটা, cache-এর নয়।
 */
export async function readHeartbeatRecord(slot: string): Promise<HeartbeatRecord | null> {
  const slotError = validateSlot(slot);
  if (slotError) throw new Error(slotError);
  if (activeAccountChain().length === 0) return null;
  try {
    const { value } = await runWithAccountChain(
      async (acct) => {
        const client = makeClient(acct);
        // বাংলা: hash (স্থায়ী) আগে, TTL-কি (legacy) পরে — কোনোটায় রেকর্ড থাকলে সেটাই।
        const raw = (await client.hget(HEARTBEAT_HASH_KEY, slot)) ?? (await client.get(heartbeatKey(slot)));
        if (!raw) {
          // চেইন-ওয়াক চালু রাখতে নেই-রেকর্ডকে ব্যর্থতা হিসেবে চিহ্নিত করি —
          // বার্তা কোনো কোটা-প্যাটার্ন নয়, তাই cooldown-stamp হবে না।
          throw new Error(`__no_heartbeat_record__:${slot}`);
        }
        return raw;
      },
      {
        aggregateError: () =>
          new Error(`no heartbeat record in any Redis account for slot ${slot}`),
      },
    );
    try {
      return JSON.parse(value) as HeartbeatRecord;
    } catch (err) {
      // বাংলা: দূষিত/অসম্পূর্ণ সংরক্ষিত রেকর্ড — চুক্তি বহাল (null), তবে নীরব নয়।
      console.warn(`[agent-heartbeat] corrupt heartbeat record for slot ${slot}; treating as missing:`, err);
      return null;
    }
  } catch (err) {
    // বাংলা: "কোনো অ্যাকাউন্টে রেকর্ড নেই" স্বাভাবিক অজ্ঞতা — নীরব null।
    // বাকি ব্যর্থতা (Redis ডাউন/auth/নেটওয়ার্ক) সত্যিকারের ত্রুটি — দৃশ্যমান করি।
    const msg = (err as Error)?.message ?? String(err);
    if (msg.includes("no heartbeat record")) return null;
    console.warn(`[agent-heartbeat] heartbeat read failed for slot ${slot} (treating as missing):`, err);
    return null;
  }
}
