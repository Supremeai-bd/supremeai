import { prepareIssueLabels } from "../../lib/issue_label_policy.js";
import { buildAccountRegistry } from "../../registry/account.registry.js";
import { httpRequest, bearerAuth } from "../../lib/http.js";
import { pullsEndpoint, pullsQuery } from "../../lib/github_pagination.js";
import { getGitHubAppInstallationToken } from "./app_token.js";
import { extractErrorSnippet, type ErrorSnippet } from "./log_snippet.js";
import { listZipEntries, readZipEntry, pickLogEntry, MAX_ZIP_BYTES } from "./zip.js";
import { allowedLogDownloadUrl } from "./job_logs.js";

const DEFAULT_BASE_URL = "https://api.github.com/repos/Supremeai-bd/supremeai";

export interface GitHubAccountConfig {
  apiKey: string;
  baseUrl: string;
  /** বাংলা (#1168): কোন টোকেন-উৎস আসলে ব্যবহৃত হলো — ডায়াগনস্টিক/রেট-লিমিট ডিবাগিং-এর জন্য। */
  tokenSource: "pat" | "app";
}

/**
 * বাংলা (#1168): শুধু base URL রেজলভ করে — কোনো টোকেন লাগে না, তাই সম্পূর্ণ
 * synchronous থাকে। getAccountConfig() (async, App-token fallback সহ) এবং
 * guardian/github-api.ts-এর মতো sync-প্রয়োজন কলার (যেমন repo-slug) উভয়েই
 * এই একই লজিক শেয়ার করে — ডুপ্লিকেশন ছাড়াই।
 */
export function resolveGitHubBaseUrl(accountIdOrRepo?: string): string {
  const target = accountIdOrRepo || "github-primary";
  const accounts = buildAccountRegistry();
  const account = accounts.find((a) => (a.id === target || a.displayName.includes(`/${target})`)) && a.provider === "github");
  if (account?.url) return account.url;
  const cleanRepo = target.replace(/^github-pay-/, "").replace(/^Supremeai-bd\//i, "");
  return `https://api.github.com/repos/Supremeai-bd/${cleanRepo}`;
}

export async function getAccountConfig(accountIdOrRepo?: string): Promise<GitHubAccountConfig> {
  const target = accountIdOrRepo || "github-primary";
  const accounts = buildAccountRegistry();
  const account = accounts.find((a) => (a.id === target || a.displayName.includes(`/${target})`)) && a.provider === "github");

  // বাংলা (Task 35): vault-থেকে-লোড-হওয়া PAT-ও ফলব্যাক-চেইনে রাখা হলো —
  // যাতে মূল personal account-এর (org-migration-এর আগের) প্রতিটি রিপো-অ্যাকাউন্ট GITHUB_PAT_PAYKARIBAZARONLINE
  // দিয়েই সক্রিয় হয় (Infisical pullSecretsIntoProcessEnv() রানটাইমে এটি ভরে)।
  const staticKey =
    (account ? process.env[account.apiKeyRef] : "") ||
    process.env.GITHUB_PAT_PAYKARIBAZARONLINE ||
    process.env.GITHUB_TOKEN ||
    process.env.GH_TOKEN ||
    process.env.GITHUB_PAT ||
    process.env.OPEN_SYNC_PAT ||
    process.env.SYNC_PAT ||
    process.env.SELF_HEAL_PAT ||
    "";

  // বাংলা মন্তব্য (#1168): bridge_* টুল app_token.ts-এর GitHub App installation
  // token ব্যবহার করত (১ ঘণ্টার, স্বয়ংক্রিয় রিফ্রেশ, প্রতি-installation ৫,০০০+
  // req/hour), কিন্তু এই ১৭টি github_* MCP টুল শুধু স্ট্যাটিক PAT চেইনের উপর
  // নির্ভরশীল ছিল — PAT মেয়াদোত্তীর্ণ/অনুপস্থিত হলে সরাসরি থ্রো করত, যদিও App
  // ক্রেডেনশিয়াল সচল থাকতে পারত। এখন PAT অনুপস্থিত থাকলেই (খালি স্ট্রিং) App
  // টোকেন মিন্টারে ফলব্যাক করে — PAT সবসময় অগ্রাধিকার পায় (explicit override),
  // App টোকেন নীরব সেফটি-নেট।
  let apiKey = staticKey;
  let tokenSource: "pat" | "app" = "pat";
  if (!apiKey) {
    apiKey = await getGitHubAppInstallationToken();
    tokenSource = "app";
  }
  if (!apiKey) throw new Error(`Missing GitHub Token in env for target: ${target}`);

  const baseUrl = resolveGitHubBaseUrl(accountIdOrRepo);
  return { apiKey, baseUrl, tokenSource };
}

export function githubHeaders(token: string) {
  return {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "SupremeAI-MCP-Control-Tower",
  };
}

export async function getWorkflowRuns(
  accountId: string,
  limit = 5,
  filters?: { branch?: string; status?: string; event?: string },
  compact = true,
): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  // #2295 follow-up: branch/status/event filters via URLSearchParams (encoding-safe)
  const query = new URLSearchParams({ per_page: String(limit) });
  if (filters?.branch) query.set("branch", filters.branch);
  if (filters?.status) query.set("status", filters.status);
  if (filters?.event) query.set("event", filters.event);
  const res = await httpRequest(`${baseUrl}/actions/runs?${query.toString()}`, {
    headers: githubHeaders(token),
  });
  if (!compact) return res.data;
  // বাংলা (2027-01-01 live প্রমাণ): কাঁচা GitHub payload প্রতি run-এ ~15 KB
  // (actor/avatar/repo/pull_requests ইত্যাদি) নিয়ে আসে — ৮ run = ১.২ লাখ char,
  // agent-এর context ভরিয়ে দেয়। default এখন সংক্ষিপ্ত সারি; raw=true-তে আগেরটা।
  const data = (res.data ?? {}) as any;
  const runs = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
  return {
    total_count: data.total_count ?? runs.length,
    returned: runs.length,
    repository: baseUrl.replace("https://api.github.com/repos/", ""),
    runs: runs.map((r: any) => ({
      id: r.id,
      name: r.name,
      display_title: r.display_title,
      event: r.event,
      status: r.status,
      conclusion: r.conclusion,
      branch: r.head_branch,
      head_sha: typeof r.head_sha === "string" ? r.head_sha.slice(0, 8) : r.head_sha,
      created_at: r.created_at,
      run_number: r.run_number,
      html_url: r.html_url,
    })),
  };
}

