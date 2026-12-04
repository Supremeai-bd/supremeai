/** Stale-hold release on the always-on Tower (owner 2026-12-04), not a 6-hourly Actions cron.
 *
 * `hold:needs-fix` blocks the landing pipeline. A hold is bound to the revision the reviewer
 * inspected; sidecars/release_stale_holds.py releases it only when that revision is no longer
 * the head AND every check on the new head is green (fail-closed on every unknown).
 *
 * Wakes: PR / review / CI-completion webhooks on the signed event bus, plus a periodic tick
 * as the safety net for missed deliveries. The nightly ops-maintenance `stale-mutex` arm runs
 * the same sidecar once while the Tower is down. Serialization and outage recovery reuse the
 * issue-lifecycle coordinator.
 */
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { getGitHubAppInstallationToken } from "../adapters/github/app_token.js";
import { globalEventGateway } from "../events/gateway.js";
import type { NormalizedEvent } from "../events/normalizer.js";
import { createLifecycleCoordinator } from "./issue_lifecycle.js";

const execute = promisify(execFile);
export const STALE_HOLD_REPO = "Supremeai-bd/supremeai";
export const HOLD_LABEL = "hold:needs-fix";
/** One cheap list call when nothing is held; webhooks give the low-latency path. */
export const STALE_HOLD_INTERVAL_MS = 15 * 60_000;

/** Events that can change a hold's verdict: the hold itself, a new head, or checks finishing. */
export function staleHoldEvent(event: NormalizedEvent): boolean {
  if (event.source !== "github" || event.payload?.repository?.full_name !== STALE_HOLD_REPO) return false;
  const action = event.payload?.action;
  switch (event.type) {
    case "pull_request":
      if (action === "labeled") return event.payload?.label?.name === HOLD_LABEL;
      return action === "synchronize" || action === "reopened";
    case "pull_request_review":
      return action === "submitted";
    case "check_suite":
    case "workflow_run":
      return action === "completed";
    default:
      return false;
  }
}

export async function runStaleHoldRelease(): Promise<void> {
  const token = await getGitHubAppInstallationToken() || process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
  if (!token) throw new Error("stale-hold GitHub token unavailable");
  const worker = fileURLToPath(new URL("../../sidecars/release_stale_holds.py", import.meta.url));
  // Credentials travel only in the child's environment, never argv, files or logs.
  await execute("python3", [worker, "--repo", STALE_HOLD_REPO], {
    env: { PATH: process.env.PATH, GH_TOKEN: token, PYTHONDONTWRITEBYTECODE: "1" },
    timeout: 120_000, maxBuffer: 1024 * 1024,
  });
}

let coordinator: ReturnType<typeof createLifecycleCoordinator> | null = null;
let timer: ReturnType<typeof setInterval> | null = null;

export function wakeStaleHoldRelease(): void {
  if (coordinator) void coordinator.wake();
}

export function startStaleHoldWatchdog(): void {
  if (coordinator) return;
  const enabled = process.env.STALE_HOLD_RELEASE_ENABLED ?? (process.env.NODE_ENV === "production" ? "true" : "false");
  if (enabled !== "true") return;
  coordinator = createLifecycleCoordinator(runStaleHoldRelease, () =>
    console.error("[StaleHold] sweep failed; every hold stays in place. Retry on next wake/tick."));
  globalEventGateway.subscribe((event) => { if (staleHoldEvent(event)) wakeStaleHoldRelease(); });
  timer = setInterval(wakeStaleHoldRelease, STALE_HOLD_INTERVAL_MS);
  timer.unref();
  wakeStaleHoldRelease();
  console.error("[StaleHold] armed: boot sweep, PR/review/CI webhook wakes, 15-min safety tick; no Actions cron.");
}
