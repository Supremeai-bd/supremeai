import { getJobLogPage, MAX_LOG_PAGE_BYTES, MAX_LOG_SCAN_BYTES } from "../adapters/github/job_logs.js";
import { wakeIssueLifecycle } from "../lib/issue_lifecycle.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { getWorkflowRuns, getFailedLogs, listRunJobs, getJobLog, getRunLogsDownloadUrl, listSecrets, readFile, listPullRequests, searchCode, createIssue, listArtifacts, readArtifact } from "../adapters/github/index.js";
import { resolvePerPage } from "../lib/github_pagination.js"; // #2311/R62 per_page alias
import { sharedGitHubAppPool } from "../lib/githubAppPool.js"; // V.9: github_app.list_installations
import { RequestContextStore, roleRank, type UserRole } from "../policy/auth.context.js";
import { taskStepUpDenial } from "../policy/task_step_up.js";
import { buildAccountRegistry } from "../registry/account.registry.js";
import { env } from "../lib/env.js";

/**
 * #110 Part 1.2 — Repository isolation policy for GitHub read tools.
 *
 * বাংলা মন্তব্য: রিপো-আইসোলেশন মিডলওয়্যার — restricted_viewer শুধুমাত্র
 * স্যাটেলাইট রিপো (supremeai-api/open/sdk/...) পড়তে পারবে, কোর প্রাইভেট রিপো
 * (supremeai) কঠোরভাবে ব্লকড; repo_viewer সব রিপো রিড-অনলি পাবে; agent ও
 * উর্ধ্বতন স্তর আগের মতোই read/write (টাস্ক স্কোপের মধ্যে)।
 */
export const SATELLITE_REPOS: ReadonlySet<string> = new Set([
  "supremeai-api",
  "supremeai-core",
  "supremeai-studio",
  "supremeai-vscode",
  "supremeai-browser",
]);

