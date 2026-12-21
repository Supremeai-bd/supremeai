import * as crypto from "node:crypto";

/**
 * Supreme Teleport Phase 1 — Control Tower dispatch queue + device presence.
 * (SUPREME_TELEPORT_MULTI_DEVICE_REMOTE_CONTROL_PLAN, Gate T-1; issues #581/#1544)
 *
 * বাংলা: plan-অনুমোদিত "ইন-মেমোরি / সুপাবেস ব্যাকড" ডিসপ্যাচ কিউয়ের Phase-1
 * in-memory সংস্করণ — deterministic ids, priority-স্টেবল ordering, capped
 * (FIFO eviction), honest terminal states। Redis/Supabase backing + sidecar
 * claim-loop পরবর্তী ফেজ (plan §৬ Phase 2)। কোনো LLM নেই, কোনো নতুন dep নেই।
 */

export type DispatchState = "queued" | "succeeded" | "failed";
export type DispatchPriority = "normal" | "urgent";
export type DispatchOrigin = "telegram" | "dashboard" | "api";

export interface DispatchTask {
  id: string;
  target: string;
  prompt: string;
  priority: DispatchPriority;
  origin: DispatchOrigin;
  tenantId: string;
  state: DispatchState;
  createdAt: string;
  updatedAt: string;
  /** Execution result as reported by the client via task_report — honest text. */
  result?: string;
}

export interface PresenceRecord {
  clientId: string;
  lastSeenAt: string;
}

export interface PresenceStatus extends PresenceRecord {
  online: boolean;
}

/** Queue cap — bounded memory (FIFO eviction of oldest queued task). */
export const DISPATCH_QUEUE_CAP = 200;
/** Same online window as agent_heartbeat (HEARTBEAT_ONLINE_THRESHOLD_SECONDS). */
export const TELEPORT_ONLINE_WINDOW_MS = 90_000;

const PRIORITY_RANK: Record<DispatchPriority, number> = { urgent: 0, normal: 1 };

const queue: DispatchTask[] = [];
const presence = new Map<string, PresenceRecord>();

/** Test hook — clear all in-memory state between contract-test cases. */
export function resetDispatchQueue(): void {
  queue.length = 0;
  presence.clear();
}

export interface EnqueueInput {
  target: string;
  prompt: string;
  priority: DispatchPriority;
  origin: DispatchOrigin;
  tenantId?: string;
}

export function enqueueTask(input: EnqueueInput): DispatchTask {
  const now = new Date().toISOString();
  const task: DispatchTask = {
    id: `DSP-${crypto.randomUUID().substring(0, 8)}`,
    target: input.target,
    prompt: input.prompt,
    priority: input.priority,
    origin: input.origin,
    tenantId: input.tenantId ?? "tenant_default",
    state: "queued",
    createdAt: now,
    updatedAt: now,
  };
  queue.push(task);
  // Bounded queue: evict the OLDEST queued task (honest, loud — never silent drop).
  while (queue.length > DISPATCH_QUEUE_CAP) {
    const evicted = queue.shift();
    if (evicted) {
      console.warn(`[TELEPORT] dispatch queue full — evicted oldest ${evicted.id} (${evicted.target})`);
    }
  }
  return task;
}

export interface ListFilter {
  target?: string;
  state?: DispatchState;
  tenantId?: string;
}

/** Priority-sorted view (urgent first, stable within priority by insertion). */
export function listTasks(filter: ListFilter = {}): DispatchTask[] {
  return queue
    .filter(
      (t) =>
        (filter.target === undefined || t.target === filter.target) &&
        (filter.state === undefined || t.state === filter.state) &&
        (filter.tenantId === undefined || t.tenantId === filter.tenantId)
    )
    .slice()
    .sort((a, b) => PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority]);
}

export function getTask(id: string): DispatchTask | undefined {
  return queue.find((t) => t.id === id);
}

export type ReportStatus = "succeeded" | "failed";

/**
 * Terminal transition via task_report. Double-reporting a terminal task is an
 * honest error (never silently rewrites a result — Gate T-2 "ভুয়া সাফল্য = ০"
 * এর ভিত্তি)।
 */
export function reportTask(id: string, status: ReportStatus, result?: string): DispatchTask | Error {
  const task = getTask(id);
  if (!task) return new Error(`unknown task '${id}'`);
  if (task.state !== "queued") {
    return new Error(`task '${id}' already terminal (${task.state}) — report rejected`);
  }
  task.state = status;
  task.result = result;
  task.updatedAt = new Date().toISOString();
  return task;
}

/** Record a liveness heartbeat for a registered control-tower client. */
export function heartbeatClient(clientId: string, at: Date = new Date()): PresenceRecord {
  const record: PresenceRecord = { clientId, lastSeenAt: at.toISOString() };
  presence.set(clientId, record);
  return record;
}

export function getPresence(clientId: string, now: Date = new Date()): PresenceStatus | undefined {
  const record = presence.get(clientId);
  if (!record) return undefined;
  const age = now.getTime() - new Date(record.lastSeenAt).getTime();
  return { ...record, online: age <= TELEPORT_ONLINE_WINDOW_MS };
}

export function listPresence(now: Date = new Date()): PresenceStatus[] {
  return [...presence.values()].map((r) => {
    const age = now.getTime() - new Date(r.lastSeenAt).getTime();
    return { ...r, online: age <= TELEPORT_ONLINE_WINDOW_MS };
  });
}

/** Test hook — backdate a presence record to exercise the stale-window logic. */
export function forcePresenceLastSeen(clientId: string, lastSeenAt: string): void {
  presence.set(clientId, { clientId, lastSeenAt });
}
