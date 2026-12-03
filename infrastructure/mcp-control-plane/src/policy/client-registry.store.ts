import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { RedisQuotaExhaustedError, responseIndicatesQuotaExhaustion, runWithAccountChain, type RedisAccountConfig, buildAccountChain } from "../lib/redis_chain.js";
import { getSupabaseConfig, supabaseHeaders } from "../adapters/supabase/index.js";

export interface PersistedClientRecord {
  id: string;
  tenantId?: string;
  name: string;
  provider: string;
  protocol: string;
  role: string;
  scopes: string[];
  /** Tool Exposure Policy: curated discovery surface (chatgpt | readonly). */
  toolProfile?: string;
  createdAt: string;
  updatedAt: string;
  expiresAt?: string;
  lastSeenAt?: string;
  status: string;
  /** #48: revocation context for suspended slots. */
  suspendedReason?: string;
  /** #48: last credential rotation timestamp. */
  rotatedAt?: string;
  tokenHash: string;
}

export interface ClientRegistryStore {
  /** Short backend identifier for boot logs (e.g. "memory", "file", "upstash-chain"). */
  readonly backend: string;
  /** Synchronous snapshot read (memory/file: authoritative; upstash: last-known). */
  load(): PersistedClientRecord[];
  /** Optional async hydration for network-backed stores (called once at boot). */
  loadAsync?(): Promise<PersistedClientRecord[]>;
  save(records: PersistedClientRecord[]): void;
}

export class MemoryClientRegistryStore implements ClientRegistryStore {
  readonly backend = "memory";
  private records: PersistedClientRecord[] = [];

  load(): PersistedClientRecord[] {
    return this.records.map((record) => ({ ...record, scopes: [...record.scopes] }));
  }

  save(records: PersistedClientRecord[]): void {
    this.records = records.map((record) => ({ ...record, scopes: [...record.scopes] }));
  }
}

export class JsonFileClientRegistryStore implements ClientRegistryStore {
  readonly backend = "file";

  constructor(private readonly filePath: string) {}

  load(): PersistedClientRecord[] {
    if (!existsSync(this.filePath)) return [];
    const parsed: unknown = JSON.parse(readFileSync(this.filePath, "utf8"));
    if (!Array.isArray(parsed)) throw new Error("MCP client registry must contain an array");
    return parsed as PersistedClientRecord[];
  }

  save(records: PersistedClientRecord[]): void {
    mkdirSync(dirname(this.filePath), { recursive: true });
    const temporaryPath = `${this.filePath}.tmp`;
    writeFileSync(temporaryPath, `${JSON.stringify(records, null, 2)}\n`, { mode: 0o600 });
    renameSync(temporaryPath, this.filePath);
  }
}

/**
 * Upstash-backed client registry (#1421) — survives tower redeploys AND
 * instance restarts by storing the registry as one JSON document on the
 * existing multi-account chain (primary → secondary → … → quinary, same
 * accounts the agent heartbeats use).
 *
 * Write path: every `save()` updates the in-process snapshot immediately and
 * schedules a debounced flush to ALL reachable accounts (best-effort each).
 * The debounce is quota-aware (#1438): stable mutations (register/approve/
 * revoke/rotate/role) flush after 5s; volatile-only changes (resolveClient's
 * lastSeenAt bumps on every authenticated call) flush at most every 5 minutes.
 * Read path: `loadAsync()` at boot walks the chain and takes the first
 * reachable account's copy; `load()` returns the last-known snapshot.
 */
export class UpstashClientRegistryStore implements ClientRegistryStore {
  readonly backend = "upstash-chain";

  private static readonly STABLE_FLUSH_MS = 5_000;
  private static readonly VOLATILE_FLUSH_MS = 300_000;
  private static readonly REST_TIMEOUT_MS = 10_000;
  /** #2588: retry cadence after a failed flush (Render sleep / transient outage). */
  private static readonly FLUSH_RETRY_INITIAL_MS = 30_000;
  private static readonly FLUSH_RETRY_MAX_MS = 300_000;

