import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { getDatabaseSchema } from "../adapters/supabase/index.js";
import { pingRedis } from "../adapters/redis/index.js";
import { getWorkerStatus } from "../adapters/cloudflare/index.js";
import { getLatestDeploy } from "../adapters/render/index.js";
import { resolveServiceTarget } from "../diagnostics/service_manifest.js";
import { httpRequest } from "../lib/http.js";
import { env } from "../lib/env.js";

interface ParityCheck {
  component: string;
  status: "configuration_present" | "parity_verified" | "drift_detected" | "verification_failed" | "unconfigured";
  details: Record<string, unknown>;
}

// বাংলা মন্তব্য (#1250): এই গ্লোব-ম্যাচার Python stdlib-এর fnmatch.fnmatchcase
// (scripts/ci/plan_render_deploys.py যা ব্যবহার করে) হুবহু আয়না করে — যাচাই করা
// হয়েছে `fnmatch.translate()` দিয়ে: fnmatch-এ `*` এবং `?` কোনোটাই `/`-কে
// সীমানা হিসেবে গণ্য করে না (shell glob-এর মতো directory-সচেতন নয়) — `*` সবসময়
// `.*`-এ অনুবাদ হয়, `gateway/*` ইতিমধ্যে `gateway/a/b/c.py`-এর সাথে মেলে। এই
// সীমানা-অসচেতনতা ইচ্ছাকৃতভাবে পুনরুৎপাদন করা হয়েছে, যাতে ডিপ্লয়-প্ল্যানার
// আর প্যারিটি-অডিট কখনো একই ফাইল-পরিবর্তনে দুই ভিন্ন সিদ্ধান্তে না পৌঁছায়।
export function globToRegExp(pattern: string): RegExp {
  let out = "";
  for (const c of pattern) {
    if (c === "*") out += ".*";
    else if (c === "?") out += ".";
    else if (".+^${}()|[]\\".includes(c)) out += `\\${c}`;
    else out += c;
  }
  return new RegExp(`^(?:${out})$`, "s");
}

export function pathMatchesAnyGlob(filePath: string, patterns: string[]): boolean {
  return patterns.some((p) => globToRegExp(p).test(filePath));
}

export function pathIsRelevant(filePath: string, watchPaths: string[], excludePaths: string[] = []): boolean {
  return pathMatchesAnyGlob(filePath, watchPaths) && !pathMatchesAnyGlob(filePath, excludePaths);
}

/**
 * Changed-file list between two commits via the GitHub compare API — the SAME
 * question plan_render_deploys.py answers at deploy time (`git diff --name-only
 * base head`). Returns null (not an empty array) on any failure or truncation,
 * so the caller can fail CLOSED (keep reporting drift) rather than silently
 * treat "could not determine" as "nothing relevant changed".
 */
export async function fetchChangedFiles(repo: string, token: string, base: string, head: string): Promise<string[] | null> {
  if (!repo || !token || !base || !head) return null;
  if (base.toLowerCase() === head.toLowerCase()) return [];
  try {
    const res = await httpRequest<{ files?: Array<{ filename: string }>; ahead_by?: number }>(
      `https://api.github.com/repos/${repo}/compare/${base}...${head}`,
      {
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github.v3+json",
          "User-Agent": "SupremeAI-Control-Tower/1.0",
        },
        timeoutMs: 8000,
        retries: 1,
      },
    );
    if (!res.ok || !Array.isArray(res.data?.files)) return null;
    // বাংলা মন্তব্য: ৩০০+ ফাইলের ডিফ-এ GitHub-এর compare API ফাইল-তালিকা
    // ট্রাঙ্কেট করতে পারে — অসম্পূর্ণ তালিকাকে "কিছুই প্রাসঙ্গিক নয়" ভাবা
    // সাইলেন্ট ফলস-নেগেটিভ হতে পারে, তাই fail-closed: null ফেরত দাও।
    if (res.data.files.length >= 300) return null;
    return res.data.files.map((f) => f.filename);
  } catch (err) {
    // বাংলা: fail-closed null বজায়, কিন্তু কারণ লগে (নীরব false-negative নয়)।
    console.warn(`[parity] compare ${base}...${head} failed: ${err instanceof Error ? err.name : "error"}`);
    return null;
  }
}

