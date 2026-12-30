import { globalAuditLogger, type AuditLogEntry } from "../audit/audit.js";
import { env } from "../lib/env.js";

/**
 * Error-budget autonomy (plan P2-10, ২০২৬-১২-৩০) — per-action ব্যর্থতার হার।
 *
 * বাংলা: কোনো executor-action (provider.action) সাম্প্রতিক window-এ repeatedly
 * fail করলে তার R0/R1 auto-allow স্বয়ংক্রিয়ভাবে REQUIRE_APPROVAL-এ নামে —
 * flaky action নিজে থেকে human gate-এ ফেরে, সাফল্য জমলে (window ঘুরে) নিজে
 * থেকে autonomy ফিরে পায়। admin off-switch: ERROR_BUDGET_AUTONOMY_ENABLED=0।
 *
 * সৎ পরিধি: audit entries শুধু executor-মাধ্যমিক action-এরই
 * (globalAuditLogger) লেখা হয় — তাই এই budget সেই পৃষ্ঠেই প্রযোজ্য;
 * direct tool-গুলোর নিজস্ব internal gate (push_file governance ইত্যাদি) অপরিবর্তিত।
 * DB-audit unavailable হলে budget শুধু process-memory window দেখে (fail-open-to-static:
 * budget breach প্রমাণিত না হলে ALLOW-ই থাকে, infra-ত্রুটিতে legitimate কাজ আটকায় না)।
 */

export interface ErrorBudgetConfig {
  minSamples: number;
  minFailures: number;
  maxFailureRate: number;
  window: number;
}

export function errorBudgetConfig(): ErrorBudgetConfig {
  return {
    minSamples: env.runtime.errorBudgetMinSamples,
    minFailures: env.runtime.errorBudgetMinFailures,
    maxFailureRate: env.runtime.errorBudgetMaxFailureRate,
    window: env.runtime.errorBudgetWindow,
  };
}

export interface ErrorBudgetStatus {
  samples: number;
  failures: number;
  failureRate: number;
  breached: boolean;
}

/** Pure computation over audit entries (testable without the global logger). */
export function computeErrorBudget(
  entries: readonly AuditLogEntry[],
  provider: string,
  action: string,
  cfg: ErrorBudgetConfig = errorBudgetConfig(),
): ErrorBudgetStatus {
  const relevant = entries
    .filter((e) => e.provider === provider && e.action === action)
    .slice(-cfg.window);
  const samples = relevant.length;
  const failures = relevant.filter((e) => e.status === "FAILURE").length;
  const failureRate = samples === 0 ? 0 : failures / samples;
  const breached =
    samples >= cfg.minSamples &&
    failures >= cfg.minFailures &&
    failureRate > cfg.maxFailureRate;
  return { samples, failures, failureRate, breached };
}

/** Live status from the process audit log (bounded read). */
export function errorBudgetStatus(provider: string, action: string): ErrorBudgetStatus {
  return computeErrorBudget(globalAuditLogger.getLogs(1_000), provider, action);
}

/**
 * PolicyEngine-এর জন্য: budget breach হলে কারণ-সহ denial string (REQUIRE_APPROVAL-এ
 * উন্নীত করতে), অন্যথায় null। Disabled হলে সবসময় null (admin off-switch)।
 */
export function errorBudgetDenial(provider: string, action: string): string | null {
  if (!env.runtime.errorBudgetEnabled) return null;
  const status = errorBudgetStatus(provider, action);
  if (!status.breached) return null;
  return (
    `Error budget breached for ${provider}.${action}: ${status.failures}/${status.samples} recent executions failed ` +
    `(rate ${status.failureRate.toFixed(2)}). Auto-allow is suspended until successes restore the budget; ` +
    `admin can disable via ERROR_BUDGET_AUTONOMY_ENABLED=0.`
  );
}
