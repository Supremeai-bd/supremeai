import { httpRequest } from "../lib/http.js";
import { getSupabaseConfig, supabaseHeaders } from "../adapters/supabase/index.js";

// বাংলা মন্তব্য (#1182, root-fix): এই মডিউল আগে একটি লোকাল JSON ফাইলে
// (data/learning_store.json) লিখত — infrastructure/mcp-control-plane Render
// সার্ভিসটি `plan: free` এবং কোনো persistent disk সংযুক্ত নেই (render.yaml
// যাচাই-করা), তাই প্রতিটি redeploy এবং free-tier scale-to-zero সাইকেলে পুরো
// কন্টেইনার ফাইলসিস্টেম মুছে যায় — সাথে প্রতিটি রেকর্ড করা learning-ও। এটাই
// memory_learning_stats চিরকাল শূন্য দেখানোর আসল কারণ (কোনো agent কখনো কল
// করেনি নয় — যা-ই রেকর্ড হতো তা কেউ দেখার আগেই মুছে যেত)।
//
// এখন `public.tower_agent_learnings` (Supabase, RLS চালু + শূন্য policy =
// service_role-only, এই প্রজেক্টের অন্য প্রতিটি Tower-অভ্যন্তরীণ টেবিলের মতোই)
// authoritative স্টোর। Supabase কনফিগার না থাকলে সৎ ব্যর্থতা — পুরনো
// নীরব-ডেটা-লস প্যাটার্নে নীরবে ফিরে যাওয়া হবে না।

const TABLE = "tower_agent_learnings";
const ACCOUNT_ID = "supabase-primary";

export type MemoryTier = "episodic" | "semantic" | "procedural";
export type MemoryStatus = "candidate" | "trusted" | "quarantined";

export interface LearningRecord {
  id: string;
  tier: MemoryTier;
  fact: string;
  evidence: Record<string, unknown>;
  status: MemoryStatus;
  verifiedBy: string | null;
  contradictionWith: string | null;
  createdAt: string;
  promotedAt: string | null;
}

/** DB row shape (snake_case) <-> LearningRecord (camelCase). */
interface LearningRow {
  id: string;
  tier: MemoryTier;
  fact: string;
  evidence: Record<string, unknown> | null;
  status: MemoryStatus;
  verified_by: string | null;
  contradiction_with: string | null;
  created_at: string;
  promoted_at: string | null;
}

function rowToRecord(row: LearningRow): LearningRecord {
  return {
    id: row.id,
    tier: row.tier,
    fact: row.fact,
    evidence: row.evidence ?? {},
    status: row.status,
    verifiedBy: row.verified_by,
    contradictionWith: row.contradiction_with,
    createdAt: row.created_at,
    promotedAt: row.promoted_at,
  };
}

function restUrl(path: string): string {
  const { url } = getSupabaseConfig(ACCOUNT_ID);
  return `${url.replace(/\/+$/, "")}/rest/v1/${path}`;
}

function headers(): Record<string, string> {
  const { apiKey } = getSupabaseConfig(ACCOUNT_ID);
  return supabaseHeaders(apiKey);
}

async function fetchRows(query: string): Promise<LearningRow[]> {
  const res = await httpRequest<LearningRow[]>(restUrl(`${TABLE}?${query}`), { headers: headers() });
  if (!res.ok) throw new Error(`tower_agent_learnings query failed: HTTP ${res.status}`);
  return Array.isArray(res.data) ? res.data : [];
}

async function insertRow(row: Omit<LearningRow, "created_at">): Promise<LearningRow> {
  const res = await httpRequest<LearningRow[]>(restUrl(TABLE), {
    method: "POST",
    headers: { ...headers(), Prefer: "return=representation" },
    body: row,
  });
  if (!res.ok || !Array.isArray(res.data) || res.data.length === 0) {
    throw new Error(`tower_agent_learnings insert failed: HTTP ${res.status}`);
  }
  return res.data[0];
}

const NEGATION_TOKENS = new Set(["not", "never", "no", "avoid", "block", "don't", "dont", "without", "disable", "reject"]);

function tokenize(text: string): Set<string> {
  return new Set(
    text
      .toLowerCase()
      .replace(/[^a-z0-9\s]/g, " ")
      .split(/\s+/)
      .filter((t) => t.length >= 3),
  );
}

function hasNegation(text: string): boolean {
  const tokens = tokenize(text);
  for (const t of tokens) if (NEGATION_TOKENS.has(t)) return true;
  return false;
}

function overlap(a: Set<string>, b: Set<string>): number {
  let n = 0;
  for (const t of a) if (b.has(t)) n++;
  return n;
}

/**
 * Quality gate: a candidate learning may only be promoted to `trusted`
 * when (a) a verifier identity is supplied and (b) no contradiction with
 * an existing trusted fact in the same tier is detected.
 */
