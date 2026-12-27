import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { RedisQuotaExhaustedError, responseIndicatesQuotaExhaustion, runWithAccountChain, type RedisAccountConfig, buildAccountChain } from "../lib/redis_chain.js";
import { getSupabaseConfig, supabaseHeaders } from "../adapters/supabase/index.js";
import { canonicalRole } from "./roles.js";
import { primeRoleScopes } from "./role-scopes-state.js";
import { randomBytes } from "node:crypto";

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
// বাংলা মন্তব্য (#1328): উভয় network store-এর cadence/snapshot/retry এক বাস্তব code-path।
const REGISTRY_CADENCE = { stable: 5_000, volatile: 300_000, timeout: 10_000, retry: 30_000, retryMax: 300_000 };

abstract class NetworkRegistrySnapshot {
  /** null = hydration not attempted yet; false = attempted and failed. */
  protected hydrationVerified: boolean | null = null;
  private dryRunWarned = false;

  protected snapshot: PersistedClientRecord[] = [];
  protected lastStableJson = "";
  protected abstract scheduleFlush(delayMs: number): void;
  private flushing = false;
  private flushQueuedAgain = false;

  // বাংলা মন্তব্য: single-flight/queued-write state machine দুই backend-এ অভিন্ন।
  protected async serializeFlush(write: () => Promise<void>): Promise<boolean> {
    if (this.flushing) { this.flushQueuedAgain = true; return false; }
    this.flushing = true;
    try {
      do { this.flushQueuedAgain = false; await write(); } while (this.flushQueuedAgain);
    } finally { this.flushing = false; }
    return true;
  }


  load(): PersistedClientRecord[] {
    return this.snapshot.map((record) => ({ ...record, scopes: [...record.scopes] }));
  }

  save(records: PersistedClientRecord[]): void {
    this.snapshot = records.map((record) => ({ ...record, scopes: [...record.scopes] }));
    const stable = stableJson(this.snapshot);
    const changed = stable !== this.lastStableJson;
    if (changed) this.lastStableJson = stable;
    // #48 Invariant 5 (owner audit 2026-12-11): if hydration never verified the
    // operational store, the in-memory map is NOT authoritative. Flushing it
    // would overwrite the real registry (a restart with a missing Upstash env
    // would wipe every registered name on the next mutation) — so dry-run until
    // a loadAsync succeeds. Also stop the retry loop that would otherwise tick
    // forever with a "flush partial failure" every few seconds.
    if (this.hydrationVerified === false) {
      if (!this.dryRunWarned) {
        this.dryRunWarned = true;
        console.error("[client-registry] flush SKIPPED — store was never verified at boot; the in-memory snapshot is authoritative for this process only.");
      }
      return;
    }
    this.scheduleFlush(changed ? REGISTRY_CADENCE.stable : REGISTRY_CADENCE.volatile);
  }
}

/**
 * Owner-inserted rows must be USABLE (owner directive 2026-12-11: "same client
 * name + role in the database is enough"). A hand-written row very often leaves
 * `provider` / `protocol` / `token_hash` NULL — the old hydration rejected the
 * WHOLE table for that (`invalid client registry field: provider`), so every
 * real name became "unknown" and simple auth stopped working for everybody.
 *
 * Two-tier contract, still fail-closed where it matters:
 *   • IDENTITY fields (`id`, `name`) must be non-empty strings — without them
 *     the row cannot be addressed at all, so the table is unverifiable.
 *   • GOVERNANCE fields (`role`, `status`) must be valid — a typo'd/unknown
 *     value denies that row via `decideNameOnlyAuth` (never coerces to a
 *     privileged role).
 *   • Everything else is read LENIENTLY: missing provider/protocol/token_hash
 *     get honest defaults, missing scopes `[]` (role defaults then apply).
 *   • Malformed TYPE (`scopes: [42]`, `role: {admin:true}`) is left to
 *     `rowToRecord`, which still rejects the table (never a silent coercion).
 */