/** Return the commit currently at a repository branch. Read-only and explicit
 * about the target repository; never fall back to an implicit repository. */
export async function getRepositoryHead(
  accountIdOrRepo: string,
  branch = "main",
): Promise<{ repository: string; branch: string; sha: string; url: string }> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountIdOrRepo);
  const encodedBranch = encodeURIComponent(branch);
  const res = await httpRequest(`${baseUrl}/commits/${encodedBranch}`, {
    headers: githubHeaders(token),
  });
  if (!res.ok || !res.data || typeof res.data !== "object") {
    const message = res.data && typeof res.data === "object" && "message" in res.data
      ? String((res.data as Record<string, unknown>).message)
      : `HTTP ${res.status}`;
    throw new Error(`GitHub branch head lookup failed: ${message}`);
  }
  const data = res.data as Record<string, unknown>;
  const sha = typeof data.sha === "string" ? data.sha : "";
  if (!sha) throw new Error(`GitHub branch head response did not contain a SHA for ${branch}`);
  return {
    repository: baseUrl.replace("https://api.github.com/repos/", ""),
    branch,
    sha,
    url: typeof data.html_url === "string" ? data.html_url : `${baseUrl}/commits/${encodedBranch}`,
  };
}

/**
 * #2295 follow-up: log tail-এর নিরাপদ সীমা — default ২০০০, সীমা ১০০..২০০০০ char।
 * টাইপ-জঙ্গল/NaN সবই default-এ ফেরে (fail-safe, কখনোই অসীম payload নয়)।
 */
export function clampLogTail(tailChars: number | undefined): number {
  const dflt = 2000;
  if (tailChars === undefined || !Number.isFinite(tailChars)) return dflt;
  return Math.min(20000, Math.max(100, Math.round(tailChars)));
}