export async function evaluateLearning(input: {
  tier: MemoryTier;
  fact: string;
  evidence: Record<string, unknown>;
  verifiedBy: string | null;
}): Promise<{ status: MemoryStatus; contradictionWith: string | null; reason: string }> {
  const newTokens = tokenize(input.fact);
  // বাংলা মন্তব্য: শুধু একই tier-এর trusted রেকর্ড টানা হয় — কন্ট্রাডিকশন-চেক
  // ছোট, bounded সেট নিয়ে কাজ করে (টেবিল বড় হলেও রাউন্ডট্রিপ সস্তাই থাকে)।
  const sameTierTrusted = await fetchRows(
    `select=id,fact&tier=eq.${encodeURIComponent(input.tier)}&status=eq.trusted&limit=500`,
  );

  let contradictionWith: string | null = null;
  for (const existing of sameTierTrusted) {
    const existingTokens = tokenize(existing.fact);
    if (overlap(newTokens, existingTokens) >= 3) {
      if (hasNegation(input.fact) !== hasNegation(existing.fact)) {
        contradictionWith = existing.id;
        break;
      }
    }
  }

  if (contradictionWith) {
    return { status: "quarantined", contradictionWith, reason: "Contradiction detected against trusted fact; quarantined for review." };
  }

  if (input.verifiedBy && input.verifiedBy.trim().length > 0) {
    return { status: "trusted", contradictionWith: null, reason: "Verified by supplied verifier; promoted to trusted." };
  }

  return { status: "candidate", contradictionWith: null, reason: "No verifier supplied; stored as candidate (not trusted)." };
}

export async function recordLearning(input: {
  tier: MemoryTier;
  fact: string;
  evidence?: Record<string, unknown>;
  verifiedBy?: string | null;
}): Promise<LearningRecord> {
  const gate = await evaluateLearning({
    tier: input.tier,
    fact: input.fact,
    evidence: input.evidence ?? {},
    verifiedBy: input.verifiedBy ?? null,
  });

  const nowPromoted = gate.status === "trusted" ? new Date().toISOString() : null;
  const row = await insertRow({
    id: `learn-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    tier: input.tier,
    fact: input.fact,
    evidence: input.evidence ?? {},
    status: gate.status,
    verified_by: input.verifiedBy ?? null,
    contradiction_with: gate.contradictionWith,
    promoted_at: nowPromoted,
  });

  return rowToRecord(row);
}

export async function recallLearnings(input: {
  query?: string;
  tier?: MemoryTier | null;
  status?: MemoryStatus | null;
  limit?: number;
}): Promise<LearningRecord[]> {
  const limit = Math.min(Math.max(1, input.limit ?? 20), 100);
  const filters: string[] = [];
  if (input.tier) filters.push(`tier=eq.${encodeURIComponent(input.tier)}`);
  if (input.status) filters.push(`status=eq.${encodeURIComponent(input.status)}`);
  // বাংলা মন্তব্য: টোকেন-ওভারল্যাপ র‍্যাঙ্কিং ইন-মেমরি করা হয় (PostgREST-এ এই
  // ধরনের স্কোরিং নেই) — তাই প্রার্থী-সেট সার্ভার-সাইড ফিল্টার (tier/status)
  // করেই টানা হয়, তারপর ক্লায়েন্ট-সাইডে rank + limit।
  const candidateCap = Math.max(limit * 5, 200);
  filters.push(`order=created_at.desc`, `limit=${candidateCap}`);
  const rows = await fetchRows(`select=*&${filters.join("&")}`);
  let results = rows.map(rowToRecord);

  const qTokens = input.query ? tokenize(input.query) : null;
  if (qTokens && qTokens.size > 0) {
    results = results
      .map((r) => ({ r, score: overlap(qTokens, tokenize(r.fact)) }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map((x) => x.r);
  }

  return results.slice(0, limit);
}

export async function learningStats(): Promise<{
  total: number;
  byTier: Record<MemoryTier, number>;
  byStatus: Record<MemoryStatus, number>;
}> {
  // বাংলা মন্তব্য: শুধু tier/status টানা হয় (fact/evidence নয়) — পরিসংখ্যানের
  // জন্য পুরো রেকর্ড পেলোডের দরকার নেই, নেটওয়ার্ক-সস্তা থাকে।
  const rows = await fetchRows(`select=tier,status&limit=10000`);
  const byTier: Record<MemoryTier, number> = { episodic: 0, semantic: 0, procedural: 0 };
  const byStatus: Record<MemoryStatus, number> = { candidate: 0, trusted: 0, quarantined: 0 };
  for (const r of rows) {
    byTier[r.tier]++;
    byStatus[r.status]++;
  }
  return { total: rows.length, byTier, byStatus };
}