export interface RegistryHydration {
  records: PersistedClientRecord[];
  /** Identity rows dropped because they are not addressable (id/name missing). */
  dropped: number;
  /** Rows kept but marked `pending` because their role/status was unrecognised. */
  quarantined: number;
}

export function parseRegistryRows(rows: unknown[]): RegistryHydration {
  const records: PersistedClientRecord[] = [];
  let dropped = 0;
  let quarantined = 0;
  for (const row of rows) {
    if (!row || typeof row !== "object" || Array.isArray(row)) { dropped += 1; continue; }
    const source = row as Record<string, unknown>;
    const id = typeof source.id === "string" ? source.id.trim() : "";
    const name = typeof source.name === "string" ? source.name.trim() : "";
    if (!id || !name) { dropped += 1; continue; }
    // Unrecognised ROLE cannot be judged: quarantine the row as `pending` (visible
    // on the dashboard, denied at auth) instead of rejecting the whole table.
    // A privileged typo can therefore never be coerced upward.
    const canonical = canonicalRole(typeof source.role === "string" ? source.role : "");
    const role = canonical ?? "viewer";
    let status = typeof source.status === "string" ? source.status.trim() : "";
    if (!["pending", "active", "suspended", "revoked", "expired"].includes(status)) {
      status = "pending";
      quarantined += 1;
    }
    const record = rowToRecord({
      ...source,
      // Owner rows created by hand never carry a credential hash; a per-row
      // random placeholder keeps `token_hash` UNIQUE across rows (the real DB
      // constraint) because it is the only column the upsert refreshes.
      token_hash: typeof source.token_hash === "string" && source.token_hash.trim()
        ? source.token_hash
        : `unset_${id}_${randomBytes(8).toString("hex")}`,
      // Unknown provider is a DASHBOARD LABEL, not authority — "unknown" is honest
      // and keeps the row usable. (rowToRecord still rejects empty strings.)
      provider: typeof source.provider === "string" && source.provider.trim() ? source.provider : "unknown",
      protocol: typeof source.protocol === "string" && source.protocol.trim() ? source.protocol : "streamable-http",
      scopes: Array.isArray(source.scopes) ? source.scopes : [],
      status,
      name,
      role,
      // Audit timestamps carry no authority — a row without them (e.g. inserted
      // through a lane that skipped the column defaults) is stamped at hydration
      // instead of rejecting the table.
      created_at: typeof source.created_at === "string" && source.created_at ? source.created_at : new Date().toISOString(),
      updated_at: typeof source.updated_at === "string" && source.updated_at ? source.updated_at : new Date().toISOString(),
    });
    // An unrecognised role cannot be judged — keep the row VISIBLE but inactive
    // (dashboard shows it; auth denies it) instead of rejecting the table.
    if (canonical === null) { record.status = "pending"; quarantined += 1; }
    records.push(record);
  }
  if (dropped > 0 || quarantined > 0) {
    console.error(`[client-registry] hydration tolerated ${dropped} unaddressable row(s) (dropped) and ${quarantined} unrecognised role/status row(s) (marked pending)`);
  }
  return { records, dropped, quarantined };
}

class RegistryFlushRetry {
  private timer: NodeJS.Timeout | null = null;
  private delayMs = REGISTRY_CADENCE.retry;
  constructor(private readonly retry: () => void) {}

  failed(): void {
    this.delayMs = Math.min(this.delayMs * 2, REGISTRY_CADENCE.retryMax);
    if (this.timer) return;
    this.timer = setTimeout(() => { this.timer = null; this.retry(); }, this.delayMs);
    this.timer.unref?.();
  }

  succeeded(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.delayMs = REGISTRY_CADENCE.retry;
  }
}

export class UpstashClientRegistryStore extends NetworkRegistrySnapshot implements ClientRegistryStore {
  readonly backend = "upstash-chain";


  private flushTimer: NodeJS.Timeout | null = null;
  private readonly flushRetry = new RegistryFlushRetry(() => { void this.flush(); });