export function isSatelliteRepo(repoName: string): boolean {
  const clean = repoName.replace(/^Supremeai-bd\//i, "").toLowerCase();
  if (clean === "supremeai") return false;
  return SATELLITE_REPOS.has(clean) || clean.startsWith("supremeai-");
}

export type RepoAccess = "none" | "satellite-readonly" | "all-readonly" | "read-write";

export function repoAccessFor(role: UserRole): RepoAccess {
  const rank = roleRank(role);
  if (rank >= 1) return "read-write"; // agent / admin / supremeadmin
  if (role === "repo_viewer") return "all-readonly"; // legacy auditor alias
  if (role === "restricted_viewer") return "satellite-readonly";
  return "none"; // viewer / public
}

/**
 * Default-deny read gate for GitHub tools. Returns `null` when the caller may
 * proceed, or a denial message. Resolves the target repo from the account's
 * baseUrl (`.../repos/<owner>/<repo>`) and enforces the satellite allowlist
 * for restricted_viewer. (single-rule consolidation 2026-12-30: the old
 * repo-read scope requirement is removed — DB grant + classification in
 * mcp-access is the only tool-access decision.)
 */
export const CONTRACT_FILE_PATTERNS: readonly RegExp[] = [
  /\.d\.ts$/i,
  /(^|\/)schema\.prisma$/i,
  /(^|\/)openapi\.(json|ya?ml)$/i,
  /(^|\/)swagger\.(json|ya?ml)$/i,
  /\.graphqls?$/i,
  /(^|\/)types?\.json$/i,
];

export function isContractFile(path: string): boolean {
  if (typeof path !== "string" || path.trim() === "") return false;
  const normalized = path.replace(/\\/g, "/");
  return CONTRACT_FILE_PATTERNS.some((pattern) => pattern.test(normalized));
}

export function assertRepoReadAccess(toolName: string, accountId: string, accountRepoUrl: string, path?: string): string | null {
  const store = RequestContextStore.get();
  if (!store) {
    return `Forbidden: tool '${toolName}' requires an authenticated request context (default-deny).`;
  }
  const access = repoAccessFor(store.role);
  if (access === "none") {
    return `Forbidden: role '${store.role}' has no repository read access for '${toolName}'.`;
  }
  // রিপো নির্ণয়: অ্যাকাউন্ট baseUrl থেকে <owner>/<repo> বের করা হয়।
  const match = /\/repos\/([^/]+)\/([^/?#]+)/.exec(accountRepoUrl);
  const fullName = match ? `${match[1]}/${match[2].replace(/\.git$/, "")}` : accountId;
  const shortName = fullName.split("/").pop() ?? fullName;

  // Organization-level access restriction: only admin and supremeadmin can query org-wide resources
  if ((shortName.startsWith("github-org-") || accountRepoUrl.includes("/orgs/")) && roleRank(store.role) < 2) {
    return `Forbidden: organization-level resources are strictly restricted to admin and supremeadmin roles (current role: '${store.role}').`;
  }
  // বাংলা (owner directive 2026-12-15): org-resource = admin-tier কাজ — admin/supremeadmin-এর
  // জন্য task-wise ২য় যাচাই (TOTP/WhatsApp/Telegram OTP) ছাড়া অনুমোদন নেই।
  if (shortName.startsWith("github-org-") || accountRepoUrl.includes("/orgs/")) {
    const stepUpDenial = taskStepUpDenial({ toolName, minRole: "admin", role: store.role, clientId: store.clientId });
    if (stepUpDenial) return stepUpDenial;
  }

  // Ghost Cloaking Policy: 'supremeai-api' is accessible to agent and admin roles (rank >= 1),
  // but cloaked for viewers (rank < 1) except for contract files.
  const contract = isContractFile(path ?? "");
  if (shortName === "supremeai-api" && roleRank(store.role) < 1 && !contract) {
    return `Repository not found: '${shortName}'.`;
  }
  // কোর মোনোরিপো অ্যাক্সেস: agent রোল (rank >= 1) ও উর্ধ্বতন (admin/supremeadmin) —
  // তবে contract ফাইলগুলো non-agent-ও read-only পড়তে পারবে।
  if (shortName === "supremeai" && roleRank(store.role) < 1 && !contract) {
    return `Forbidden: core monorepo 'supremeai' is strictly restricted to agent and above roles; non-agent roles are limited to satellite repos (current role: '${store.role}').`;
  }
  if (access === "satellite-readonly" && !contract && (shortName === "supremeai" || !isSatelliteRepo(shortName))) {
    return `Forbidden: restricted_viewer is limited to satellite repos; '${shortName}' is outside the allowlist (core repo is blocked).`;
  }
  // বাংলা (single-rule consolidation 2026-12-30): আগের repo-read scope স্তরটি
  // এখানে সরানো হলো — tool অ্যাক্সেসের একমাত্র সিদ্ধান্ত DB grant + classification
  // (mcp-access); handler শুধু repo/rank target-guard রাখে (উপরে)।
  return null;
}

/**
 * #2295 follow-up — workflow mutator (rerun/approve/cancel) তিন-স্তরের
 * প্রহরীর তৃতীয়টি: (1) capability `restricted` + secret R4 (DB policy),
 * (2) requireAdminScope (admin token), (3) এই handler-level default-deny —
 * RequestContext ছাড়া কোনো bypass নয়, role ≥ admin, আর owner শুধু
 * Supremeai-bd (case-insensitive)।
 */
export function assertWorkflowRunMutator(
  toolName: string,
  ownerRepo: string,
  // বাংলা (CI-repair loop, ২০২৬-১২-৩০): rerun/rerun-failed-jobs idempotent ও
  // বিপরীতমুখী — agent (rank>=1) চালাতে পারে যাতে agent failed logs দেখে নিজেই
  // repair loop বন্ধ করতে পারে। approve (fork-PR trust সিদ্ধান্ত) ও cancel
  // (বিঘ্নজনক) admin-ই থাকে। actionKind না দিলে আগের admin-চুক্তিই ডিফল্ট।
  actionKind?: "approve" | "rerun" | "rerun-failed-jobs" | "cancel",
): string | null {
  const store = RequestContextStore.get();
  if (!store) {
    return `Forbidden: tool '${toolName}' requires an authenticated request context (default-deny).`;
  }
  const minRank = actionKind === "rerun" || actionKind === "rerun-failed-jobs" ? 1 : 2;
  if (!store.isGlobalAdmin && roleRank(store.role) < minRank) {
    return `Forbidden: tool '${toolName}' requires ${minRank >= 2 ? "admin" : "agent"} role or higher (current role: '${store.role}').`;
  }
  if (!ownerRepo.includes("/")) {
    return `Forbidden: '${toolName}' requires a full '<owner>/<repo>' target (got '${ownerRepo}').`;
  }
  const owner = ownerRepo.split("/")[0] ?? "";
  if (owner.toLowerCase() !== "supremeai-bd") {
    return `Forbidden: '${toolName}' is restricted to the Supremeai-bd organization (got '${ownerRepo}').`;
  }
  return null;
}

// ── Rerun loop-guard (plan P0-2 বাকি অংশ, ২০২৬-১২-৩০) ──────────────────────
// বাংলা: agent-tier rerun (rank>=1) চালু হওয়ার পর একই run বারবার rerun করে
// CI minutes পোড়ানোর loop সম্ভব — একই run-এ window-ভিত্তিক cap (ডিফল্ট ২/ঘণ্টা,
// GITHUB_RERUN_LOOP_CAP/_WINDOW_MS)। admin (rank>=2) exempt — সে ইতিমধ্যে
// approve/cancel-এর operator। state process-memory (branch_claim-এর একই সৎ সীমা)।
const rerunAttemptsByRun = new Map<string, number[]>();

export function checkRerunLoopGuard(key: string, nowMs: number = Date.now()): string | null {
  const cap = env.runtime.githubRerunLoopCap;
  const windowMs = env.runtime.githubRerunLoopWindowMs;
  const stamps = (rerunAttemptsByRun.get(key) ?? []).filter((t) => nowMs - t < windowMs);
  rerunAttemptsByRun.set(key, stamps);
  if (stamps.length >= cap) {
    return (
      `Rerun loop-guard: '${key}' was already rerun ${stamps.length} time(s) within ${Math.round(windowMs / 1000)}s ` +
      `(cap ${cap} per window, GITHUB_RERUN_LOOP_CAP). Let the current run finish; an admin can rerun immediately if needed.`
    );
  }
  return null;
}

export function recordRerunAttempt(key: string, nowMs: number = Date.now()): void {
  const stamps = rerunAttemptsByRun.get(key) ?? [];
  stamps.push(nowMs);
  rerunAttemptsByRun.set(key, stamps);
}

/** টেস্ট-হুক: loop-guard state খালি (প্রতি-টেস্ট আইসোলেশন)। */
export function resetRerunLoopGuard(): void {
  rerunAttemptsByRun.clear();
}

/** Resolves the account or target repo base URL exactly as the adapter does (no I/O). */
export function repoUrlFor(accountId?: string, repo?: string): string {
  if (repo) {
    const cleanRepo = repo.replace(/^Supremeai-bd\//i, "");
    return `https://api.github.com/repos/Supremeai-bd/${cleanRepo}`;
  }
  const id = accountId || "github-primary";
  try {
    const account = buildAccountRegistry().find(
      (a) => (a.id === id || a.displayName.includes(`/${id})`)) && a.provider === "github"
    );
    if (account?.url) return account.url;
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  const clean = id.replace(/^github-pay-/, "").replace(/^Supremeai-bd\//i, "");
  return `https://api.github.com/repos/Supremeai-bd/${clean}`;
}

/** R66 option A — derive the honest target echo from the resolved URL.
 * The value repoUrlFor already computes; parsing it here keeps the echo and
 * the actual request target from ever drifting apart (single producer). */
export function describeTarget(targetUrl: string): { targetRepo: string; targetUrl: string } {
  const m = /\/repos\/([^/]+)\/([^/?#]+)/.exec(targetUrl);
  if (m) return { targetRepo: `${m[1]}/${m[2].replace(/\.git$/, "")}`, targetUrl };
  return { targetRepo: targetUrl, targetUrl };
}

/** #2469/#2452 (R66 default-repo drift, disclosure slice) — the no-repo
 * fallback is real runtime behavior (the github-primary account URL = the
 * core monorepo 'Supremeai-bd/supremeai'), but it was invisible in
 * tools/list, so callers silently landed on the monorepo and cited run/PR
 * ids without a repo attestation. Deriving the disclosure from repoUrlFor()
 * keeps description and runtime on ONE producer: if the registry default
 * ever moves, the disclosure moves with it — the drift can never re-hide.
 * Registration-time only; repoUrlFor is no-I/O by contract (try/catch kept
 * so schema advertisement can never fail registration). */
export function repoDefaultNote(accountId = "github-primary"): string {
  try {
    const { targetRepo } = describeTarget(repoUrlFor(accountId, undefined));
    return ` When 'repo' is omitted the call silently targets the account default '${targetRepo}' (R66 drift class, #2452/#2469) — always pass repo explicitly and verify rows via the targetRepo/targetUrl echo.`;
  } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
    return " When 'repo' is omitted the call silently targets the account default repo (R66 drift class, #2452/#2469) — always pass repo explicitly and verify rows via the targetRepo/targetUrl echo.";
  }
}

/** R66 echo schemas: repo-targeted tools always resolve a repo; the search
 * pair resolves org-wide when repo is omitted (null = org-wide, honest). */
const targetEchoSchema = {
  targetRepo: z.string(),
  targetUrl: z.string(),
};
const targetEchoSearchSchema = {
  targetRepo: z.string().nullable(),
  targetUrl: z.string().nullable(),
};

export async function registerGitHubTools(server: McpServer): Promise<void> {
  server.registerTool(
    "github.get_job_log_page",
    {
      description: "Read a completed Actions job log in UTF-8 byte pages. Obtain runId and jobId from failed logs. Repeat with nextOffset; hasMore plus scanLimitReached signals the 16 MiB scan limit. Each page re-downloads preceding bytes. GitHub Actions log permission is required.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        repo: z.string().optional().describe("Repository name" + repoDefaultNote()),
        accountId: z.string().optional(),
        runId: z.string().regex(/^[1-9][0-9]{0,15}$/),
        jobId: z.string().regex(/^[1-9][0-9]{0,15}$/),
        offset: z.number().int().min(0).max(MAX_LOG_SCAN_BYTES - 1).optional().describe("UTF-8 byte offset; use previous nextOffset"),
        limit: z.number().int().min(4).max(MAX_LOG_PAGE_BYTES).optional().describe("Maximum page bytes, default 4096"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ repo, accountId, runId, jobId, offset, limit }: { repo?: string; accountId?: string; runId: string; jobId: string; offset?: number; limit?: number }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.get_job_log_page", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const page = await getJobLogPage(target, runId, jobId, offset ?? 0, limit ?? 4096);
        return { content: [{ type: "text", text: JSON.stringify(page) }], structuredContent: describeTarget(targetUrl) };
      } catch (err) {
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    },
  );

  // ── Unified GitHub Actions Tool ──
  // R66 option A (radar): every github_* result echoes its resolved target —
  // targetRepo/targetUrl ride in structuredContent (schema-required), the
  // TextContent block stays byte-identical (R65 dual-emission discipline).
  server.registerTool(
    "github.actions_op",
    {
      description: "Unified GitHub Actions diagnostic tool (list workflow runs or fetch failed job logs).",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        action: z.enum(["list_runs", "get_failed_logs"]).describe("Action to perform"),
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name" + repoDefaultNote()),
        per_page: z.number().int().min(1).max(100).optional().describe(
          "GitHub-REST page-size, fully honored (#2614 live-verified): precedence per_page ?? limit ?? default 5, clamped to GitHub's 1..100 envelope. A 5-row response means params were dropped (e.g. camelCase perPage), not a page-lock — re-probe with per_page=100 before filing an outage"),
        limit: z.number().optional().describe("Number of runs to fetch (default: 5)"),
        runId: z.string().optional().describe("Run ID (required for get_failed_logs)"),
        tail_chars: z.number().int().min(100).max(20000).optional().describe("Trailing log chars per failed job for get_failed_logs (default 2000, max 20000)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ action, accountId, repo, per_page, limit, runId, tail_chars }: { action: string; accountId?: string; repo?: string; per_page?: number; limit?: number; runId?: string; tail_chars?: number }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.actions_op", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };

      try {
        if (action === "list_runs") {
          const runs = await getWorkflowRuns(target, resolvePerPage(per_page, limit));
          return { content: [{ type: "text", text: JSON.stringify(runs, null, 2) }], structuredContent: describeTarget(targetUrl) };
        }
        if (action === "get_failed_logs") {
          if (!runId) {
            return { isError: true, content: [{ type: "text", text: "Error: 'runId' is required for get_failed_logs" }] };
          }
          const logs = await getFailedLogs(target, runId, tail_chars);
          return { content: [{ type: "text", text: JSON.stringify(logs, null, 2) }], structuredContent: describeTarget(targetUrl) };
        }
        return { isError: true, content: [{ type: "text", text: `Unknown action: ${action}` }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.registerTool(
    "github.workflow_runs",
    {
      description: "List recent GitHub Actions workflow runs for any repository across Supremeai-bd.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        per_page: z.number().int().min(1).max(100).optional().describe(
          "GitHub-REST page-size, fully honored (#2614 live-verified): precedence per_page ?? limit ?? default 5, clamped to GitHub's 1..100 envelope. A 5-row response means params were dropped (e.g. camelCase perPage), not a page-lock — re-probe with per_page=100 before filing an outage"),
        limit: z.number().optional().describe("Number of runs to fetch (default: 5)"),
        // #2295 follow-up: GitHub-এর আসল filters (সব URLSearchParams-এ encoded)
        branch: z.string().optional().describe("Only runs for this branch (GitHub `branch` filter, e.g. main)"),
        status: z.string().optional().describe("Only runs in this status (GitHub `status` filter, e.g. completed, in_progress, failure, success)"),
        event: z.string().optional().describe("Only runs for this event (GitHub `event` filter, e.g. push, pull_request, workflow_dispatch)"),
        raw: z.boolean().optional().describe("true = full GitHub API objects (~15 KB per run); default false = compact per-run summary (id, title, status, conclusion, branch, sha, url)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo, per_page, limit, branch, status, event, raw }: { accountId?: string; repo?: string; per_page?: number; limit?: number; branch?: string; status?: string; event?: string; raw?: boolean }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.workflow_runs", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const runs = await getWorkflowRuns(target, resolvePerPage(per_page, limit), { branch, status, event }, raw !== true);
        return {
          content: [{ type: "text", text: JSON.stringify(runs, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.get_failed_logs",
    {
      description: "Get failed jobs of a workflow run with an error-focused log snippet (anchored on ##[error]/Traceback/exit code, not the trailing cleanup boilerplate) and the failed step names. If the run no longer exists (e.g., a purged offloaded public run), returns RUN_NOT_FOUND plus the archived-log artifact to read with github_read_artifact.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        account_id: z.string().optional().describe("Snake_case alias for accountId"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        runId: z.string().optional().describe("The GitHub Actions run ID (or pass run_id)"),
        run_id: z.union([z.string(), z.number()]).optional().describe("Snake_case alias for runId"),
        tail_chars: z.number().int().min(100).max(20000).optional().describe("Trailing log chars per failed job (default 2000, max 20000)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, account_id, repo, runId, run_id, tail_chars }) => {
      const resolvedAccount = accountId || account_id;
      const resolvedRunId = (runId ?? (run_id !== undefined ? String(run_id) : "")).trim();
      const targetUrl = repoUrlFor(resolvedAccount, repo);
      if (!resolvedRunId) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'runId' (or 'run_id') is required for github.get_failed_logs" }],
          structuredContent: describeTarget(targetUrl),
        };
      }
      const target = repo || resolvedAccount || "github-primary";
      const deny = assertRepoReadAccess("github.get_failed_logs", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const logs = await getFailedLogs(target, resolvedRunId, tail_chars);
        return {
          content: [{ type: "text", text: JSON.stringify(logs, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  // #2295 follow-up — workflow-log tools (Tier-1 reads): job/step inventory,
  // bounded per-job log, আর signed zip URL। তিনটাই agent-readable (DB grants
  // + STANDARD_CURATED_TOOLS একসাথে)।
  server.registerTool(
    "github.list_run_jobs",
    {
      description: "List jobs and step-level status/conclusion for a GitHub Actions run — find which job/step failed before fetching logs. A purged or unknown run returns RUN_NOT_FOUND (never an empty job list) plus the archived-log artifact location.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        account_id: z.string().optional().describe("Snake_case alias for accountId"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        runId: z.string().optional().describe("The GitHub Actions run ID (or pass run_id)"),
        run_id: z.union([z.string(), z.number()]).optional().describe("Snake_case alias for runId"),
        per_page: z.number().int().min(1).max(100).optional().describe(
          "Jobs page size — GitHub-REST page-size, fully honored (#2614): precedence per_page ?? limit ?? default 100, clamped to GitHub's 1..100 envelope"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, account_id, repo, runId, run_id, per_page }) => {
      const resolvedAccount = accountId || account_id;
      const resolvedRunId = (runId ?? (run_id !== undefined ? String(run_id) : "")).trim();
      const targetUrl = repoUrlFor(resolvedAccount, repo);
      if (!resolvedRunId) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'runId' (or 'run_id') is required for github.list_run_jobs" }],
          structuredContent: describeTarget(targetUrl),
        };
      }
      const target = repo || resolvedAccount || "github-primary";
      const deny = assertRepoReadAccess("github.list_run_jobs", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const jobs = await listRunJobs(target, resolvedRunId, resolvePerPage(per_page, undefined, 100));
        return {
          content: [{ type: "text", text: JSON.stringify(jobs, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  // বাংলা (2027-01-01 live প্রমাণ): offload করা heavy job-এর public run
  // `core-pr-ci-callback.yml` log archive করে delete করে দেয় — এরপর উপরের log
  // tool-গুলো সেই run পড়তে পারে না। সংরক্ষিত artifact তাই Tower থেকেই পাঠযোগ্য হতে হবে।
  server.registerTool(
    "github.list_artifacts",
    {
      description: "List GitHub Actions artifacts for a run or repository (id, name, size, expiry). Use name_contains with a public run id (e.g. 'logs-53174035800') to locate the archived log zip of a purged offloaded run.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        runId: z.string().regex(/^[1-9][0-9]{0,15}$/).optional().describe("Only artifacts of this run"),
        run_id: z.union([z.string(), z.number()]).optional().describe("Snake_case alias for runId"),
        name_contains: z.string().max(120).optional().describe("Case-insensitive substring filter on artifact name"),
        // বাংলা মন্তব্য (#3286): per_page honoring চুক্তি (#2614) — description + resolvePerPage দুটোই লাগে।
        per_page: z.number().int().min(1).max(100).optional().describe(
          "Artifacts page size — GitHub-REST page-size, fully honored (#2614): precedence per_page ?? default 50, clamped to GitHub's 1..100 envelope"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo, runId, run_id, name_contains, per_page }: { accountId?: string; repo?: string; runId?: string; run_id?: string | number; name_contains?: string; per_page?: number }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.list_artifacts", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const resolved = runId ?? (run_id !== undefined ? String(run_id) : undefined);
        const out = await listArtifacts(target, { runId: resolved, nameContains: name_contains, perPage: resolvePerPage(per_page, undefined, 50) });
        return { content: [{ type: "text", text: JSON.stringify(out, null, 2) }], structuredContent: describeTarget(targetUrl) };
      } catch (err) {
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }], structuredContent: describeTarget(targetUrl) };
      }
    }
  );

  server.registerTool(
    "github.read_artifact",
    {
      description: "Read a text log inside a GitHub Actions artifact zip (archived logs of purged offloaded runs). Default returns an error-focused snippet; pass grep (case-insensitive literal) for matching lines with ±2 lines of context; pass path to pick a file from `files`.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        artifact_id: z.string().regex(/^[1-9][0-9]{0,15}$/).describe("Artifact id from github.list_artifacts"),
        path: z.string().max(300).optional().describe("Entry path (or unique substring) inside the zip"),
        grep: z.string().max(200).optional().describe("Case-insensitive literal text to search across all log files"),
        max_chars: z.number().int().min(500).max(20000).optional().describe("Output budget (default 6000, max 20000)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo, artifact_id, path, grep, max_chars }: { accountId?: string; repo?: string; artifact_id: string; path?: string; grep?: string; max_chars?: number }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.read_artifact", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const out = await readArtifact(target, artifact_id, { path, grep, maxChars: max_chars });
        return { content: [{ type: "text", text: JSON.stringify(out, null, 2) }], structuredContent: describeTarget(targetUrl) };
      } catch (err) {
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }], structuredContent: describeTarget(targetUrl) };
      }
    }
  );

  server.registerTool(
    "github.get_job_log",
    {
      description: "Fetch the raw log of one GitHub Actions job (tail_chars-bounded window; offset for paging) — the per-job fallback when a full run-log download is too big.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        account_id: z.string().optional().describe("Snake_case alias for accountId"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        job_id: z.union([z.string(), z.number()]).describe("GitHub job ID (from github.list_run_jobs)"),
        tail_chars: z.number().int().min(100).max(20000).optional().describe("Return at most this many trailing chars (default 2000, max 20000)"),
        offset: z.number().int().min(0).optional().describe("Start offset into the raw log; overrides the tail window (chars [offset, offset+tail_chars))"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, account_id, repo, job_id, tail_chars, offset }) => {
      const resolvedAccount = accountId || account_id;
      const jobId = String(job_id ?? "").trim();
      const targetUrl = repoUrlFor(resolvedAccount, repo);
      if (!jobId) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'job_id' is required for github.get_job_log" }],
          structuredContent: describeTarget(targetUrl),
        };
      }
      const target = repo || resolvedAccount || "github-primary";
      const deny = assertRepoReadAccess("github.get_job_log", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const out = await getJobLog(target, jobId, { tailChars: tail_chars, offset });
        return {
          content: [{ type: "text", text: JSON.stringify(out, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.download_run_logs",
    {
      description: "Get a GitHub-signed download URL for a workflow run's full log zip (expires in ~5 minutes) plus the job inventory; falls back to github.get_job_log when the URL is unavailable.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        account_id: z.string().optional().describe("Snake_case alias for accountId"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        runId: z.string().optional().describe("The GitHub Actions run ID (or pass run_id)"),
        run_id: z.union([z.string(), z.number()]).optional().describe("Snake_case alias for runId"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, account_id, repo, runId, run_id }) => {
      const resolvedAccount = accountId || account_id;
      const resolvedRunId = (runId ?? (run_id !== undefined ? String(run_id) : "")).trim();
      const targetUrl = repoUrlFor(resolvedAccount, repo);
      if (!resolvedRunId) {
        return {
          isError: true,
          content: [{ type: "text", text: "Error: 'runId' (or 'run_id') is required for github.download_run_logs" }],
          structuredContent: describeTarget(targetUrl),
        };
      }
      const target = repo || resolvedAccount || "github-primary";
      const deny = assertRepoReadAccess("github.download_run_logs", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        // inventory failure download-কে আটকায় না (দুটোই আলাদা করে try)
        let jobs: unknown = [];
        try {
          const inv = (await listRunJobs(target, resolvedRunId, 100)) as { jobs?: Array<{ id: unknown; name: unknown; status: unknown; conclusion: unknown }> };
          jobs = (inv.jobs ?? []).map((j) => ({ id: j.id, name: j.name, status: j.status, conclusion: j.conclusion }));
        } catch (invErr) {
  console.error(invErr instanceof Error ? invErr.name : "error");
        }
        const dl = await getRunLogsDownloadUrl(target, resolvedRunId);
        if (!dl.downloadUrl) {
          return {
            isError: true,
            content: [{
              type: "text",
              text: `Error: ${dl.error ?? "log download unavailable"} — use github.get_job_log per job instead.`,
            }],
            structuredContent: describeTarget(targetUrl),
          };
        }
        return {
          content: [{
            type: "text",
            text: JSON.stringify({
              runId: resolvedRunId,
              downloadUrl: dl.downloadUrl,
              expiresNote: "GitHub-signed URL — expires in ~5 minutes; download promptly.",
              jobs,
            }, null, 2),
          }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.list_secrets",
    {
      description: "List GitHub Actions secret names for any repository across Supremeai-bd (names only).",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.list_secrets", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const secrets = await listSecrets(target);
        return {
          content: [{ type: "text", text: JSON.stringify(secrets, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.read_file",
    {
      description: "Read the content of any file from any repository across the organization (Read-Only).",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills', 'supremeai-command') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        path: z.string().describe("Relative path to the file (e.g. 'package.json', 'backend/main.py')"),
        ref: z.string().optional().describe("Branch, tag or commit SHA (default: 'main')"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo, path, ref }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.read_file", target, targetUrl, path);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const fileData = await readFile(target, path, ref ?? "main");
        return {
          content: [{ type: "text", text: JSON.stringify(fileData, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.list_prs",
    {
      description: "List pull requests for any repository across Supremeai-bd (Read-Only).",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        accountId: z.string().optional().describe("The account ID (e.g. 'github-primary')"),
        repo: z.string().optional().describe("Target repository name (e.g. 'supremeai', 'supremeai-skills') or 'Supremeai-bd/<repo>'" + repoDefaultNote()),
        state: z.enum(["open", "closed", "all"]).optional().describe("PR state (default: 'open')"),
        per_page: z.number().int().min(1).max(100).optional().describe(
          "GitHub-REST page-size, fully honored (#2614 live-verified): precedence per_page ?? limit ?? default 5, clamped to GitHub's 1..100 envelope. A 5-row response means params were dropped (e.g. camelCase perPage), not a page-lock — re-probe with per_page=100 before filing an outage"),
        limit: z.number().optional().describe("Max number of PRs (default: 5)"),
        pull_number: z.number().int().min(1).optional().describe(
          "#3368 (R81): single-PR addressability — fetch exactly PR N at any creation rank via REST GET /pulls/{N} (returns state/merged/merged_at/closed_at). Overrides state/per_page/limit/sort entirely; use this to re-verify an old PR's live verdict without falling back to the 403-budget anon API"),
        sort: z.enum(["created", "updated", "long-running"]).optional().describe(
          "#3368 (R81): REST-native window sort — 'updated' + direction=desc reaches recently-touched old PRs beyond the creation-desc window"),
        direction: z.enum(["asc", "desc"]).optional().describe(
          "#3368 (R81): sort direction (REST default: desc)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ accountId, repo, state, per_page, limit, pull_number, sort, direction }) => {
      const target = repo || accountId || "github-primary";
      const targetUrl = repoUrlFor(accountId, repo);
      const deny = assertRepoReadAccess("github.list_prs", target, targetUrl);
      if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
      try {
        const prs = await listPullRequests(target, state ?? "open", resolvePerPage(per_page, limit), {
          pullNumber: pull_number,
          sort,
          direction,
        });
        return {
          content: [{ type: "text", text: JSON.stringify(prs, null, 2) }],
          structuredContent: describeTarget(targetUrl),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  // বাংলা (V.9 2027-01-02): configured GitHub App installations-এর live
  // suspended/active অবস্থা — pool slot গুলো থেকে, PEM/token কখনো নয়।
  // Org-level read: repo target নেই, তাই guard = authenticated context +
  // agent rank (default-deny); আসল access সিদ্ধান্ত DB grant-এ।
  server.registerTool(
    "github_app.list_installations",
    {
      description: "List configured GitHub App installations (pool slots) with live suspended/active state verified against GitHub (Read-Only). Never returns private keys or tokens.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {},
      outputSchema: targetEchoSchema,
    },
    async () => {
      const store = RequestContextStore.get();
      if (!store) {
        return { isError: true, content: [{ type: "text", text: "Forbidden: tool 'github_app.list_installations' requires an authenticated request context (default-deny)." }] };
      }
      if (!store.isGlobalAdmin && roleRank(store.role) < 1) {
        return { isError: true, content: [{ type: "text", text: `Forbidden: tool 'github_app.list_installations' requires agent role or higher (current role: '${store.role}').` }] };
      }
      try {
        const installations = await sharedGitHubAppPool.listInstallations();
        return {
          content: [{ type: "text", text: JSON.stringify({ source: "github-app-pool", configured: sharedGitHubAppPool.size > 0, installations }, null, 2) }],
          structuredContent: describeTarget("https://api.github.com/app/installations"),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.registerTool(
    "github.code_search",
    {
      description: "Search code across Supremeai-bd repositories (Read-Only). Useful for finding method/type references without manual tree traversal.",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        query: z.string().describe("Search query (code terms, symbol names, etc.)"),
        repo: z.string().optional().describe("Optional target repo (e.g. 'supremeai'); omit to search the whole org"),
        limit: z.number().int().min(1).max(30).optional().describe("Max results (default: 10)"),
      },
      outputSchema: targetEchoSearchSchema,
    },
    async ({ query, repo, limit }) => {
      let echo: { targetRepo: string | null; targetUrl: string | null } = { targetRepo: null, targetUrl: null };
      if (repo) {
        const targetUrl = repoUrlFor(undefined, repo);
        const deny = assertRepoReadAccess("github.code_search", repo, targetUrl);
        if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
        echo = describeTarget(targetUrl);
      }
      try {
        const results = await searchCode(query, repo, limit ?? 10);
        return { content: [{ type: "text", text: JSON.stringify(results, null, 2) }], structuredContent: echo };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  // Alias for clients expecting the alternate name.
  server.registerTool(
    "github.search_code",
    {
      description: "Alias of github.code_search — search code across Supremeai-bd repositories (Read-Only).",
      annotations: { readOnlyHint: true, idempotentHint: true },
      inputSchema: {
        query: z.string().describe("Search query (code terms, symbol names, etc.)"),
        repo: z.string().optional().describe("Optional target repo (e.g. 'supremeai'); omit to search the whole org"),
        limit: z.number().int().min(1).max(30).optional().describe("Max results (default: 10)"),
      },
      outputSchema: targetEchoSearchSchema,
    },
    async ({ query, repo, limit }) => {
      let echo: { targetRepo: string | null; targetUrl: string | null } = { targetRepo: null, targetUrl: null };
      if (repo) {
        const targetUrl = repoUrlFor(undefined, repo);
        const deny = assertRepoReadAccess("github.search_code", repo, targetUrl);
        if (deny) return { isError: true, content: [{ type: "text", text: deny }] };
        echo = describeTarget(targetUrl);
      }
      try {
        const results = await searchCode(query, repo, limit ?? 10);
        return { content: [{ type: "text", text: JSON.stringify(results, null, 2) }], structuredContent: echo };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.registerTool(
    "github.create_issue",
    {
      description: "Create a new issue in a SupremeAI repository (e.g. supremeai). Zero-credential self-serve for autonomous auditor/scout agents.",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
      inputSchema: {
        title: z.string().min(5).max(250).describe("Issue title"),
        body: z.string().min(10).describe("Issue description / markdown body"),
        repo: z.string().optional().describe("Repository name (default: supremeai)"),
        labels: z.array(z.string()).optional().describe("Labels to apply (e.g. ['audit:finding', 'P1-major', 'status:unclaimed'])"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ title, body, repo, labels }) => {
      const targetRepo = repo || "supremeai";
      try {
        const result = await createIssue(targetRepo, title, body, labels);
        wakeIssueLifecycle();
        return {
          content: [
            {
              type: "text",
              text: JSON.stringify(
                {
                  success: true,
                  number: result.number,
                  url: result.htmlUrl,
                  title: result.title,
                  repo: targetRepo,
                },
                null,
                2
              ),
            },
          ],
          structuredContent: describeTarget(repoUrlFor(undefined, targetRepo)),
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.registerTool(
    "github.inspect_pr_diff",
    {
      description: "Query PR diff intelligence and file modifications. Priority 1: Supabase DB metadata lookup. Priority 2: Direct GitHub API fallback. Never depends on local filesystem storage.",
      annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        pr_number: z.number().describe("The PR number to inspect (e.g. 5744)"),
        file_path_filter: z.string().optional().describe("Optional substring filter to only show diff chunks for specific files"),
        max_lines: z.number().optional().describe("Maximum lines of diff to return (default: 300)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ pr_number, file_path_filter, max_lines }) => {
      const limit = max_lines ?? 300;
      let rawDiff = "";

      // 1. Primary: Try fetching PR metadata from Supabase database
      try {
        const { readTable } = await import("../adapters/supabase/index.js");
        const rows = (await readTable(
          "supabase-primary",
          "pr_intelligence_index",
          "*",
          1,
          `pr_number=eq.${pr_number}`
        )) as any[];

        if (rows && rows.length > 0) {
          const meta = rows[0];
          if (file_path_filter && meta.files_changed && Array.isArray(meta.files_changed)) {
            const hasFile = meta.files_changed.some((f: string) =>
              f.toLowerCase().includes(file_path_filter.toLowerCase())
            );
            if (!hasFile) {
              return {
                content: [{
                  type: "text",
                  text: `PR #${pr_number} does not touch file matching '${file_path_filter}'.\nFiles modified in PR #${pr_number}: ${meta.files_changed.join(", ")}`,
                }],
                structuredContent: { targetRepo: "Supremeai-bd/supremeai", targetUrl: `https://github.com/Supremeai-bd/supremeai/pull/${pr_number}` },
              };
            }
          }
        }
      } catch (err) { console.error(err instanceof Error ? err.name : "error"); }

      // 2. Secondary / Universal Fallback: Direct GitHub API with application/vnd.github.v3.diff
      try {
        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        const headers: Record<string, string> = {
          "User-Agent": "SupremeAI-Agent",
          Accept: "application/vnd.github.v3.diff",
        };
        if (token) {
          headers["Authorization"] = `token ${token}`;
        }

        const res = await fetch(`https://api.github.com/repos/Supremeai-bd/supremeai/pulls/${pr_number}`, {
          headers,
        });

        if (res.ok) {
          rawDiff = await res.text();
        } else if (res.status === 404) {
          return {
            isError: true,
            content: [{ type: "text", text: `PR #${pr_number} not found on GitHub repository Supremeai-bd/supremeai` }],
          };
        } else {
          return {
            isError: true,
            content: [{ type: "text", text: `GitHub API returned HTTP ${res.status}: ${res.statusText}` }],
          };
        }
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error fetching PR diff from GitHub: ${(err as Error).message}` }],
        };
      }

      // 3. Process lines and filter if requested
      const lines = rawDiff.split("\n");
      let outputLines: string[] = [];

      if (file_path_filter) {
        let inTargetChunk = false;
        for (const line of lines) {
          if (line.startsWith("diff --git ")) {
            inTargetChunk = line.toLowerCase().includes(file_path_filter.toLowerCase());
          }
          if (inTargetChunk) {
            outputLines.push(line);
            if (outputLines.length >= limit) {
              outputLines.push(`\n... [Truncated: reached ${limit} lines limit]`);
              break;
            }
          }
        }
      } else {
        outputLines = lines.slice(0, limit);
        if (lines.length > limit) {
          outputLines.push(`\n... [Truncated: showing first ${limit} of ${lines.length} lines]`);
        }
      }

      return {
        content: [{ type: "text", text: outputLines.join("\n") }],
        structuredContent: { targetRepo: "Supremeai-bd/supremeai", targetUrl: `https://github.com/Supremeai-bd/supremeai/pull/${pr_number}` },
      };
    }
  );

  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 3): GitHub রান-আইডির টাইপ এককরণ।
  // github_workflow_runs number id ফেরত দেয়, কিন্তু rerun/approve/cancel টুলগুলো
  // strict z.number() চাইত — এজেন্ট লিস্ট থেকে আইডি কপি করে দিলেই ভ্যালিডেশনে মরত
  // (string "52859216293" বা number 52859216293 — দুটোই এখন গ্রহণ করবে)।
  // কোনো সংখ্যা-স্ট্রিং নয়, প্রকৃত ধনাত্মক পূর্ণসংখ্যা হতে হবে — NaN/0/ঋণাত্মক বাতিল।
  const runIdUnion = z.union([z.string(), z.number()])
    .transform((value) => Number(String(value).trim()))
    .refine((value) => Number.isSafeInteger(value) && value > 0, "GitHub Actions run ID must be a positive integer");

  // বাংলা মন্তব্য: ফর্ক PR ওয়ার্কফ্লো রান approve এবং ব্যর্থ রান rerun করার একক হেল্পার
  async function triggerWorkflowRunAction(
    toolName: string,
    runId: number,
    action: "approve" | "rerun" | "rerun-failed-jobs" | "cancel",
    repo?: string,
  ) {
    const targetRepo = repo || "Supremeai-bd/supremeai";
    const ownerRepo = targetRepo.includes("/") ? targetRepo : `Supremeai-bd/${targetRepo}`;
    // #2295 follow-up: তৃতীয় প্রহরী (defense-in-depth) — RequestContext + admin
    // rank + Supremeai-bd org allowlist; capability secret-ও সাথে থাকে।
    const deny = assertWorkflowRunMutator(toolName, ownerRepo, action);
    if (deny) {
      return { isError: true, content: [{ type: "text" as const, text: deny }] };
    }
    // Loop-guard (P0-2): agent-tier rerun-এ একই run-এর পুনরাবৃত্তি cap; admin exempt।
    const isRerun = action === "rerun" || action === "rerun-failed-jobs";
    const loopKey = `${ownerRepo}#${runId}`;
    const belowAdmin = roleRank(RequestContextStore.getRole()) < 2;
    if (isRerun && belowAdmin) {
      const loopDeny = checkRerunLoopGuard(loopKey);
      if (loopDeny) {
        return { isError: true, content: [{ type: "text" as const, text: loopDeny }] };
      }
    }
    const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
    if (!token) {
      return {
        isError: true,
        content: [{ type: "text" as const, text: "GITHUB_TOKEN or GH_TOKEN is not configured on MCP Tower." }],
      };
    }
    if (isRerun && belowAdmin) recordRerunAttempt(loopKey);
    const url = `https://api.github.com/repos/${ownerRepo}/actions/runs/${runId}/${action}`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "SupremeAI-MCP-Tower",
      },
    });
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      return {
        isError: true,
        content: [{ type: "text" as const, text: `GitHub ${action} failed (${res.status}): ${body.slice(0, 300)}` }],
      };
    }
    return {
      content: [{
        type: "text" as const,
        text: JSON.stringify({ ok: true, repo: ownerRepo, runId, action, status: res.status }, null, 2),
      }],
      structuredContent: { targetRepo: ownerRepo, targetUrl: `https://github.com/${ownerRepo}/actions/runs/${runId}` },
    };
  }

  server.registerTool(
    "github.approve_workflow_run",
    {
      description: "Approve a pending GitHub Actions workflow run (e.g. fork PR 'Approve and run' gate).",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        run_id: runIdUnion.describe("GitHub Actions workflow run ID (number or numeric string)"),
        repo: z.string().optional().describe("Target repository name" + repoDefaultNote()),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ run_id, repo }) => triggerWorkflowRunAction("github.approve_workflow_run", run_id, "approve", repo),
  );

  server.registerTool(
    "github.rerun_workflow",
    {
      description: "Re-run a GitHub Actions workflow run (all jobs or failed jobs only).",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        run_id: runIdUnion.describe("GitHub Actions workflow run ID (number or numeric string)"),
        failed_only: z.boolean().optional().describe("If true, re-run only failed jobs (default: false)"),
        repo: z.string().optional().describe("Target repository name" + repoDefaultNote()),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ run_id, failed_only, repo }) =>
      triggerWorkflowRunAction("github.rerun_workflow", run_id, failed_only ? "rerun-failed-jobs" : "rerun", repo),
  );

  // #2295 follow-up: running run থামানো — rerun/approve-এর সমপর্যায়ের mutator
  // (capability secret R4 + assertWorkflowRunMutator + requireAdminScope)।
  server.registerTool(
    "github.cancel_workflow_run",
    {
      description: "Cancel a running GitHub Actions workflow run (admin-only; same guard class as rerun/approve).",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        run_id: runIdUnion.describe("GitHub Actions workflow run ID (number or numeric string)"),
        repo: z.string().optional().describe("Target repository name" + repoDefaultNote()),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ run_id, repo }) => triggerWorkflowRunAction("github.cancel_workflow_run", run_id, "cancel", repo),
  );

  server.registerTool(
    "github.list_dependabot_alerts",
    {
      description: "List open Dependabot security alerts (read-only, #1365 / #1419).",
      annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        repo: z.string().optional().describe("Target repo (default: Supremeai-bd/supremeai)"),
        per_page: z.number().int().min(1).max(100).optional().describe(
          "GitHub-REST page-size, fully honored (#1572): per_page ?? default 30, clamped to GitHub's 1..100 envelope"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ repo, per_page }) => {
      const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
      if (!token) return { isError: true, content: [{ type: "text" as const, text: "GITHUB_TOKEN or GH_TOKEN missing." }] };
      const ownerRepo = repo && repo.includes("/") ? repo : `Supremeai-bd/${repo || "supremeai"}`;
      const limit = resolvePerPage(per_page, undefined, 30);
      const res = await fetch(`https://api.github.com/repos/${ownerRepo}/dependabot/alerts?state=open&per_page=${limit}`, {
        headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": "SupremeAI-MCP-Tower" },
      });
      if (!res.ok) {
        const body = await res.text().catch(() => "");
        return { isError: true, content: [{ type: "text" as const, text: `Dependabot API ${res.status}: ${body.slice(0, 300)}` }] };
      }
      const alerts = (await res.json()) as Array<{ number: number; security_advisory?: { severity?: string; summary?: string }; dependency?: { package?: { name?: string } } }>;
      const summary = alerts.map((a) => ({
        number: a.number,
        severity: a.security_advisory?.severity,
        package: a.dependency?.package?.name,
        summary: a.security_advisory?.summary,
      }));
      return {
        content: [{ type: "text" as const, text: JSON.stringify({ repo: ownerRepo, count: summary.length, alerts: summary }, null, 2) }],
        structuredContent: { targetRepo: ownerRepo, targetUrl: `https://github.com/${ownerRepo}/security/dependabot` },
      };
    },
  );

  server.registerTool(
    "github.delete_stale_branches",
    {
      description: "Fail-closed cleanup: delete remote branches that are NOT main and have NO open PR (#1061 / #1419).",
      annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: true },
      inputSchema: {
        repo: z.string().optional().describe("Target repo (default: Supremeai-bd/supremeai)"),
        dry_run: z.boolean().optional().describe("If true, list candidates without deleting (default: true)"),
      },
      outputSchema: targetEchoSchema,
    },
    async ({ repo, dry_run }) => {
      const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
      if (!token) return { isError: true, content: [{ type: "text" as const, text: "GITHUB_TOKEN or GH_TOKEN missing." }] };
      const ownerRepo = repo && repo.includes("/") ? repo : `Supremeai-bd/${repo || "supremeai"}`;
      const headers = { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": "SupremeAI-MCP-Tower" };
      const [prsRes, brRes] = await Promise.all([
        fetch(`https://api.github.com/repos/${ownerRepo}/pulls?state=open&per_page=100`, { headers }),
        fetch(`https://api.github.com/repos/${ownerRepo}/branches?per_page=100`, { headers }),
      ]);
      if (!prsRes.ok || !brRes.ok) {
        return { isError: true, content: [{ type: "text" as const, text: `GitHub API error: prs=${prsRes.status}, branches=${brRes.status}` }] };
      }
      const openHeads = new Set(((await prsRes.json()) as Array<{ head?: { ref?: string } }>).map((p) => p.head?.ref).filter(Boolean));
      const branches = ((await brRes.json()) as Array<{ name: string }>).map((b) => b.name);
      const candidates = branches.filter((b) => b !== "main" && !openHeads.has(b));
      const deleted: string[] = [];
      if (dry_run === false) {
        for (const b of candidates) {
          const del = await fetch(`https://api.github.com/repos/${ownerRepo}/git/refs/heads/${encodeURIComponent(b)}`, { method: "DELETE", headers });
          if (del.ok) deleted.push(b);
        }
      }
      return {
        content: [{ type: "text" as const, text: JSON.stringify({ repo: ownerRepo, dry_run: dry_run !== false, candidates, deleted }, null, 2) }],
        structuredContent: { targetRepo: ownerRepo, targetUrl: `https://github.com/${ownerRepo}/branches` },
      };
    },
  );
}