/** বাংলা: run 404 হলে (মুছে ফেলা/অনুপস্থিত) সেটা স্পষ্ট বলা — "No failed jobs" নয়। */
function runNotFound(runId: string, status: number, archived: unknown): Record<string, unknown> {
  return {
    runId,
    error: "RUN_NOT_FOUND",
    status,
    message: "এই run GitHub-এ নেই (মুছে ফেলা হয়েছে বা ভুল id)। Offload করা CI/ops run-এর log private artifact-এ সংরক্ষিত থাকতে পারে।",
    archived,
  };
}

export async function getFailedLogs(accountId: string, runId: string, tailChars?: number): Promise<unknown> {
  const tail = clampLogTail(tailChars);
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  // Get jobs for the run
  const jobsRes = await httpRequest(`${baseUrl}/actions/runs/${runId}/jobs`, {
    headers: githubHeaders(token),
  });
  if (!jobsRes.ok) {
    const archived = jobsRes.status === 404 ? await findArchivedLogArtifact(accountId, runId) : null;
    return runNotFound(runId, jobsRes.status, archived);
  }

  const jobs = (jobsRes.data as any).jobs || [];
  // #2295 follow-up: সবসময় job summary ফেরত — "কোন জায়গায় সমস্যা" দেখানো যায়
  // (আগে শুধু failure-শূন্য ক্ষেত্রে ফিরত; এখন failure-সহ সব ক্ষেত্রেই)।
  const jobSummary = jobs.map((j: any) => ({
    id: j.id,
    name: j.name,
    status: j.status,
    conclusion: j.conclusion,
    failedSteps: (Array.isArray(j.steps) ? j.steps : [])
      .filter((s: any) => s.conclusion === "failure")
      .map((s: any) => s.name),
  }));
  const failedJobs = jobs.filter((j: any) => j.conclusion === "failure");

  if (failedJobs.length === 0) {
    return { message: "No failed jobs found for this run.", runId, jobs: jobSummary };
  }

  // To get actual raw logs for a job, you hit /actions/jobs/{job_id}/logs
  const failedJobLogs = await Promise.allSettled(
    failedJobs.map(async (job: any) => {
      try {
        const logRes = await fetch(`${baseUrl}/actions/jobs/${job.id}/logs`, {
          headers: githubHeaders(token),
          redirect: 'follow'
        });
        if (!logRes.ok) throw new Error(`Failed to fetch logs: ${logRes.status}`);
        const logText = await logRes.text();
        // বাংলা (2027-01-01): tail নয় — error-anchor-কেন্দ্রিক অংশ (tail-এ শুধু
        // "Post job cleanup" boilerplate থাকত)। anchor না পেলে tail-ই fallback।
        const snippet: ErrorSnippet = extractErrorSnippet(logText, tail);
        return {
          jobId: String(job.id),
          jobName: job.name,
          failedSteps: jobSummary.find((s: any) => s.id === job.id)?.failedSteps ?? [],
          logChars: logText.length,
          matched: snippet.matched,
          snippetMode: snippet.fallbackToTail ? "tail" : "error_anchor",
          truncated: snippet.truncated,
          logsSnippet: snippet.snippet,
        };
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error");
        return { jobId: String(job.id), jobName: job.name, error: (e as Error).message };
      }
    })
  );

  return {
    runId,
    jobs: jobSummary,
    failedJobs: failedJobLogs.map(r => r.status === 'fulfilled' ? r.value : r.reason),
  };
}

/**
 * বাংলা (2027-01-01): মুছে ফেলা public run-এর log কোথায় সংরক্ষিত তা খোঁজা —
 * private default repo-র artifact-এ নামের শেষে `-<runId>` (`core-pr-3273-ci-logs-<id>`,
 * `core-tiny-brain-logs-<id>`)। নতুন artifact আগে আসে, তাই প্রথম ২ পৃষ্ঠাই যথেষ্ট।
 */