  constructor(private readonly key: string = process.env.MCP_CLIENT_REGISTRY_KEY || "supremeai:mcp:client-registry") { super(); }

  /** Lazy chain construction — env may be injected after import (Infisical pull in main()). */
  private chain() {
    return buildAccountChain().filter((account) => account.restUrl && account.restToken);
  }

  private async restCall(account: RedisAccountConfig, command: unknown[]): Promise<unknown> {
    const res = await fetch(account.restUrl as string, {
      method: "POST",
      headers: { Authorization: `Bearer ${account.restToken}`, "Content-Type": "application/json" },
      body: JSON.stringify(command),
      signal: AbortSignal.timeout(REGISTRY_CADENCE.timeout),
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
          if (result == null) { this.hydrationVerified = true; return [] as PersistedClientRecord[]; } // reachable account, fresh registry — nothing stored yet
          const parsed: unknown = JSON.parse(String(result));
          if (!Array.isArray(parsed)) throw new Error("stored registry is not an array");
          const hydration = parseRegistryRows(parsed);
          this.snapshot = hydration.records;
          this.lastStableJson = stableJson(this.snapshot);
          this.hydrationVerified = true;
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
      // বাংলা (CodeQL js/clear-text-logging): err.message থেকে নয় — শুধু
      // static কারণ লগ হয় (chain-less config বনাম redis-chain failure পার্থক্য থাকে)。
      const reason = chainLength === 0
        ? "no reachable Upstash account configured (set UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN)"
        : "redis chain error (details withheld: error text may embed REST credentials)";
      console.error(`[client-registry] hydration failed (${reason})`);
      this.hydrationVerified = false;
      throw new Error(`Client registry store unverifiable: ${reason}`);
    }
  }


  protected scheduleFlush(delayMs: number): void {
    if (this.flushTimer) clearTimeout(this.flushTimer);
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      void this.flush();
    }, delayMs);
    this.flushTimer.unref?.();
  }

  private async flush(): Promise<void> {
    let failures: string[] = [];
    let chainLength = 0;
    const owned = await this.serializeFlush(async () => {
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
    });
    if (!owned || chainLength === 0) return;
    // #2588 persistence reliability: previously a failed flush was only retried
    // when some LATER mutation called save() again — if nothing else touched the
    // registry, the snapshot was silently lost on the next restart (the exact
    // "memory-mode data loss" symptom). Now a dirty snapshot with a reachable
    // chain keeps retrying with exponential backoff until a clean flush lands.
    if (failures.length > 0 && chainLength > 0) {
      this.flushRetry.failed();
    } else {
      this.flushRetry.succeeded();
    }
  }

}

/**
 * Tenant normalisation for hydrated rows (owner audit 2026-12-11). A manually
 * inserted Supabase row frequently has `tenant_id` NULL; such a row authenticates
 * fine but is invisible in every tenant listing (incl. `GET /clients`, where the
 * owner needs it to PATCH the row active). `StoredClient.tenantId` is a required
 * string, so the record is defaulted once, exactly like `registerClient` does.
 */
