/** #1435: always-on Tower coordinator, not a GitHub Actions timer.
 * GitHub markers/events are the durable lease clock; no local JSON/DB SSOT.
 * Existing signed webhook bus and tool writes wake the SAME Python engine.
 * Docker already ships sidecars/ and Python; no gh binary/dependencies needed.
 */
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { getGitHubAppInstallationToken } from "../adapters/github/app_token.js";
import { globalEventGateway } from "../events/gateway.js";
import type { NormalizedEvent } from "../events/normalizer.js";

const execute = promisify(execFile);
export const LIFECYCLE_REPOS = ["Supremeai-bd/supremeai", "Supremeai-bd/supremeai-public", "Supremeai-bd/supremeai-blood"];
export const LIFECYCLE_INTERVAL_MS = 60_000;

export function lifecycleEvent(event: NormalizedEvent): boolean {
  if (event.source !== "github" || !LIFECYCLE_REPOS.includes(event.payload?.repository?.full_name)) return false;
  if (!["issues", "issue_comment", "pull_request"].includes(event.type)) return false;
  if (event.type === "issue_comment") {
    if (event.payload?.issue?.pull_request) return false;
    const body = String(event.payload?.comment?.body ?? "");
    if (body.includes("<!-- cross-repo-local -->") || body.includes("<!-- cross-repo-comment:src=")) return false;
  }
  if (event.type === "issues" && ["labeled", "unlabeled"].includes(event.payload?.action)) {
    return ["status:claimed", "status:unclaimed", "status:in-progress", "has-pr", "no-pr"].includes(event.payload?.label?.name);
  }
  return true;
}

export function createLifecycleCoordinator(run: () => Promise<void>, log: (message: string) => void = console.error) {
  let inFlight: Promise<void> | null = null;
  let pending = false;
  const status = { running: false, completedAt: null as string | null, failedAt: null as string | null };
  return {
    status,
    wake(): Promise<void> {
      if (inFlight) { pending = true; return inFlight; }
      status.running = true;
      inFlight = (async () => {
        do {
          pending = false;
          try {
            await run();
            status.completedAt = new Date().toISOString();
          } catch {
            status.failedAt = new Date().toISOString();
            log("[IssueLifecycle] reconciliation failed; no unknown claim/PR evidence is treated as empty. Retry on next wake/tick.");
          }
        } while (pending);
      })().finally(() => { inFlight = null; status.running = false; });
      return inFlight;
    },
  };
}

export async function runIssueLifecycle(): Promise<void> {
  const token = await getGitHubAppInstallationToken() || process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
  if (!token) throw new Error("lifecycle GitHub token unavailable");
  const worker = fileURLToPath(new URL("../../sidecars/issue_lifecycle.py", import.meta.url));
  // Credentials travel only in the child's environment, never argv, JSON files or logs.
  await execute("python3", [worker, "--apply"], {
    env: { PATH: process.env.PATH, GH_TOKEN: token, PYTHONDONTWRITEBYTECODE: "1" },
    timeout: 55_000, maxBuffer: 1024 * 1024,
  });
}

let coordinator: ReturnType<typeof createLifecycleCoordinator> | null = null;
let timer: ReturnType<typeof setInterval> | null = null;

/** Called after successful claim/release/create writes; never starts a daemon in unit imports. */
export function wakeIssueLifecycle(): void {
  if (coordinator) void coordinator.wake();
}

/** Boot recovery catches overdue leases even when webhooks were missed while Tower was down. */
export function startIssueLifecycleWatchdog(): void {
  if (coordinator) return;
  const enabled = process.env.ISSUE_LIFECYCLE_ENABLED ?? (process.env.NODE_ENV === "production" ? "true" : "false");
  if (enabled !== "true") return;
  coordinator = createLifecycleCoordinator(runIssueLifecycle);
  globalEventGateway.subscribe((event) => { if (lifecycleEvent(event)) wakeIssueLifecycle(); });
  timer = setInterval(wakeIssueLifecycle, LIFECYCLE_INTERVAL_MS);
  timer.unref();
  wakeIssueLifecycle();
  console.error("[IssueLifecycle] armed: boot recovery, signed webhook/tool wakes, 60s expiry checks; no Actions cron.");
}