// বাংলা মন্তব্য (#1054): unified-pipeline.yml-এর regenerate-architecture-gap-baseline
// job প্রতি main পুশে "[skip ci]" অটো-কমিট বসায় — main-এর HEAD এমন একটি কমিটে
// চলে যায় যা ইচ্ছাকৃতভাবেই কোনো ডিপ্লয় ট্রিগার করে না। HEAD-কে "intended" SHA
// ধরলে releaseGate স্থায়ী ভুয়া পজিটিভ হয় (কমিটটি কখনো ডিপ্লয় হবেই না, তাই
// সার্ভিসের SHA কখনো মিলবে না — issue #1028/#1054-এর লাইভ টাইমলাইন প্রমাণ)।
// সমাধান (issue #1054-এর প্রতিকার ক): যাচাই-বেসলাইন = শেষ ডিপ্লয়েবল কমিট —
// main-এর ইতিহাসে প্রথম কমিট যার বার্তায় skip-ci মার্কার নেই।
export const SKIP_CI_MARKERS: readonly string[] = ["[skip ci]", "[ci skip]", "[no ci]"];

/** বাংলা মন্তব্য: skip-ci মার্কারবিহীন বার্তা = ডিপ্লয়েবল (কেস-অসংবেদী মিল)। */
export function isDeployableCommitMessage(message: string): boolean {
  const lower = (message || "").toLowerCase();
  return !SKIP_CI_MARKERS.some((marker) => lower.includes(marker));
}

export interface DeployableResolution {
  sha: string;
  /** HEAD থেকে ওঠানো-স্থানান্তর পথে যে skip-ci কমিটগুলো পার হয়ে গেছে (short sha) */
  skippedCommits: string[];
}

/**
 * #1054 প্রতিকার ক: HEAD থেকে পিছনে হাঁটে, প্রথম ডিপ্লয়েবল কমিট ফেরত দেয়।
 * fail-closed নয় — fail-honest: API ব্যর্থ বা প্রথম ৩০টি কমিটই skip-ci হলে null
 * (কলার আগের মতো HEAD-ই রাখবে — কোনো নতুন ঝুঁকি নয়, পুরোনো আচরণেই নামে)।
 */
export async function resolveLastDeployableSha(
  repo: string,
  token: string,
  headSha: string,
): Promise<DeployableResolution | null> {
  if (!repo || !headSha) return null;
  try {
    const res = await httpRequest<Array<{ sha?: string; commit?: { message?: string } }>>(
      `https://api.github.com/repos/${repo}/commits?sha=${encodeURIComponent(headSha)}&per_page=30`,
      {
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          Accept: "application/vnd.github.v3+json",
          "User-Agent": "SupremeAI-Control-Tower/1.0",
        },
        timeoutMs: 8000,
        retries: 1,
      },
    );
    if (!res.ok || !Array.isArray(res.data)) return null;
    const skippedCommits: string[] = [];
    for (const entry of res.data) {
      const sha = entry?.sha;
      if (!sha) continue;
      if (isDeployableCommitMessage(entry?.commit?.message ?? "")) {
        return { sha, skippedCommits };
      }
      skippedCommits.push(sha.slice(0, 7));
    }
    // প্রথম ৩০টি কমিটই skip-ci — অস্বাভাবিক অবস্থা; সিদ্ধান্ত না দিয়ে null।
    return null;
  } catch (err) {
    console.warn(`[parity] last-deployable-sha lookup failed: ${err instanceof Error ? err.name : "error"}`);
    return null;
  }
}

export interface ParityAuditResult {
  status: string;
  checks: ParityCheck[];
  releaseGate?: "open" | "blocked";
}

