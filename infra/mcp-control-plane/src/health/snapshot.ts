export interface HealthSnapshot {
  provider: string;
  status: "healthy" | "degraded" | "down" | "circuit_open" | "unknown";
  lastCheckMs: number;
  checkedAt: string;
  latencyMs: number;
  evidence: { kind: "provider_response" | "error" | "timeout"; summary: string };
  impactedServices: string[];
  data?: unknown;
  error?: string;
  consecutiveFailures: number;
}

export function isImpairedHealthStatus(status: string): boolean {
  return ["degraded", "down", "circuit_open", "unreachable", "outage", "error"].includes(status);
}

export class HealthCache {
  private cache = new Map<string, HealthSnapshot>();
  private accountCache = new Map<string, HealthSnapshot>();
  private defaultTtlMs: number;
  // #2710 watchdog increment: sweep-completion telemetry (anti-false-clear —
  // the #2665 live-but-empty class). Stamped by HealthEngine.runFullSweep on
  // every successful completion; exposed via /health so external watchdogs can
  // compute freshness instead of trusting a possibly one-off manual re-seed.
  private lastCompletedSweepMs: number | null = null;
  private sweepCompletions = 0;

  constructor(defaultTtlMs = 30000) {
    this.defaultTtlMs = defaultTtlMs;
  }

  /**
   * Updates or inserts a snapshot into the cache.
   */
  public setSnapshot(snapshot: HealthSnapshot) {
    this.cache.set(snapshot.provider, snapshot);
  }

  /**
   * Retrieves a snapshot for a given provider.
   */
  public getSnapshot(provider: string): HealthSnapshot | undefined {
    return this.cache.get(provider) ?? this.accountCache.get(provider);
  }

  /** Account probes are distinct from provider sweeps and must not inflate aggregate totals. */
  public setAccountSnapshot(snapshot: HealthSnapshot) {
    this.accountCache.set(snapshot.provider, snapshot);
  }

  public getAllAccountSnapshots(): Record<string, HealthSnapshot> {
    return Object.fromEntries(this.accountCache);
  }

  public getDashboardSnapshots(): Record<string, HealthSnapshot> {
    return { ...this.getAllSnapshots(), ...this.getAllAccountSnapshots() };
  }

  /** Retrieves provider snapshots only; account probes are available separately. */
  public getAllSnapshots(): Record<string, HealthSnapshot> {
    return Object.fromEntries(this.cache);
  }

  /**
   * Checks if a snapshot is still fresh based on the TTL.
   */
  public isFresh(provider: string, customTtlMs?: number): boolean {
    const snap = this.getSnapshot(provider);
    if (!snap) return false;
    
    const ttl = customTtlMs ?? this.defaultTtlMs;
    const ageMs = Date.now() - snap.lastCheckMs;
    return ageMs < ttl;
  }

  /**
   * Gets the consecutive failures for a provider to inform circuit breakers.
   */
  public getFailures(provider: string): number {
    return this.getSnapshot(provider)?.consecutiveFailures || 0;
  }

  /**
   * #2710: stamps a sweep completion (scheduled or manual). A manual sweep
   * refreshes this clock, buying exactly one staleness window of silence —
   * the watchdog alarm re-arms unless completions recur (anti-false-clear).
   */
  public markSweepCompleted(atMs: number = Date.now()) {
    this.lastCompletedSweepMs = atMs;
    this.sweepCompletions += 1;
  }

  public getLastCompletedSweepMs(): number | null {
    return this.lastCompletedSweepMs;
  }

  public getSweepCompletions(): number {
    return this.sweepCompletions;
  }

  /**
   * Fully clears the cache.
   */
  public clear() {
    this.cache.clear();
    this.accountCache.clear();
  }
}

// Global cache instance
export const globalHealthCache = new HealthCache();