export async function findArchivedLogArtifact(
  accountId: string,
  publicRunId: string,
): Promise<Record<string, unknown> | null> {
  const { apiKey: token, baseUrl } = await getAccountConfig("github-primary");
  for (let page = 1; page <= 2; page++) {
    const res = await httpRequest(
      `${baseUrl}/actions/artifacts?per_page=100&page=${page}`,
      { headers: githubHeaders(token) },
    );
    if (!res.ok) return null;
    const artifacts = ((res.data as any)?.artifacts ?? []) as any[];
    if (!artifacts.length) return null;
    const hit = artifacts.find((a) => String(a.name).endsWith(`-${publicRunId}`));
    if (hit) {
      return {
        artifactId: String(hit.id),
        name: hit.name,
        expired: Boolean(hit.expired),
        expiresAt: hit.expires_at,
        callbackRunId: hit.workflow_run?.id ? String(hit.workflow_run.id) : null,
        repository: baseUrl.replace("https://api.github.com/repos/", ""),
        hint: hit.expired
          ? "Artifact-এর মেয়াদ শেষ — log আর পাওয়া যাবে না।"
          : `github_read_artifact (artifact_id=${hit.id}) দিয়ে সংরক্ষিত log পড়ুন।`,
      };
    }
    if (artifacts.length < 100) return null;
  }
  return null;
}

/** artifact zip ডাউনলোড (redirect-এ token যায় না; অনুমোদিত CDN host ছাড়া নয়)। */
async function downloadArtifactZip(baseUrl: string, token: string, artifactId: string): Promise<Buffer> {
  const head = await fetch(`${baseUrl}/actions/artifacts/${artifactId}/zip`, {
    headers: githubHeaders(token),
    redirect: "manual",
  });
  if (!head.ok && head.status !== 302) throw new Error(`Failed to fetch artifact: ${head.status}`);
  let bytes: ArrayBuffer;
  if (head.status === 302) {
    const location = head.headers.get("location") ?? "";
    if (!allowedLogDownloadUrl(location)) throw new Error("Untrusted artifact download URL");
    const dl = await fetch(location);
    if (!dl.ok) throw new Error(`Failed to download artifact: ${dl.status}`);
    bytes = await dl.arrayBuffer();
  } else {
    bytes = await head.arrayBuffer();
  }
  if (bytes.byteLength > MAX_ZIP_BYTES) throw new Error("Artifact archive too large");
  return Buffer.from(bytes);
}

export interface ArtifactListOptions { runId?: string; nameContains?: string; perPage?: number }

/** #3287: run DELETE হওয়ার পরে নাম-suffix (`…-<runId>`) দিয়ে archived artifact খোঁজা। */
const ARCHIVED_ARTIFACT_SCAN_PAGES = 5;

async function findArchivedArtifactsByRunSuffix(
  token: string,
  baseUrl: string,
  opts: ArtifactListOptions,
): Promise<unknown> {
  const suffix = `-${opts.runId}`;
  const found: unknown[] = [];
  let pages = 0;
  let scanCount = 0;
  for (let page = 1; page <= ARCHIVED_ARTIFACT_SCAN_PAGES; page += 1) {
    const scan = await httpRequest(`${baseUrl}/actions/artifacts?per_page=100&page=${page}`, {
      headers: githubHeaders(token),
    });
    if (!scan.ok) break;
    const rows = ((scan.data as any)?.artifacts ?? []) as any[];
    if (!rows.length) break;
    pages += 1;
    scanCount += rows.length;
    for (const row of rows) {
      if (String(row.name ?? "").endsWith(suffix)) {
        found.push({
          id: String(row.id),
          name: row.name,
          sizeBytes: row.size_in_bytes,
          expired: Boolean(row.expired),
          createdAt: row.created_at,
          expiresAt: row.expires_at,
          runId: row.workflow_run?.id ? String(row.workflow_run.id) : null,
        });
      }
    }
  }
  const repository = baseUrl.replace("https://api.github.com/repos/", "");
  if (found.length) {
    return {
      repository,
      total_count: found.length,
      returned: found.length,
      artifacts: found,
      runId: opts.runId ?? null,
      note: `Run ${opts.runId} is deleted (offloaded); matched ${found.length} archived artifact(s) by name suffix across ${scanCount} artifacts on ${pages} page(s).`,
    };
  }
  return {
    error: "ARTIFACTS_UNAVAILABLE",
    status: 404,
    runId: opts.runId ?? null,
    note: `Run ${opts.runId} is deleted and no archived artifact name ends with "-${opts.runId}" (scanned the ${scanCount} most recent artifacts across ${pages} page(s)).`,
    hint: "Artifact names follow core-pr-<PR>-ci-logs-<runId> / core-<kind>-logs-<runId>; use name_contains or the exact name, and remember archived artifacts live in the private repo (github-primary).",
  };
}