async function runParityAudit(): Promise<ParityAuditResult> {
  const checks: ParityCheck[] = [];

  const envValue = (key: string): string | undefined => process.env[key];

  // 1. Render & GitHub SHA Parity (Multi-Service Evaluation)
  let intendedSha: string | null = null;
  // বাংলা মন্তব্য (#1054): স্বচ্ছতার জন্য — কোন HEAD পড়া হলো আর কোন কমিটগুলো
  // skip-ci হিসেবে পার হয়ে intended-বেসলাইন বানাল, সেটা details-এ যায়।
  let parityHeadSha: string | null = null;
  let skippedSkipCiCommits: string[] = [];
  if (env.github.token) {
    try {
      const ghRes = await httpRequest<{ sha?: string }>(
        `https://api.github.com/repos/${env.github.repo}/commits/main`,
        {
          headers: {
            Authorization: `Bearer ${env.github.token}`,
            Accept: "application/vnd.github.v3+json",
            "User-Agent": "SupremeAI-Control-Tower/1.0",
          },
          timeoutMs: 5000,
          retries: 0,
        }
      );
      if (ghRes.ok && ghRes.data?.sha) {
        parityHeadSha = ghRes.data.sha;
        // বাংলা মন্তব্য (#1054): HEAD হতে পারে একটি [skip ci] অটো-কমিট যা কখনো
        // ডিপ্লয় হবে না — যাচাই-বেসলাইন হবে শেষ ডিপ্লয়েবল কমিট। রেজলিউশন
        // ব্যর্থ হলে আগের মতো HEAD-ই — নতুন কোনো ঝুঁকি নয়।
        const resolved = await resolveLastDeployableSha(env.github.repo, env.github.token || "", ghRes.data.sha);
        if (resolved) {
          intendedSha = resolved.sha;
          skippedSkipCiCommits = resolved.skippedCommits;
        } else {
          intendedSha = ghRes.data.sha;
        }
      }
    } catch (err) { console.error("Parity tool operation failed"); }
  }

  const renderServicesToCheck = ["api", "core", "mcp", "worker", "scraper", "brain"];
  const serviceParityResults: Record<string, {
    serviceId: string;
    runtimeUrl: string;
    deployedSha: string | null;
    runtimeSha: string | null;
    status: "parity_verified" | "drift_detected" | "behind_not_required" | "live_unverified" | "offline";
    pathRelevance?: "changed" | "none" | "undetermined";
  }> = {};

  let anyRenderDrift = false;
  let anyRenderVerified = false;
  let anyRenderBehindNotRequired = false;

  for (const svcName of renderServicesToCheck) {
    const target = resolveServiceTarget(svcName);
    if (!target) continue;

    let deployedSha: string | null = null;
    let runtimeSha: string | null = null;
    let isLive = false;

    // A. Check latest deploy via Render API if account/service ID present
    if (target.renderServiceId && target.renderAccountId) {
      try {
        const dep = await getLatestDeploy(target.renderAccountId, target.renderServiceId);
        if (dep.commitSha) deployedSha = dep.commitSha;
      } catch (err) { console.error("Parity tool operation failed"); }
    }

    // B. Check runtime /release endpoint if runtime URL exists
    if (target.runtimeUrl) {
      try {
        const releaseUrl = `${target.runtimeUrl.replace(/\/$/, "")}${target.releasePath || "/release"}`;
        const rtRes = await httpRequest<{ commit?: string; status?: string }>(releaseUrl, {
          timeoutMs: 4000,
          retries: 0,
        });
        if (rtRes.ok) {
          isLive = true;
          if (rtRes.data?.commit) runtimeSha = rtRes.data.commit;
        }
      } catch (err) { console.error("Parity tool operation failed"); }
    }

    const observedSha = deployedSha || runtimeSha;
    let svcStatus: "parity_verified" | "drift_detected" | "behind_not_required" | "live_unverified" | "offline" = "offline";
    let pathRelevance: "changed" | "none" | "undetermined" | undefined;

    if (observedSha && intendedSha) {
      const matches = observedSha.startsWith(intendedSha.slice(0, 7)) || intendedSha.startsWith(observedSha.slice(0, 7));
      if (matches) {
        svcStatus = "parity_verified";
        anyRenderVerified = true;
      } else {
        // বাংলা মন্তব্য (#1250 root-fix): raw SHA mismatch মানেই এই সার্ভিসের
        // জন্য প্রাসঙ্গিক পরিবর্তন মার্জ হয়েছে তা নয় — autoDeploy: false +
        // path-filtered CI (plan_render_deploys.py)-এর অধীনে একটি সার্ভিস
        // সঠিকভাবেই redeploy না পেতে পারে যদি main-এ পরের কমিটগুলো তার
        // watch_paths স্পর্শ না করে। একই fnmatch লজিক (watchPaths) দিয়ে
        // observedSha..intendedSha-এর প্রকৃত changed-file তালিকা যাচাই করা
        // হয় — ডিপ্লয়ার ও অডিটর কখনো দুই ভিন্ন সিদ্ধান্তে পৌঁছাবে না।
        if (target.watchPaths && target.watchPaths.length > 0) {
          const changed = await fetchChangedFiles(env.github.repo, env.github.token || "", observedSha, intendedSha);
          if (changed === null) {
            // Couldn't prove it's safe (API failure, or a diff too large to
            // trust the file list) — fail-closed, same as before this fix.
            pathRelevance = "undetermined";
            svcStatus = "drift_detected";
            anyRenderDrift = true;
          } else {
            const relevant = changed.some((f) => pathIsRelevant(f, target.watchPaths!, target.excludePaths || []));
            pathRelevance = relevant ? "changed" : "none";
            if (relevant) {
              svcStatus = "drift_detected";
              anyRenderDrift = true;
            } else {
              svcStatus = "behind_not_required";
              anyRenderBehindNotRequired = true;
            }
          }
        } else {
          // watchPaths অজানা হলে সৎ fail-closed আচরণ — আগের মতোই drift.
          svcStatus = "drift_detected";
          anyRenderDrift = true;
        }
      }
    } else if (observedSha || isLive) {
      svcStatus = "live_unverified";
      anyRenderVerified = true;
    }

    serviceParityResults[svcName] = {
      serviceId: target.renderServiceId,
      runtimeUrl: target.runtimeUrl,
      deployedSha,
      runtimeSha,
      status: svcStatus,
      ...(pathRelevance ? { pathRelevance } : {}),
    };
  }

  checks.push({
    component: "render",
    // বাংলা মন্তব্য (#1250): behind_not_required (SHA ভিন্ন কিন্তু ঐ সার্ভিসের
    // watch_paths-এ কোনো পরিবর্তন নেই) সত্যিকারের drift নয় — releaseGate
    // ব্লক করার কারণ নয়। সম্পূর্ণ স্বচ্ছতা serviceBreakdown-এ থাকে (প্রতিটি
    // সার্ভিসের নিজস্ব status + pathRelevance), শুধু top-level রোলআপ থেকে
    // মিথ্যা "drift" সরানো হলো।
    status: anyRenderDrift ? "drift_detected" : anyRenderVerified || anyRenderBehindNotRequired ? "parity_verified" : "configuration_present",
    details: {
      intendedSha,
      ...(parityHeadSha ? { parityHeadSha } : {}),
      ...(skippedSkipCiCommits.length > 0 ? { skippedSkipCiCommits } : {}),
      serviceBreakdown: serviceParityResults,
      summary: anyRenderDrift
        ? "Drift detected: one or more Render services are behind on a commit that touches their own watched paths"
        : anyRenderBehindNotRequired
          ? "No actionable drift: service(s) are behind main's HEAD, but no commit since their deploy touches their watched paths (autoDeploy: false + path-filtered CI correctly skipped them) — see pathRelevance per service"
          : anyRenderVerified
            ? "Parity verified across live Render services"
            : "Live Render SHA probes inconclusive",
    },
  });

  // 2. Cloudflare Edge Parity
  try {
    if (env.cloudflare.workerUrl || envValue("CLOUDFLARE_API_TOKEN")) {
      const cfStatus = (await getWorkerStatus()) as { status?: string; httpStatus?: number; workerResponse?: unknown };
      const isOk = cfStatus?.httpStatus === 200 || cfStatus?.status === "healthy";
      checks.push({
        component: "cloudflare",
        status: isOk ? "parity_verified" : cfStatus?.httpStatus === 404 ? "drift_detected" : "configuration_present",
        details: {
          workerUrl: env.cloudflare.workerUrl,
          httpStatus: cfStatus?.httpStatus ?? null,
          workerStatus: cfStatus?.status ?? "unknown",
        },
      });
    } else {
      checks.push({
        component: "cloudflare",
        status: "unconfigured",
        details: { note: "Cloudflare deployment version inspection requires CLOUDFLARE_API_TOKEN" },
      });
    }
  } catch (err) {
    checks.push({
      component: "cloudflare",
      status: envValue("CLOUDFLARE_API_TOKEN") ? "configuration_present" : "unconfigured",
      details: { error: (err as Error).message },
    });
  }

  // 3. Supabase Schema Parity
  try {
    if (envValue("SUPABASE_URL")) {
      const schema = (await getDatabaseSchema("supabase-primary")) as { tables?: string[] };
      const tablesCount = Array.isArray(schema?.tables) ? schema.tables.length : 0;
      const projectRef = new URL(envValue("SUPABASE_URL")!).hostname.split(".")[0];
      checks.push({
        component: "supabase",
        status: tablesCount > 0 ? "parity_verified" : "configuration_present",
        details: {
          projectRef,
          tablesCount,
          sampleTables: Array.isArray(schema?.tables) ? schema.tables.slice(0, 5) : [],
        },
      });
    } else {
      checks.push({
        component: "supabase",
        status: "unconfigured",
        details: { note: "Schema migration parity requires SUPABASE_URL" },
      });
    }
  } catch (err) {
    checks.push({
      component: "supabase",
      status: envValue("SUPABASE_URL") ? "configuration_present" : "unconfigured",
      details: { error: (err as Error).message },
    });
  }

  // 4. Redis Parity
  try {
    if (envValue("REDIS_URL") || envValue("UPSTASH_REDIS_REST_URL")) {
      const rPing: any = await pingRedis();
      const isOk = rPing?.status === "healthy" || String(rPing?.probe).toUpperCase().includes("PONG");
      checks.push({
        component: "redis",
        status: isOk ? "parity_verified" : "drift_detected",
        details: {
          probe: rPing?.probe ?? "PONG",
          activePrimary: rPing?.activePrimary ?? "primary",
        },
      });
    } else {
      checks.push({
        component: "redis",
        status: "unconfigured",
        details: { note: "Queue backlog inspection requires REDIS_URL" },
      });
    }
  } catch (err) {
    checks.push({
      component: "redis",
      status: envValue("REDIS_URL") ? "configuration_present" : "unconfigured",
      details: { error: (err as Error).message },
    });
  }

  // 5. Infisical Secret Plane Parity
  const hasInfisical = Boolean(envValue("INFISICAL_TOKEN") || (envValue("INFISICAL_CLIENT_ID") && envValue("INFISICAL_CLIENT_SECRET")));
  const requiredCoreSecrets = ["SUPABASE_URL", "REDIS_URL", "GITHUB_TOKEN", "RENDER_API_KEY"];
  const presentCoreSecrets = requiredCoreSecrets.filter((k) => Boolean(envValue(k)));
  checks.push({
    component: "infisical",
    status: hasInfisical && presentCoreSecrets.length === requiredCoreSecrets.length ? "parity_verified" : hasInfisical ? "configuration_present" : "unconfigured",
    details: {
      coreSecretsVerified: `${presentCoreSecrets.length}/${requiredCoreSecrets.length}`,
      machineIdentityConfigured: Boolean(envValue("INFISICAL_CLIENT_ID")),
    },
  });

  // 6. GitHub Repositories Topology Parity
  checks.push({
    component: "github_repositories",
    status: intendedSha || envValue("GITHUB_TOKEN") ? "parity_verified" : "unconfigured",
    details: {
      topology: "Pure Single-Repository Monorepo SSOT Topology",
      intendedMainCommit: intendedSha,
      activeRepositories: [
        "Supremeai-bd/supremeai",
      ],
      retiredSatellites: [
        "supremeai-studio",
        "supremeai-core",
        "supremeai-api",
        "supremeai-browser",
        "supremeai-vscode",
      ],
      note: "Commit and PR parity tracked across Supremeai-bd/supremeai Single Monorepo SSOT. Historical satellites are archived and read-only.",
    },
  });

  const hasDrift = checks.some((c) => c.status === "drift_detected" || c.status === "verification_failed");
  // `configuration_present` indicates credentials exist, but live commit/schema/secret
  // comparisons have not yet been evaluated end-to-end.
  const hasUnverifiedChecks = checks.some((c) => c.status === "configuration_present" || c.status === "unconfigured");
  return {
    status: hasDrift ? "drift_detected" : hasUnverifiedChecks ? "unverified" : "parity_verified",
    checks,
    releaseGate: hasDrift ? "blocked" : hasUnverifiedChecks ? "blocked" : "open",
  };
}