export function normaliseTenant<T extends { tenantId?: string }>(record: T, fallback = "tenant_default"): T & { tenantId: string } {
  if (typeof record.tenantId !== "string" || !record.tenantId) {
    return { ...record, tenantId: fallback };
  }
  return record as T & { tenantId: string };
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
export class SupabaseClientRegistryStore extends NetworkRegistrySnapshot implements ClientRegistryStore {
  readonly backend = "supabase-mcp-clients";


  private persistedIds = new Set<string>();
  /** শেষ ব্যর্থ flush-এর কারণ/time — `/clients` রেসপন্সে স্বচ্ছভাবে দেখানো হয়। */
  private lastFlushError: string | undefined;
  private lastFlushFailedAt: string | undefined;
  private flushDueAt: number | null = null;
  private flushTimer: NodeJS.Timeout | null = null;
  private readonly flushRetry = new RegistryFlushRetry(() => { void this.flush(); });

  constructor(
    private readonly accountId: string = "supabase-primary",
    private readonly table: string = process.env.MCP_CLIENT_REGISTRY_TABLE || "mcp_clients",
  ) { super(); }


  /** PostgREST থেকে পূর্ণ রেজিস্ট্রি হাইড্রেট — boot-এ একবার। */
  async loadAsync(): Promise<PersistedClientRecord[]> {
    try {
      const { url, apiKey } = getSupabaseConfig(this.accountId);
      // বাংলা মন্তব্য (#1328): PostgREST row cap-কে পূর্ণ auth registry ভাবা যাবে না।
      const records: PersistedClientRecord[] = [];
      const ids = new Set<string>();
      const pageSize = 1000;
      let complete = false;
      for (let page = 0; page < 1000; page++) {
        const offset = records.length;
        const res = await fetch(`${url}/rest/v1/${this.table}?select=*&order=id.asc`, {
          headers: { ...supabaseHeaders(apiKey), "Range-Unit": "items", Range: `${offset}-${offset + pageSize - 1}`, Prefer: "count=exact" },
          signal: AbortSignal.timeout(REGISTRY_CADENCE.timeout),
        });
        if (!res.ok) throw new Error(`PostgREST returned HTTP ${res.status}`);
        const parsed: unknown = await res.json();
        if (!Array.isArray(parsed)) throw new Error("stored registry is not an array");
        // Owner-inserted rows: tolerate missing provider/protocol/token_hash and
        // quarantine unknown role/status instead of rejecting the whole table
        // (a single NULL column used to make EVERY name "unknown").
        const hydration = parseRegistryRows(parsed);
        for (const record of hydration.records) {
          if (ids.has(record.id)) throw new Error("duplicate client id in registry pages");
          ids.add(record.id);
          records.push(record);
        }
        // Completeness is judged on the RAW page (addressable + dropped rows),
        // never on the kept count — a dropped row must not look like a short
        // final page (that would silently accept a truncated registry).
        const count = /\/(\d+)$/.exec(res.headers.get("content-range") || "");
        const total = count ? Number(count[1]) : null;
        const rawSeen = offset + parsed.length;
        if (total !== null ? rawSeen >= total : parsed.length < pageSize) { complete = true; break; }
        if (parsed.length === 0) throw new Error("incomplete client registry page");
      }
      if (!complete) throw new Error("client registry pagination limit exceeded");
      this.snapshot = records;
      this.persistedIds = new Set(records.map((record) => record.id));
      this.lastStableJson = stableJson(this.snapshot);
      this.hydrationVerified = true;
      // বাংলা (2026-12-27): role_scopes priming — fail-soft। টেবিল অনুপস্থিত/অপঠনীয়
      // হলে effectiveClientScopes কোডের defaultClientScopes-এ পড়ে (আগের আচরণ);
      // টেবিলে role-এর scopes থাকলে সেগুলোই জেতে (DB-first)।
      try {
        const scopesRes = await fetch(`${url}/rest/v1/role_scopes?select=role,scopes`, {
          headers: supabaseHeaders(apiKey),
          signal: AbortSignal.timeout(REGISTRY_CADENCE.timeout),
        });
        if (scopesRes.ok) {
          const rows = (await scopesRes.json()) as Array<{ role?: unknown; scopes?: unknown }>;
          if (Array.isArray(rows)) {
            const map: Record<string, string[]> = {};
            for (const row of rows) {
              if (typeof row?.role === "string" && Array.isArray(row.scopes)) {
                map[row.role] = row.scopes.filter((v): v is string => typeof v === "string");
              }
            }
            primeRoleScopes(map);
          }
        } else {
          console.error(`[client-registry] role_scopes fetch HTTP ${scopesRes.status} — code defaults apply`);
        }
      } catch {
        console.error("[client-registry] role_scopes prime failed — code defaults apply");
      }
      return this.load();
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      console.error(`[client-registry] supabase hydration failed (${reason})`);
      this.hydrationVerified = false;
      throw new Error(`Client registry store unverifiable: ${reason}`);
    }
  }


  /** টেস্ট/ops-লেনে অবিলম্বে flush — debounce সাপেক্ষে নয়। */
  async flushNow(): Promise<void> {
    this.scheduleFlush(0);
    if (this.flushTimer) { clearTimeout(this.flushTimer); this.flushTimer = null; }
    this.flushDueAt = null;
    await this.flush();
  }

  protected scheduleFlush(delayMs: number): void {
    // বাংলা মন্তব্য (#1328): volatile traffic যেন pending role/revocation write পিছিয়ে না দেয়।
    const dueAt = Date.now() + delayMs;
    if (this.flushTimer && this.flushDueAt !== null && this.flushDueAt <= dueAt) return;
    if (this.flushTimer) clearTimeout(this.flushTimer);
    this.flushDueAt = dueAt;
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      this.flushDueAt = null;
      void this.flush();
    }, delayMs);
    this.flushTimer.unref?.();
  }

  private async flush(): Promise<void> {
    let ok = false;
    let owned = false;
    try {
      owned = await this.serializeFlush(async () => {
        ok = false;
        const { url, apiKey } = getSupabaseConfig(this.accountId);
        // বাংলা মন্তব্য (#1328): সর্বশেষ iteration ব্যর্থ হলে আগের success retry মুছতে পারবে না।
        ok = false;
        const records = this.load();
        const currentIds = new Set(records.map((record) => record.id));
        const removed = [...this.persistedIds].filter((id) => !currentIds.has(id));
        // শুধু এই store-এ আগে দেখা ও স্থানীয়ভাবে মুছে ফেলা id-ই DELETE হয়;
        // অন্য instance-এর নতুন অজানা DB row কখনো blanket delete নয়।
        for (let offset = 0; offset < removed.length; offset += 100) {
          const literals = removed.slice(offset, offset + 100).map((id) => JSON.stringify(id)).join(",");
          const query = new URLSearchParams({ id: `in.(${literals})` });
          const deleted = await fetch(`${url}/rest/v1/${this.table}?${query}`, {
            method: "DELETE", headers: supabaseHeaders(apiKey),
            signal: AbortSignal.timeout(REGISTRY_CADENCE.timeout),
          });
          if (!deleted.ok) throw new Error(`PostgREST delete failed: HTTP ${deleted.status}`);
        }
        if (records.length > 0) {
          const res = await fetch(`${url}/rest/v1/${this.table}?on_conflict=id`, {
            method: "POST",
            headers: { ...supabaseHeaders(apiKey), Prefer: "resolution=merge-duplicates,return=minimal" },
            body: JSON.stringify(records.map(recordToRow)),
            signal: AbortSignal.timeout(REGISTRY_CADENCE.timeout),
          });
          if (!res.ok) throw new Error(`PostgREST upsert failed: HTTP ${res.status}`);
        }
        this.persistedIds = currentIds;
        this.lastFlushError = undefined;
        this.lastFlushFailedAt = undefined;
        ok = true;
      });
    } catch (err) {
      owned = true;
      // Audit fix 2026-12-07 (honesty / #2724 spirit): ব্যর্থ flush মানে DB-র role/status
      // এখন Tower-এর মেমোরি snapshot-এর সাথে মিলছে না — এটা নীরব লগ নয়। retry-ই
      // পুনরুদ্ধার-পথ, কিন্তু operator দেখতে পাবে এবং `/clients` রেসপন্সও
      // `registrySync` দিয়ে সত্যিটা জানাবে (নিচে syncState)।
      this.lastFlushError = err instanceof Error ? err.message : String(err);
      this.lastFlushFailedAt = new Date().toISOString();
      console.error(`[client-registry] ⚠️  supabase flush FAILED — registry DB drift: ${this.lastFlushError}`);
    }
    if (!owned) return;
    // #2588 চুক্তির মতোই: dirty snapshot সৎভাবে পুনঃপ্রচেষ্টা করবে — নীরব-লস নয়।
    if (!ok) {
      this.flushRetry.failed();
    } else {
      this.flushRetry.succeeded();
    }
  }

}