  private snapshot: PersistedClientRecord[] = [];
  private lastStableJson = "";
  private flushTimer: NodeJS.Timeout | null = null;
  private flushing = false;
  private flushQueuedAgain = false;
  private flushRetryTimer: NodeJS.Timeout | null = null;
  private flushRetryDelayMs = UpstashClientRegistryStore.FLUSH_RETRY_INITIAL_MS;

  constructor(private readonly key: string = process.env.MCP_CLIENT_REGISTRY_KEY || "supremeai:mcp:client-registry") {}

  /** Lazy chain construction — env may be injected after import (Infisical pull in main()). */
  private chain() {
    return buildAccountChain().filter((account) => account.restUrl && account.restToken);
  }

  private async restCall(account: RedisAccountConfig, command: unknown[]): Promise<unknown> {
    const res = await fetch(account.restUrl as string, {
      method: "POST",
      headers: { Authorization: `Bearer ${account.restToken}`, "Content-Type": "application/json" },
      body: JSON.stringify(command),
      signal: AbortSignal.timeout(UpstashClientRegistryStore.REST_TIMEOUT_MS),
    });
    if (!res.ok) {
      // #110: quota-shape detection aligned with the other routed paths —
      // the RedisQuotaExhaustedError is what runWithAccountChain marks into
      // cooldown. (This store previously had NO quota marking at all.)
      const errText = await res.text().catch(() => "");
      if (responseIndicatesQuotaExhaustion(res.status, errText)) {
        throw new RedisQuotaExhaustedError(
          account.label,
          `Upstash REST [${account.label}] দৈনিক কোটা শেষ — UTC রিসেট পর্যন্ত cooldown`,
        );
      }
      throw new Error(`Upstash REST returned HTTP ${res.status}`);
    }
    const payload = (await res.json()) as { result?: unknown; error?: string };
    if (payload.error) throw new Error(`Upstash error: ${payload.error}`);
    return payload.result;
  }

  load(): PersistedClientRecord[] {
    return this.snapshot.map((record) => ({ ...record, scopes: [...record.scopes] }));
  }

  async loadAsync(): Promise<PersistedClientRecord[]> {
    // #110: the hydration walk routes through the single account-chain engine
    // (REST-only via skip), replacing the hand-rolled loop. The fail-closed
    // semantics and error text below are byte-identical to the old loop: an
    // UNREACHABLE store must never look like an empty one (#48 Invariant 5).
    const chain = this.chain();
    const chainLength = chain.length;
    try {
      const { value } = await runWithAccountChain(
        async (account) => {
          const result = await this.restCall(account, ["GET", this.key]);
          if (result == null) return [] as PersistedClientRecord[]; // reachable account, fresh registry — nothing stored yet
          const parsed: unknown = JSON.parse(String(result));
          if (!Array.isArray(parsed)) throw new Error("stored registry is not an array");
          this.snapshot = parsed as PersistedClientRecord[];
          this.lastStableJson = stableJson(this.snapshot);
          return this.load();
        },
        {
          skip: (account) => !account.restUrl || !account.restToken,
          aggregateError: (attempts) =>
            new Error(
              `all ${chainLength} chain account(s) failed: ${attempts
                .map((a) => `${a.account}: ${a.error ?? "unknown error"}`)
                .join(" | ")}`,
            ),
        },
      );
      return value;
    } catch (err) {
      const reason = chainLength === 0
        ? "no reachable Upstash account configured (set UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN)"
        : err instanceof Error
          ? err.message
          : String(err);
      console.error(`[client-registry] hydration failed (${reason})`);
      throw new Error(`Client registry store unverifiable: ${reason}`);
    }
  }

  save(records: PersistedClientRecord[]): void {
    this.snapshot = records.map((record) => ({ ...record, scopes: [...record.scopes] }));
    const stable = stableJson(this.snapshot);
    const stableChanged = stable !== this.lastStableJson;
    if (stableChanged) this.lastStableJson = stable;
    // Stable mutations flush fast; lastSeenAt-only churn flushes on the slow cadence.
    this.scheduleFlush(stableChanged ? UpstashClientRegistryStore.STABLE_FLUSH_MS : UpstashClientRegistryStore.VOLATILE_FLUSH_MS);
  }