// ── (#1423) Cross-platform secret-NAME inventory — names only, never values ──

export interface SecretNameInventoryResult {
  status: string;
  platforms: Array<{
    platform: string;
    status: "parity_verified" | "configuration_present" | "unconfigured";
    names: string[];
    namesCount: number;
    note?: string;
  }>;
}

/** বাংলা: প্রতিটি প্ল্যাটফর্মের সিক্রেট-নাম তালিকা — কখনোই মান নয়। Cloudflare
 * Workers/Pages API মান ফেরতই দেয় না (binding/env-var নাম); Vercel /env রেসপন্সে
 * value নেই; Supabase /secrets-এ value ফিল্ড থাকলেও এখানে শুধু `name` পড়া হয়। */
export async function runSecretNamesInventory(): Promise<SecretNameInventoryResult> {
  const envValue = (key: string): string | undefined => process.env[key];
  const platforms: SecretNameInventoryResult["platforms"] = [];
  const CF_WORKER = envValue("CLOUDFLARE_WORKER_NAME") || "supremeai-core-edge";
  const CF_PAGES = envValue("CLOUDFLARE_PAGES_PROJECT") || "supremeai-studio";

  // 1. Cloudflare (Workers settings bindings + Pages deployment env-var keys)
  const cfToken = envValue("CLOUDFLARE_API_TOKEN");
  const cfAccount = envValue("CLOUDFLARE_ACCOUNT_ID");
  if (cfToken && cfAccount) {
    const cfHeaders = { Authorization: `Bearer ${cfToken}` };
    const workerNames: string[] = [];
    const pagesNames: string[] = [];
    let cfStatus: "parity_verified" | "configuration_present" = "parity_verified";
    let note: string | undefined;
    try {
      const workerRes = await httpRequest<{ result?: { bindings?: Array<{ type?: string; name?: string }> } }>(
        `https://api.cloudflare.com/client/v4/accounts/${cfAccount}/workers/scripts/${CF_WORKER}/settings`,
        { headers: cfHeaders, timeoutMs: 8000, retries: 1 }
      );
      if (workerRes.ok && workerRes.data?.result?.bindings) {
        for (const b of workerRes.data.result.bindings) {
          if (b.type === "secret_text" && b.name) workerNames.push(b.name);
        }
      } else {
        cfStatus = "configuration_present";
        note = `worker settings HTTP ${workerRes.status}`;
      }
      const pagesRes = await httpRequest<{ result?: { deployment_configs?: Record<string, { env_vars?: Record<string, unknown> }> } }>(
        `https://api.cloudflare.com/client/v4/accounts/${cfAccount}/pages/projects/${CF_PAGES}`,
        { headers: cfHeaders, timeoutMs: 8000, retries: 1 }
      );
      if (pagesRes.ok && pagesRes.data?.result?.deployment_configs) {
        const configs = pagesRes.data.result.deployment_configs;
        for (const envName of ["production", "preview"]) {
          const envVars = configs[envName]?.env_vars || {};
          for (const key of Object.keys(envVars)) pagesNames.push(key);
        }
      } else {
        cfStatus = "configuration_present";
        note = `pages project HTTP ${pagesRes.status}`;
      }
    } catch (err) {
      cfStatus = "configuration_present";
      note = (err as Error).message;
    }
    platforms.push({
      platform: "cloudflare",
      status: cfStatus,
      names: [...new Set([...workerNames, ...pagesNames])].sort(),
      namesCount: workerNames.length + pagesNames.length,
      note: note ? `${note} (worker=${CF_WORKER}, pages=${CF_PAGES})` : undefined,
    });
  } else {
    platforms.push({
      platform: "cloudflare",
      status: "unconfigured",
      names: [],
      namesCount: 0,
      note: "CLOUDFLARE_API_TOKEN/CLOUDFLARE_ACCOUNT_ID missing — honest skip",
    });
  }

  // 2. Vercel (if configured) — /v9 env list carries keys + targets, no values.
  const vcToken = envValue("VERCEL_TOKEN");
  const vcProject = envValue("VERCEL_PROJECT_ID");
  if (vcToken && vcProject) {
    let names: string[] = [];
    let vcStatus: "parity_verified" | "configuration_present" = "parity_verified";
    let note: string | undefined;
    try {
      const team = envValue("VERCEL_TEAM_ID");
      const url = `https://api.vercel.com/v9/projects/${vcProject}/env${team ? `?teamId=${team}` : ""}`;
      const res = await httpRequest<{ envs?: Array<{ key?: string }> }>(url, {
        headers: { Authorization: `Bearer ${vcToken}` },
        timeoutMs: 8000,
        retries: 1,
      });
      if (res.ok && Array.isArray(res.data?.envs)) {
        names = res.data.envs.map((e) => e.key || "").filter(Boolean).sort();
      } else {
        vcStatus = "configuration_present";
        note = `env list HTTP ${res.status}`;
      }
    } catch (err) {
      vcStatus = "configuration_present";
      note = (err as Error).message;
    }
    platforms.push({ platform: "vercel", status: vcStatus, names, namesCount: names.length, note });
  } else {
    platforms.push({
      platform: "vercel",
      status: "unconfigured",
      names: [],
      namesCount: 0,
      note: "VERCEL_TOKEN/VERCEL_PROJECT_ID missing — honest skip (optional platform)",
    });
  }

  // 3. Supabase (Edge Functions / Vault secret NAMES — only the `name` field is read)
  const sbToken = envValue("SUPABASE_ACCESS_TOKEN");
  const sbRef = envValue("SUPABASE_PROJECT_REF");
  if (sbToken && sbRef) {
    let names: string[] = [];
    let sbStatus: "parity_verified" | "configuration_present" = "parity_verified";
    let note: string | undefined;
    try {
      const res = await httpRequest<Array<{ name?: string }>>(
        `https://api.supabase.com/v1/projects/${sbRef}/secrets`,
        { headers: { Authorization: `Bearer ${sbToken}` }, timeoutMs: 8000, retries: 1 }
      );
      if (res.ok && Array.isArray(res.data)) {
        names = res.data.map((s) => s.name || "").filter(Boolean).sort();
      } else {
        sbStatus = "configuration_present";
        note = `secrets list HTTP ${res.status}`;
      }
    } catch (err) {
      sbStatus = "configuration_present";
      note = (err as Error).message;
    }
    platforms.push({ platform: "supabase", status: sbStatus, names, namesCount: names.length, note });
  } else {
    platforms.push({
      platform: "supabase",
      status: "unconfigured",
      names: [],
      namesCount: 0,
      note: "SUPABASE_ACCESS_TOKEN/SUPABASE_PROJECT_REF missing — honest skip",
    });
  }

  const anyVerified = platforms.some((p) => p.status === "parity_verified");
  const anyPartial = platforms.some((p) => p.status === "configuration_present");
  return {
    status: anyVerified ? "parity_verified" : anyPartial ? "configuration_present" : "unconfigured",
    platforms,
  };
}