export async function listArtifacts(accountId: string, opts: ArtifactListOptions = {}): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const perPage = Math.min(100, Math.max(1, Math.round(opts.perPage ?? 50)));
  const path = opts.runId ? `/actions/runs/${opts.runId}/artifacts` : "/actions/artifacts";
  const res = await httpRequest(`${baseUrl}${path}?per_page=${perPage}`, { headers: githubHeaders(token) });
  // বাংলা মন্তব্য (#3287): offload করা run DELETE হলে run-scoped listing 404 দেয়, কিন্তু
  // artifact-টি private repo-র repo-wide list-এ থাকে (নাম `…-logs-<runId>`)। নাম-suffix
  // scan দিয়ে সেটিই খুঁজে দিই — agent-কে বিশেষ জ্ঞান ছাড়াই সঠিক উত্তর।
  if (!res.ok && res.status === 404 && opts.runId) {
    return await findArchivedArtifactsByRunSuffix(token, baseUrl, opts);
  }
  if (!res.ok) return { error: "ARTIFACTS_UNAVAILABLE", status: res.status, runId: opts.runId ?? null };
  const all = ((res.data as any)?.artifacts ?? []) as any[];
  const needle = opts.nameContains?.trim().toLowerCase();
  const artifacts = (needle ? all.filter((a) => String(a.name).toLowerCase().includes(needle)) : all).map((a) => ({
    id: String(a.id),
    name: a.name,
    sizeBytes: a.size_in_bytes,
    expired: Boolean(a.expired),
    createdAt: a.created_at,
    expiresAt: a.expires_at,
    runId: a.workflow_run?.id ? String(a.workflow_run.id) : null,
  }));
  return {
    repository: baseUrl.replace("https://api.github.com/repos/", ""),
    total_count: (res.data as any)?.total_count ?? all.length,
    returned: artifacts.length,
    artifacts,
  };
}

export interface ArtifactReadOptions { path?: string; grep?: string; maxChars?: number }

/**
 * সংরক্ষিত log artifact পড়া: `grep` দিলে মিলে যাওয়া লাইন ±২ context; না দিলে
 * error-anchor snippet (offload করা run-এ ব্যর্থতার কারণ খুঁজতে)।
 */