  private scheduleFlush(delayMs: number): void {
    if (this.flushTimer) clearTimeout(this.flushTimer);
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      void this.flush();
    }, delayMs);
    this.flushTimer.unref?.();
  }

  private async flush(): Promise<void> {
    if (this.flushing) { this.flushQueuedAgain = true; return; }
    this.flushing = true;
    let failures: string[] = [];
    let chainLength = 0;
    try {
      do {
        this.flushQueuedAgain = false;
        const chain = this.chain();
        chainLength = chain.length;
        if (chain.length === 0) return;
        const body = JSON.stringify(this.snapshot);
        const results = await Promise.allSettled(
          chain.map((account) => this.restCall(account, ["SET", this.key, body])),
        );
        failures = results
          .map((r, i) => (r.status === "rejected" ? `${chain[i].label}: ${String(r.reason)}` : null))
          .filter(Boolean) as string[];
        if (failures.length > 0) {
          console.error(`[client-registry] flush partial failure (${failures.length}/${chain.length}): ${failures.join(" | ")}`);
        }
      } while (this.flushQueuedAgain);
    } finally {
      this.flushing = false;
    }
    // #2588 persistence reliability: previously a failed flush was only retried
    // when some LATER mutation called save() again — if nothing else touched the
    // registry, the snapshot was silently lost on the next restart (the exact
    // "memory-mode data loss" symptom). Now a dirty snapshot with a reachable
    // chain keeps retrying with exponential backoff until a clean flush lands.
    if (failures.length > 0 && chainLength > 0) {
      this.flushRetryDelayMs = Math.min(this.flushRetryDelayMs * 2, UpstashClientRegistryStore.FLUSH_RETRY_MAX_MS);
      this.scheduleFlushRetry();
    } else {
      this.clearFlushRetry();
    }
  }

  private scheduleFlushRetry(): void {
    if (this.flushRetryTimer) return;
    this.flushRetryTimer = setTimeout(() => {
      this.flushRetryTimer = null;
      void this.flush();
    }, this.flushRetryDelayMs);
    this.flushRetryTimer.unref?.();
  }

  private clearFlushRetry(): void {
    if (this.flushRetryTimer) {
      clearTimeout(this.flushRetryTimer);
      this.flushRetryTimer = null;
    }
    this.flushRetryDelayMs = UpstashClientRegistryStore.FLUSH_RETRY_INITIAL_MS;
  }
}

/** lastSeenAt is volatile (bumped on every authenticated resolve) — excluded from change detection. */
function stableJson(records: PersistedClientRecord[]): string {
  return JSON.stringify(records.map(({ lastSeenAt: _lastSeenAt, ...rest }) => rest));
}

/**
 * Supabase-backed client registry (#1135 ফেজ P1) — `public.mcp_clients` টেবিলই
 * client identity/role-এর একক authoritative DB source of truth। Upstash-chain
 * store-এর সাথে একই চুক্তি (debounced stable/volatile flush, exponential retry,
 * fail-closed hydration: UNREACHABLE store কখনো খালি দেখাবে না — #48 Invariant 5),
 * শুধু ব্যাকএন্ড PostgREST। রো-ম্যাপিং snake_case ↔ camelCase; `scopes` jsonb array।
 *
 * নির্বাচন: `MCP_CLIENT_REGISTRY_BACKEND=supabase` সেট থাকলেই এই ব্যাকএন্ড চলে —
 * explicit opt-in (নীরব migration নয়); কনফিগ না থাকলে loadAsync সৎ fail-closed
 * ("Client registry store unverifiable") — কখনো নীরব-খালি নয়।
 */
export class SupabaseClientRegistryStore implements ClientRegistryStore {
  readonly backend = "supabase-mcp-clients";

  private static readonly STABLE_FLUSH_MS = 5_000;
  private static readonly VOLATILE_FLUSH_MS = 300_000;
  private static readonly REST_TIMEOUT_MS = 10_000;
  private static readonly FLUSH_RETRY_INITIAL_MS = 30_000;
  private static readonly FLUSH_RETRY_MAX_MS = 300_000;