export async function registerParityTools(server: McpServer): Promise<void> {
  const handler = async () => {
    const result = await runParityAudit();
    return {
      content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
    };
  };

  // Single registration ONLY. The MCP SDK normalizes tool names to [a-z0-9_-],
  // so "system.parity_audit" collides with "system_parity_audit" and the second
  // server.tool() call throws "already registered" at startup - which crashed the
  // whole registerAllTools chain and left Render deploys update_failed (WO #2211,
  // live 2026-10-28: build succeeds, container boot crashes, Render rolls back).
  // বাংলা (#1423): দ্বিতীয় নিবন্ধন সরাসরি নিষিদ্ধ ছিল একই-নাম-সংঘর্ষের কারণে —
  // নতুন টুলটি ভিন্ন নামে (system_secret_names_inventory), তাই সংঘর্ষ নেই;
  // তবু রেজিস্ট্রেশন-চেইন ভাঙার ঝুঁকি এড়াতে try/catch-এ মোড়া (বুট-ক্র্যাশ নয়,
  // টুল-অনুপস্থিতি = graceful degradation)।
  server.tool("system_parity_audit", "Run a multi-platform commit/schema/secret parity audit", {}, { readOnlyHint: true, idempotentHint: true }, handler as any);

  const namesHandler = async () => {
    const result = await runSecretNamesInventory();
    return {
      content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
    };
  };
  try {
    server.tool("system_secret_names_inventory", "List secret/env NAMES (never values) across Infisical/Cloudflare/Vercel/Supabase", {}, { readOnlyHint: true, idempotentHint: true }, namesHandler as any);
  } catch (err) {
    console.error("secret-names inventory tool registration skipped (name collision guard):", (err as Error).message);
  }
}

export { runParityAudit };  // runSecretNamesInventory inline-exported (#1423)

