/**
 * PR priority-queue SSOT manipulation — pure core for the `pr_queue.re_rank` tool.
 *
 * বাংলা (rules.yml :: pr_pipeline_policy.dynamic_priority_queue + agent_re_rank_via_mcp):
 * খোলা-PR-প্রসেসিং-ক্রমের SSOT = config/pr_pipeline_queue.yaml; rank = তালিকা-অবস্থান।
 * এজেন্টরা এই লিব-ভিত্তিক Tower-টুল দিয়ে এক-কলে রি-র‍্যাঙ্ক করে — পুরো-ফাইল হাতে CAS-পুশ
 * করার দরকার নেই। YAML-নির্ভরতা ইচ্ছাকৃত-নেই: ফাইলের গঠন নির্দিষ্ট (হেডার-মন্তব্য +
 * অভিন্ন-এন্ট্রি-ব্লক) — byte-stable parse/serialize হেডার অক্ষত রাখে।
 */

export const QUEUE_PATH = "config/pr_pipeline_queue.yaml";
export const QUEUE_REPO = "Supremeai-bd/supremeai";

export const KNOWN_REPOS = ["supremeai", "supremeai-public"] as const;
export const KNOWN_LANES = ["bridge", "agent", "owner-merge"] as const;
export const KNOWN_STATUSES = ["open", "needs-fix", "blocked"] as const;
export const QUEUE_HEADER_MARKER = "queue:";

export interface PrQueueEntry {
  pr: number;
  repo: string;
  level: number;
  lane: string;
  status: string;
  fixNote?: string;
  reason: string;
}

export interface PrQueueOp {
  action: "promote" | "demote" | "set_position" | "add" | "remove" | "set_status";
  pr: number;
  repo?: string;
  position?: number;
  level?: number;
  lane?: string;
  status?: string;
  fixNote?: string;
  reason: string;
  agentId: string;
}

function quoteReason(value: string): string {
  return `"${value.replace(/\\/g, "\\\\").replace(/"/g, "'").replace(/\s+/g, " ").trim()}"`;
}

/** কিউ-ফাইল পার্স → { header (অক্ষত), entries }। */
export function parsePrQueue(text: string): { header: string; entries: PrQueueEntry[] } {
  if (typeof text !== "string" || text.length === 0) throw new Error("empty queue file");
  const marker = text.indexOf(QUEUE_HEADER_MARKER);
  if (marker < 0) throw new Error("queue marker ('queue:') not found");
  const header = text.slice(0, marker);
  const bodyLines = text.slice(marker).split("\n");

  const entries: PrQueueEntry[] = [];
  let current: Partial<PrQueueEntry> | null = null;
  for (const line of bodyLines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("- pr:")) {
      if (current && typeof current.pr === "number") entries.push(current as PrQueueEntry);
      current = { pr: Number(trimmed.slice("- pr:".length).trim()), status: "open" };
      continue;
    }
    if (!current) continue;
    if (trimmed.startsWith("repo:")) current.repo = trimmed.slice("repo:".length).trim();
    else if (trimmed.startsWith("level:")) current.level = Number(trimmed.slice("level:".length).trim());
    else if (trimmed.startsWith("lane:")) current.lane = trimmed.slice("lane:".length).trim();
    else if (trimmed.startsWith("status:")) current.status = trimmed.slice("status:".length).trim();
    else if (trimmed.startsWith("fix_note:")) current.fixNote = trimmed.slice("fix_note:".length).trim().replace(/^"|"$/g, "");
    else if (trimmed.startsWith("reason:")) current.reason = trimmed.slice("reason:".length).trim().replace(/^"|"$/g, "");
  }
  if (current && typeof current.pr === "number") entries.push(current as PrQueueEntry);
  for (const e of entries) {
    if (typeof e.pr !== "number" || !Number.isFinite(e.pr)) throw new Error("malformed entry (pr missing)");
    e.repo = e.repo || "supremeai";
    e.level = typeof e.level === "number" ? e.level : 2;
    e.lane = e.lane || "agent";
    e.status = e.status || "open";
    e.reason = e.reason || "";
  }
  return { header, entries };
}

/** এন্ট্রি-ব্লক সিরিয়ালাইজ (নির্দিষ্ট-ফিল্ড-ক্রম; হেডার byte-অক্ষত)। */
export function serializePrQueue(header: string, entries: PrQueueEntry[]): string {
  const blocks = entries.map((e) => [
    `  - pr: ${e.pr}`,
    `    repo: ${e.repo}`,
    `    level: ${e.level}`,
    `    lane: ${e.lane}`,
    `    status: ${e.status}`,
    ...(e.fixNote ? [`    fix_note: ${quoteReason(e.fixNote)}`] : []),
    `    reason: ${quoteReason(e.reason)}`,
  ].join("\n"));
  return `${header}${QUEUE_HEADER_MARKER}\n${blocks.join("\n")}\n`;
}