export async function readArtifact(
  accountId: string,
  artifactId: string,
  opts: ArtifactReadOptions = {},
): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const zip = await downloadArtifactZip(baseUrl, token, artifactId);
  const maxChars = Math.min(20000, Math.max(500, Math.round(opts.maxChars ?? 6000)));
  // বাংলা (live প্রমাণ, artifact 18415477538): callback workflow public run-এর log
  // zip-টিকে artifact-এর ভেতরে ফাইল হিসেবে রাখে — অর্থাৎ zip-এর ভেতরে zip।
  // সর্বোচ্চ দুই স্তর খুলে ভেতরের log ফাইলগুলো বের করা হয়।
  let container = zip;
  let entries = listZipEntries(zip).filter((e) => !e.name.endsWith("/"));
  let nestedArchive: string | null = null;
  for (let depth = 0; depth < 2; depth++) {
    const inner = entries.find((e) => /\.zip$/i.test(e.name));
    if (!inner || inner.size > MAX_ZIP_BYTES) break;
    nestedArchive = nestedArchive ?? inner.name;
    container = readZipEntry(container, inner);
    entries = listZipEntries(container).filter((e) => !e.name.endsWith("/"));
  }
  const names = entries.map((e) => e.name);
  const readText = (entry: (typeof entries)[number]) => readZipEntry(container, entry).toString("utf8");
  const grepRe = opts.grep ? new RegExp(opts.grep.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i") : null;

  // grep: সব log entry জুড়ে মিলে যাওয়া লাইন (প্রতি entry সর্বোচ্চ 40টি মিল)
  if (grepRe) {
    const matches: Array<{ file: string; lines: string[] }> = [];
    let remaining = maxChars;
    for (const entry of entries.slice(0, 20)) {
      const lines = readText(entry).split("\n");
      const keep = new Set<number>();
      let hits = 0;
      lines.forEach((line, i) => {
        if (hits < 40 && grepRe.test(line)) {
          hits++;
          for (let k = Math.max(0, i - 2); k <= Math.min(lines.length - 1, i + 2); k++) keep.add(k);
        }
      });
      if (!keep.size) continue;
      const out = Array.from(keep).sort((a, b) => a - b).map((i) => `${i + 1}: ${lines[i]}`);
      const block = out.join("\n").slice(0, Math.max(0, remaining));
      remaining -= block.length;
      matches.push({ file: entry.name, lines: block.split("\n") });
      if (remaining <= 0) break;
    }
    return { artifactId, nestedArchive, files: names, grep: opts.grep, truncated: remaining <= 0, matches };
  }

  // default (path ছাড়া): সব log ফাইল জুড়ে error digest — ব্যর্থ run-এ কোন job-এ
  // কী ভেঙেছে তা এক কলেই দেখা যায় (live: ১৫৪ ফাইলের মধ্যে বড় passing log নয়)।
  if (!opts.path) {
    const digest: Array<{ file: string; matched: string[]; snippet: string }> = [];
    for (const entry of entries.slice(0, 80)) {
      const found = extractErrorSnippet(readText(entry), 1500);
      if (found.fallbackToTail) continue;
      digest.push({ file: entry.name, matched: found.matched, snippet: found.snippet });
    }
    const rank = (d: { matched: string[] }) =>
      d.matched.includes("github_error") ? 0 : d.matched.some((m) => m === "traceback" || m === "exception") ? 1 : 2;
    digest.sort((a, b) => rank(a) - rank(b));
    const out: typeof digest = [];
    let used = 0;
    for (const d of digest) {
      if (used + d.snippet.length > maxChars) break;
      out.push(d);
      used += d.snippet.length;
    }
    if (out.length) {
      return { artifactId, nestedArchive, files: names.slice(0, 40), fileCount: names.length, digest: out, truncated: out.length < digest.length };
    }
    // কোনো ফাইলে error-anchor নেই (সফল run) — বড় log-এর tail নয়, সংক্ষিপ্ত সারাংশ।
    const biggest = pickLogEntry(entries);
    const tailText = biggest ? readText(biggest).slice(-800) : "";
    return {
      artifactId, nestedArchive, files: names.slice(0, 40), fileCount: names.length,
      digest: [],
      note: `কোনো log ফাইলে error-anchor (##[error]/Traceback/exit code) পাওয়া যায়নি — run সম্ভবত সফল। নির্দিষ্ট বিষয়ে জানতে grep দিন।`,
      tailFile: biggest?.name ?? null,
      tail: tailText,
    };
  }
  const chosen = pickLogEntry(entries, opts.path);
  if (!chosen) {
    return {
      artifactId, nestedArchive, files: names.slice(0, 40), fileCount: names.length,
      hint: entries.length ? "কোন ফাইল পড়বেন তা অস্পষ্ট — `path` দিন (উপরের তালিকা থেকে)।" : "Archive খালি।",
    };
  }
  const text = readText(chosen);
  const snippet = extractErrorSnippet(text, maxChars);
  return {
    artifactId,
    nestedArchive,
    file: chosen.name,
    files: names.slice(0, 40),
    fileCount: names.length,
    logChars: text.length,
    snippetMode: snippet.fallbackToTail ? "tail" : "error_anchor",
    matched: snippet.matched,
    truncated: snippet.truncated,
    snippet: snippet.snippet,
  };
}

/**
 * #2295 follow-up: job + step level status/conclusion — "কোন job/step পড়েছে"
 * সরাসরি দেখায় (read-only; log আগে নয়, আগে inventory)।
 */