  private snapshot: PersistedClientRecord[] = [];
  private lastStableJson = "";
  private flushTimer: NodeJS.Timeout | null = null;
  private flushing = false;
  private flushQueuedAgain = false;
  private flushRetryTimer: NodeJS.Timeout | null = null;
  private flushRetryDelayMs = SupabaseClientRegistryStore.FLUSH_RETRY_INITIAL_MS;

  constructor(
    private readonly accountId: string = "supabase-primary",
    private readonly table: string = process.env.MCP_CLIENT_REGISTRY_TABLE || "mcp_clients",
  ) {}

  load(): PersistedClientRecord[] {
    return this.snapshot.map((record) => ({ ...record, scopes: [...record.scopes] }));
  }

  /** PostgREST থেকে পূর্ণ রেজিস্ট্রি হাইড্রেট — boot-এ একবার। */
  async loadAsync(): Promise<PersistedClientRecord[]> {
    const { url, apiKey } = getSupabaseConfig(this.accountId);
    try {
      const res = await fetch(`${url}/rest/v1/${this.table}?select=*`, {
        headers: supabaseHeaders(apiKey),
        signal: AbortSignal.timeout(SupabaseClientRegistryStore.REST_TIMEOUT_MS),
      });
      if (!res.ok) {
        const errText = await res.text().catch(() => "");
        throw new Error(`PostgREST returned HTTP ${res.status}: ${errText.slice(0, 200)}`);
      }
      const parsed: unknown = await res.json();
      if (!Array.isArray(parsed)) throw new Error("stored registry is not an array");
      this.snapshot = (parsed as Record<string, unknown>[]).map(rowToRecord);
      this.lastStableJson = stableJson(this.snapshot);
      return this.load();
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      console.error(`[client-registry] supabase hydration failed (${reason})`);
      throw new Error(`Client registry store unverifiable: ${reason}`);
    }
  }

  save(records: PersistedClientRecord[]): void {
    this.snapshot = records.map((record) => ({ ...record, scopes: [...record.scopes] }));
    const stable = stableJson(this.snapshot);
    const stableChanged = stable !== this.lastStableJson;
    if (stableChanged) this.lastStableJson = stable;
    this.scheduleFlush(stableChanged ? SupabaseClientRegistryStore.STABLE_FLUSH_MS : SupabaseClientRegistryStore.VOLATILE_FLUSH_MS);
  }

  /** টেস্ট/ops-লেনে অবিলম্বে flush — debounce সাপেক্ষে নয়। */
  async flushNow(): Promise<void> {
    this.scheduleFlush(0);
    if (this.flushTimer) { clearTimeout(this.flushTimer); this.flushTimer = null; }
    await this.flush();
  }