/** চুক্তি-যাচাই (test_pr_priority_queue.py-র স্কিমার সাথে ১:১)। */
export function assertValidEntries(entries: PrQueueEntry[]): void {
  if (entries.length === 0) throw new Error("queue must not be empty — board-sweep first");
  const seen = new Set<string>();
  for (const e of entries) {
    if (!Number.isInteger(e.pr) || e.pr <= 0) throw new Error(`invalid pr: ${e.pr}`);
    if (!(KNOWN_REPOS as readonly string[]).includes(e.repo)) {
      throw new Error(`unknown repo '${e.repo}' — cross-repo dimension must never be dropped`);
    }
    if (!(KNOWN_LANES as readonly string[]).includes(e.lane)) throw new Error(`invalid lane '${e.lane}'`);
    if (!Number.isInteger(e.level) || e.level < 1 || e.level > 3) throw new Error(`invalid level ${e.level} (1..3)`);
    if (!(KNOWN_STATUSES as readonly string[]).includes(e.status)) throw new Error(`invalid status '${e.status}'`);
    if ((e.status === "needs-fix" || e.status === "blocked") && !(e.fixNote ?? "").trim()) {
      throw new Error(`PR #${e.pr}: needs-fix/blocked requires fix_note`);
    }
    if (!e.reason.trim()) throw new Error(`PR #${e.pr}: reason is mandatory`);
    const key = `${e.repo}#${e.pr}`;
    if (seen.has(key)) throw new Error(`duplicate queue entry ${key}`);
    seen.add(key);
  }
}

/** বাংলা: level 1..3 যোগাযোগ-শ্রেণি; তালিকার অবস্থানই স্থায়ী manual rank। */
function assertLevel(level: number): number {
  if (!Number.isInteger(level) || level < 1 || level > 3) throw new Error(`invalid level ${level} (1..3)`);
  return level;
}

export interface ReconcileReport {
  dropped: string[];
  added: string[];
  reordered: boolean;
}

/**
 * Reconcile the queue against live open PRs — a merged/closed PR can no longer
 * occupy rank 1 (or any rank). Ported from the Python twin
 * (scripts/ci/sync_pr_queue_labels.py::reconcile_entries) so both consumers of
 * this file behave identically. This runs inside the pr_queue.re_rank handler
 * before every write, so no scheduled job is required to keep the committed
 * file fresh — every agent call self-heals it as a side effect.
 *
 * Fail-safe: if a repo's live set is missing/null (incomplete snapshot or a
 * failed fetch), entries are returned unchanged — a transient GitHub API
 * hiccup must never block a legitimate re-rank call.
 */
export function reconcileLiveQueue(
  entries: PrQueueEntry[],
  live: Record<string, Set<number> | null>,
): { entries: PrQueueEntry[]; report: ReconcileReport } {
  const repos = new Set<string>([...KNOWN_REPOS, ...entries.map((e) => e.repo)]);
  for (const repo of repos) {
    if (!live[repo]) {
      return { entries, report: { dropped: [], added: [], reordered: false } };
    }
  }
  const before = entries.map((e) => `${e.repo}#${e.pr}`);
  const kept = entries.filter((e) => live[e.repo]!.has(e.pr));
  const dropped = entries
    .filter((e) => !live[e.repo]!.has(e.pr))
    .map((e) => `${e.repo}#${e.pr}`);
  const existing = new Set(kept.map((e) => `${e.repo}#${e.pr}`));
  const added: string[] = [];
  for (const repo of [...repos].sort()) {
    for (const pr of [...live[repo]!].sort((a, b) => a - b)) {
      const key = `${repo}#${pr}`;
      if (existing.has(key)) continue;
      kept.push({
        pr, repo, level: 2, lane: repo === "supremeai-public" ? "owner-merge" : "agent",
        status: "open", reason: "auto-reconcile: live open PR (lowest-first)",
      });
      existing.add(key);
      added.push(key);
    }
  }
  const after = kept.map((e) => `${e.repo}#${e.pr}`);
  return { entries: kept, report: { dropped, added, reordered: before.join() !== after.join() } };
}

function move<T>(items: T[], from: number, to: number): T[] {
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(Math.max(0, Math.min(to, next.length)), 0, item);
  return next;
}