export async function listRunJobs(accountId: string, runId: string, perPage = 100): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const page = Math.min(100, Math.max(1, Math.round(perPage)));
  const res = await httpRequest(`${baseUrl}/actions/runs/${runId}/jobs?per_page=${page}`, {
    headers: githubHeaders(token),
  });
  // বাংলা (2027-01-01 live প্রমাণ): মুছে ফেলা public run-এ আগে `{jobs: []}` ফিরত —
  // agent ভাবত "কোনো job-ই নেই/সব ঠিক"। এখন স্পষ্ট RUN_NOT_FOUND + archive-এর ঠিকানা।
  if (!res.ok) {
    const archived = res.status === 404 ? await findArchivedLogArtifact(accountId, runId) : null;
    return runNotFound(runId, res.status, archived);
  }
  const data = (res.data ?? {}) as any;
  const jobs = Array.isArray(data.jobs) ? data.jobs : [];
  return {
    runId,
    totalCount: data.total_count ?? jobs.length,
    jobs: jobs.map((j: any) => ({
      id: j.id,
      name: j.name,
      status: j.status,
      conclusion: j.conclusion,
      startedAt: j.started_at,
      completedAt: j.completed_at,
      htmlUrl: j.html_url,
      steps: (Array.isArray(j.steps) ? j.steps : []).map((s: any) => ({
        name: s.name,
        number: s.number,
        status: s.status,
        conclusion: s.conclusion,
        startedAt: s.started_at,
        completedAt: s.completed_at,
      })),
    })),
  };
}

/**
 * #2295 follow-up: যেকোনো job-এর raw log — tail/offset দিয়ে bounded।
 * download_run_logs-এর fallback: signed URL না পেলে (expire/404) এখান থেকে
 * job ধরে ধরে log তোলা যায়।
 */
export async function getJobLog(
  accountId: string,
  jobId: string,
  opts: { tailChars?: number; offset?: number } = {},
): Promise<unknown> {
  const tail = clampLogTail(opts.tailChars);
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const logRes = await fetch(`${baseUrl}/actions/jobs/${jobId}/logs`, {
    headers: githubHeaders(token),
    redirect: "follow",
  });
  if (!logRes.ok) throw new Error(`Failed to fetch job logs: ${logRes.status}`);
  const text = await logRes.text();
  const offset =
    opts.offset !== undefined && Number.isFinite(opts.offset) && opts.offset >= 0
      ? Math.min(Math.round(opts.offset), text.length)
      : Math.max(0, text.length - tail);
  const slice = text.slice(offset, offset + tail);
  return {
    jobId,
    totalChars: text.length,
    offset,
    chars: slice.length,
    log: slice,
  };
}

/**
 * #2295 follow-up: run-এর পুরো log zip-এর signed download URL
 * (GitHub এখানে ৩০২ redirect দেয়; URL-টি ~৫ মিনিটের জন্য কার্যকর)।
 */
export async function getRunLogsDownloadUrl(
  accountId: string,
  runId: string,
): Promise<{ downloadUrl?: string; error?: string }> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const res = await fetch(`${baseUrl}/actions/runs/${runId}/logs`, {
    headers: githubHeaders(token),
    redirect: "manual",
  });
  if (res.status === 301 || res.status === 302 || res.status === 307 || res.status === 308) {
    const location = res.headers.get("location");
    if (location) return { downloadUrl: location };
  }
  if (res.status === 404) return { error: "No logs found for this run (expired or still running)." };
  return { error: `GitHub logs endpoint responded ${res.status}.` };
}

export async function listSecrets(accountId: string): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const res = await httpRequest(`${baseUrl}/actions/secrets`, {
    headers: githubHeaders(token),
  });
  // GitHub returns only secret names, not values!
  return res.data;
}

export async function readFile(accountId: string, path: string, ref: string = "main"): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  const res = await httpRequest(`${baseUrl}/contents/${path}?ref=${ref}`, {
    headers: githubHeaders(token),
  });
  const data = res.data as any;
  if (data.content && data.encoding === "base64") {
    const decoded = Buffer.from(data.content, "base64").toString("utf-8");
    return {
      path: data.path,
      size: data.size,
      sha: data.sha,
      content: decoded,
    };
  }
  return data;
}