  private scheduleFlush(delayMs: number): void {
    if (this.flushTimer) clearTimeout(this.flushTimer);
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      void this.flush();
    }, delayMs);
    this.flushTimer.unref?.();
  }

  private async flush(): Promise<void> {
    if (this.flushing) { this.flushQueuedAgain = true; return; }
    this.flushing = true;
    let ok = false;
    try {
      do {
        this.flushQueuedAgain = false;
        const { url, apiKey } = getSupabaseConfig(this.accountId);
        const body = JSON.stringify(this.snapshot.map(recordToRow));
        const res = await fetch(`${url}/rest/v1/${this.table}?on_conflict=id`, {
          method: "POST",
          headers: { ...supabaseHeaders(apiKey), Prefer: "resolution=merge-duplicates,return=minimal" },
          body,
          signal: AbortSignal.timeout(SupabaseClientRegistryStore.REST_TIMEOUT_MS),
        });
        if (res.ok || res.status === 201 || res.status === 204) {
          ok = true;
        } else {
          const errText = await res.text().catch(() => "");
          console.error(`[client-registry] supabase flush failed HTTP ${res.status}: ${errText.slice(0, 200)}`);
        }
      } while (this.flushQueuedAgain);
    } catch (err) {
      console.error(`[client-registry] supabase flush error: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      this.flushing = false;
    }
    // #2588 চুক্তির মতোই: dirty snapshot সৎভাবে পুনঃপ্রচেষ্টা করবে — নীরব-লস নয়।
    if (!ok) {
      this.flushRetryDelayMs = Math.min(this.flushRetryDelayMs * 2, SupabaseClientRegistryStore.FLUSH_RETRY_MAX_MS);
      this.scheduleFlushRetry();
    } else {
      this.clearFlushRetry();
    }
  }

  private scheduleFlushRetry(): void {
    if (this.flushRetryTimer) return;
    this.flushTimer?.unref?.();
    this.flushRetryTimer = setTimeout(() => {
      this.flushRetryTimer = null;
      void this.flush();
    }, this.flushRetryDelayMs);
    this.flushRetryTimer.unref?.();
  }

  private clearFlushRetry(): void {
    if (this.flushRetryTimer) {
      clearTimeout(this.flushRetryTimer);
      this.flushRetryTimer = null;
      this.flushRetryDelayMs = SupabaseClientRegistryStore.FLUSH_RETRY_INITIAL_MS;
    }
  }
}

/** DB row (snake_case) → PersistedClientRecord (camelCase); অজানা ফিল্ড বাদ। */
function rowToRecord(row: Record<string, unknown>): PersistedClientRecord {
  const scopes = Array.isArray(row.scopes) ? (row.scopes as string[]) : [];
  const record: PersistedClientRecord = {
    id: String(row.id ?? ""),
    tenantId: row.tenant_id ? String(row.tenant_id) : undefined,
    name: String(row.name ?? ""),
    provider: String(row.provider ?? ""),
    protocol: String(row.protocol ?? ""),
    role: String(row.role ?? "viewer"),
    scopes,
    createdAt: String(row.created_at ?? ""),
    updatedAt: String(row.updated_at ?? ""),
    status: String(row.status ?? "pending"),
    tokenHash: String(row.token_hash ?? ""),
  };
  if (row.tool_profile) record.toolProfile = String(row.tool_profile);
  if (row.expires_at) record.expiresAt = String(row.expires_at);
  if (row.last_seen_at) record.lastSeenAt = String(row.last_seen_at);
  if (row.suspended_reason) record.suspendedReason = String(row.suspended_reason);
  if (row.rotated_at) record.rotatedAt = String(row.rotated_at);
  return record;
}

/** PersistedClientRecord → DB row; undefined ফিল্ড null হয় (PostgREST upsert-চুক্তি)। */
function recordToRow(record: PersistedClientRecord): Record<string, unknown> {
  return {
    id: record.id,
    tenant_id: record.tenantId ?? null,
    name: record.name,
    provider: record.provider,
    protocol: record.protocol,
    role: record.role,
    scopes: record.scopes,
    tool_profile: record.toolProfile ?? null,
    created_at: record.createdAt,
    updated_at: record.updatedAt,
    expires_at: record.expiresAt ?? null,
    last_seen_at: record.lastSeenAt ?? null,
    status: record.status,
    suspended_reason: record.suspendedReason ?? null,
    rotated_at: record.rotatedAt ?? null,
    token_hash: record.tokenHash,
  };
}

export function createClientRegistryStore(filePath?: string): ClientRegistryStore {
  if (filePath) return new JsonFileClientRegistryStore(filePath);
  // বাংলা মন্তব্য (#1135 ফেজ P1): DB SSOT-পথ explicit opt-in — নীরব migration নয়।
  // default আগের মতোই upstash-chain; `MCP_CLIENT_REGISTRY_BACKEND=supabase` দিলে
  // mcp_clients টেবিল authoritative (কনফিগ না থাকলে loadAsync সৎ fail-closed)।
  const backend = (process.env.MCP_CLIENT_REGISTRY_BACKEND || "upstash").toLowerCase();
  if (backend === "supabase") return new SupabaseClientRegistryStore();
  return new UpstashClientRegistryStore();
}