/** রি-র‍্যাঙ্ক অপ প্রয়োগ → নতুন entries (immutably)। */
export function applyPrQueueOp(entries: PrQueueEntry[], op: PrQueueOp): PrQueueEntry[] {
  if (!(op.reason ?? "").trim()) throw new Error("reason is required (audit trail)");
  if (!(op.agentId ?? "").trim()) throw new Error("agentId is required (attribution)");
  const repo = op.repo ?? "supremeai";
  const idx = entries.findIndex((e) => e.pr === op.pr && e.repo === repo);

  if (op.action === "add") {
    if (idx >= 0) throw new Error(`duplicate queue entry ${repo}#${op.pr} — use set_status/move instead`);
    const entry: PrQueueEntry = {
      pr: op.pr, repo, level: op.level ?? 2, lane: op.lane ?? "agent",
      status: op.status ?? "open", fixNote: op.fixNote, reason: op.reason,
    };
    const at = op.position ? Math.max(1, op.position) - 1 : entries.length;
    const next = [...entries];
    next.splice(Math.min(at, next.length), 0, entry);
    return next;
  }

  if (idx < 0) throw new Error(`PR #${op.pr} (${repo}) is not in the queue — use action 'add' first`);

  switch (op.action) {
    case "remove": {
      const next = [...entries];
      next.splice(idx, 1);
      return next;
    }
    case "set_status": {
      const status = op.status ?? "open";
      if (!(KNOWN_STATUSES as readonly string[]).includes(status)) throw new Error(`invalid status '${status}'`);
      if ((status === "needs-fix" || status === "blocked") && !(op.fixNote ?? "").trim()) {
        throw new Error("needs-fix/blocked requires fixNote");
      }
      const next = [...entries];
      next[idx] = { ...next[idx], status, fixNote: op.fixNote ?? (status === "open" ? undefined : next[idx].fixNote) };
      if (status === "open") delete next[idx].fixNote;
      return next;
    }
    case "promote":
    case "demote":
    case "set_position": {
      if (op.action === "set_position" && (!op.position || op.position < 1)) {
        throw new Error("set_position requires position >= 1");
      }
      const target = op.action === "promote" ? 0 : op.action === "demote" ? entries.length - 1 : (op.position as number) - 1;
      const next = move(entries, idx, target);
      // বাংলা: level কেবল যোগাযোগ-শ্রেণি; scheduled reconcile তালিকার manual move অক্ষত রাখে
      if (op.level != null) {
        const j = next.findIndex((e) => e.pr === op.pr && e.repo === repo);
        next[j] = { ...next[j], level: assertLevel(op.level) };
      }
      return next;
    }
    default:
      throw new Error(`unknown action '${(op as { action?: string }).action}'`);
  }
}


/** queue:* label যা rank-sync নিজে লেখে — বাকি queue:* (যেমন needs-owner-review) কখনো মোছা যাবে না। */
const SYNC_OWNED_LABELS = new Set(["queue:needs-fix", "queue:blocked"]);
/** এই label থাকলে PR admin-hold-এ — queue-এর বাইরে, rank পায় না (CI sync-এর সাথে একই নিয়ম)। */
export const OWNER_HOLD_LABEL = "queue:needs-owner-review";

/**
 * কিউ-ক্রম + প্রতিটি PR-এর বর্তমান label থেকে নতুন label-সেট (pure)।
 *
 * বাংলা (2026-12-03 বাগ): আগে তালিকার অবস্থান দেখে সবাইকে queue:rank-N দেওয়া হতো —
 * needs-fix/blocked PR-ও rank পেত, আর সব queue:* মুছে ফেলায় admin-hold
 * (queue:needs-owner-review) উঠে যেত। এখন CI sync (sync_pr_queue_labels.py)-এর মতো:
 * - শুধু open ও hold-বিহীন PR rank পায়, rank ক্রমিক (1, 2, 3…) — ফাঁক নেই;
 * - needs-fix/blocked → শুধু status label, rank নয়;
 * - queue:needs-owner-review ও অন্য অপরিচিত queue:* label অক্ষত থাকে।
 * Mergeability (conflict) এখানে দেখা হয় না — সেটা CI sync-এর live চেক ধরে।
 */
export function planQueueLabels(entries: PrQueueEntry[], existing: string[][]): string[][] {
  let rank = 0;
  return entries.map((entry, i) => {
    const current = existing[i] ?? [];
    const keep = current.filter((n) => !n.startsWith("queue:rank-") && !SYNC_OWNED_LABELS.has(n));
    const held = entry.status === "needs-fix" || entry.status === "blocked" || keep.includes(OWNER_HOLD_LABEL);
    const add: string[] = [];
    if (!held) add.push(`queue:rank-${++rank}`);
    if (entry.status === "needs-fix") add.push("queue:needs-fix");
    if (entry.status === "blocked") add.push("queue:blocked");
    return [...keep, ...add];
  });
}