/** DB row (snake_case) → PersistedClientRecord (camelCase); অজানা ফিল্ড বাদ। */
function rowToRecord(row: Record<string, unknown>): PersistedClientRecord {
  // বাংলা মন্তব্য (#1328): malformed identity/role/scopes কখনো coercion দিয়ে বৈধ নয়।
  if (!row || typeof row !== "object" || Array.isArray(row)) throw new Error("invalid client registry row");
  for (const key of ["id", "name", "provider", "protocol", "role", "created_at", "updated_at", "status", "token_hash"]) {
    if (typeof row[key] !== "string" || !(row[key] as string).trim()) throw new Error(`invalid client registry field: ${key}`);
  }
  if (!Array.isArray(row.scopes) || !row.scopes.every((scope) => typeof scope === "string")) throw new Error("invalid client registry scopes");
  // Audit fix 2026-12-07: মিন্টেবল ৪-স্তর ল্যাডার SSOT (policy/roles.ts) — হাতে লেখা
  // তালিকা নয়, তাই DB/API/tool-এর সাথে drift হবে না।
  if (canonicalRole(row.role) !== row.role) throw new Error("invalid client registry role");
  if (!["pending", "active", "suspended", "revoked", "expired"].includes(row.status as string)) throw new Error("invalid client registry status");
  for (const key of ["tenant_id", "tool_profile", "expires_at", "last_seen_at", "suspended_reason", "rotated_at"]) {
    if (row[key] != null && typeof row[key] !== "string") throw new Error(`invalid client registry field: ${key}`);
  }
  if (row.expires_at != null && !Number.isFinite(Date.parse(row.expires_at as string))) throw new Error("invalid client registry expiry");
  const scopes = Array.isArray(row.scopes) ? (row.scopes as string[]) : [];
  const record: PersistedClientRecord = {
    id: String(row.id ?? ""),
    // Python hub rows can carry a NULL tenant_id (the registry.sql shape); the
    // record simply stays un-tenanted and the caller defaults it fail-closed.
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
    // Audit fix 2026-12-07 (live-DB drift): লাইভ `mcp_clients` টেবিলে Python hub
    // (mcp_hub.py) `token_prefix NOT NULL` লিখে/পড়ে, কিন্তু এই store-এর upsert
    // সেটা পাঠাত না — ফলে `MCP_CLIENT_REGISTRY_BACKEND=supabase` চালু করলেই
    // প্রতিটি flush NOT NULL violation-এ ব্যর্থ হতো, অথচ failure শুধু log হয়ে
    // dashboard-এ client দেখাত (silent authority drift)। এখন upsert-এ prefix যায়।
    // শুধু audit-safe প্রথম ১২ অক্ষর — কাঁচা টোকেন কখনো নয়।
    token_prefix: record.tokenHash.slice(0, 12),
  };
}

export function createClientRegistryStore(filePath?: string): ClientRegistryStore {
  if (filePath) return new JsonFileClientRegistryStore(filePath);
  // বাংলা মন্তব্য (owner directive 2026-12-15, SSOT): **database = একমাত্র
  // authentication source** — তাই default backend এখন `supabase`
  // (`public.mcp_clients` টেবিল)। `MCP_CLIENT_REGISTRY_BACKEND=upstash` দিলে
  // legacy chain-এ নামা যায়; কনফিগ না থাকলে loadAsync সৎ fail-closed।
  const backend = (process.env.MCP_CLIENT_REGISTRY_BACKEND || "supabase").toLowerCase();
  if (backend === "supabase") return new SupabaseClientRegistryStore();
  return new UpstashClientRegistryStore();
}