export async function searchCode(query: string, repo?: string, limit: number = 10): Promise<unknown> {
  const { apiKey: token } = await getAccountConfig(repo || "github-primary");
  const q = repo
    ? `${query} repo:Supremeai-bd/${repo.replace(/^Supremeai-bd\//i, "")}`
    : `${query} org:Supremeai-bd`;
  const res = await httpRequest(
    `https://api.github.com/search/code?q=${encodeURIComponent(q)}&per_page=${Math.min(limit, 30)}`,
    { headers: githubHeaders(token) },
  );
  if (!res.ok) {
    const msg =
      res.data && typeof res.data === "object" && "message" in (res.data as Record<string, unknown>)
        ? String((res.data as Record<string, unknown>).message)
        : `HTTP ${res.status}`;
    throw new Error(`GitHub code search error: ${msg}`);
  }
  const data = res.data as any;
  const items = Array.isArray(data?.items) ? data.items : [];
  return items.map((item: any) => ({
    path: item.path,
    repository: item.repository?.full_name,
    url: item.html_url,
    score: item.score,
  }));
}

export const codeSearch = searchCode;

export async function listPullRequests(
  accountId: string,
  state: string = "open",
  limit: number = 5,
  opts?: { pullNumber?: number; sort?: string; direction?: string },
): Promise<unknown> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountId);
  // #3368 / R81: single-PR addressability — the creation-ordered window
  // cannot answer "state of PR N" for any PR outside the newest ~100
  // ranks; REST GET /pulls/{number} can, at any rank (state/merged/
  // merged_at/closed_at — exactly the verdict-plane fields the #2567-class
  // re-verifications needed). pullNumber overrides the list knobs entirely.
  if (opts?.pullNumber !== undefined && opts.pullNumber !== null) {
    const res = await httpRequest(pullsEndpoint(baseUrl, opts.pullNumber), {
      headers: githubHeaders(token),
    });
    if (!res.ok || typeof res.data !== "object" || res.data === null) {
      const errorMsg =
        res.data && typeof res.data === "object" && "message" in (res.data as Record<string, unknown>)
          ? String((res.data as Record<string, unknown>).message)
          : `Failed to fetch PR #${opts.pullNumber} (HTTP ${res.status})`;
      throw new Error(`GitHub API error: ${errorMsg}`);
    }
    const pr = res.data as any;
    return [{
      number: pr.number,
      title: pr.title,
      state: pr.state,
      merged: pr.merged,
      mergedAt: pr.merged_at,
      closedAt: pr.closed_at,
      user: pr.user?.login,
      htmlUrl: pr.html_url,
      createdAt: pr.created_at,
      updatedAt: pr.updated_at,
    }];
  }
  const res = await httpRequest(`${baseUrl}/pulls?${pullsQuery(state, limit, opts?.sort, opts?.direction)}`, {
    headers: githubHeaders(token),
  });
  if (!res.ok || !Array.isArray(res.data)) {
    const errorMsg =
      res.data && typeof res.data === "object" && "message" in (res.data as Record<string, unknown>)
        ? String((res.data as Record<string, unknown>).message)
        : `Failed to list PRs (HTTP ${res.status})`;
    throw new Error(`GitHub API error: ${errorMsg}`);
  }
  const prs = res.data as any[];
  return prs.map((pr: any) => ({
    number: pr.number,
    title: pr.title,
    state: pr.state,
    merged: pr.merged,
    mergedAt: pr.merged_at,
    user: pr.user?.login,
    htmlUrl: pr.html_url,
    createdAt: pr.created_at,
    updatedAt: pr.updated_at,
  }));
}

export async function createIssue(
  accountIdOrRepo: string,
  title: string,
  body: string,
  labels?: string[]
): Promise<{ number: number; htmlUrl: string; title: string }> {
  const { apiKey: token, baseUrl } = await getAccountConfig(accountIdOrRepo);
  const canonicalLabels = labels ? await prepareIssueLabels(labels, baseUrl, githubHeaders(token)) : undefined;
  const res = await httpRequest<{ number?: number; html_url?: string; message?: string }>(`${baseUrl}/issues`, {
    method: "POST",
    headers: {
      ...githubHeaders(token),
      "Content-Type": "application/json",
    },
    body: {
      title,
      body,
      ...(canonicalLabels && canonicalLabels.length > 0 ? { labels: canonicalLabels } : {}),
    },
    timeoutMs: 15_000,
  });

  if (!res.ok || !res.data?.number) {
    const errorMsg = res.data?.message || `Failed to create issue (HTTP ${res.status})`;
    throw new Error(`GitHub create issue error: ${errorMsg}`);
  }

  return {
    number: res.data.number,
    htmlUrl: res.data.html_url || "",
    title,
  };
}

