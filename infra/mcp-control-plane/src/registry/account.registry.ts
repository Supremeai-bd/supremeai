import { env } from "../lib/env.js";
import { getActiveRedisAccount } from "../lib/redis_chain.js";
import { ProviderName } from "./provider.registry.js";
import { Capability } from "./capability.registry.js";
import type { SlotColor, SlotGroup } from "./slot.map.js";
import { roleRank, type UserRole } from "../policy/auth.context.js";

export interface ProviderAccount {
  id: string;
  provider: ProviderName;
  displayName: string;
  role: string;
  environment: "production" | "staging" | "development";
  capabilities: Capability[];
  /** Env var name for API key — NOT the value itself */
  apiKeyRef: string;
  /** Compatibility aliases for the same account's key. */
  apiKeyRefs?: string[];
  /** Optional: URL or endpoint */
  url?: string;
  /** Optional: service/resource ID */
  serviceId?: string;
  /** Optional: explicit health-check path appended to `url` (system.health).
   *  When absent, the probe tries /health then /api/v1/health. Providers with
   *  non-HTTP health semantics (github/supabase/redis) get dedicated probes. */
  healthPath?: string;
  /** Is this account available? (key present in env) */
  available: boolean;
  /** Exclude suspended/ephemeral accounts from routine system.health probes. */
  healthCheck?: boolean;
  /** Blue-Green slot group for Render services (api | worker | mcp | standalone). */
  slotGroup?: SlotGroup;
  /** Blue-Green slot color for Render services (blue | green | standalone). */
  slotColor?: SlotColor;
}

function isAvailable(envRef: string): boolean {
  const val = process.env[envRef] ?? "";
  return val.length > 0;
}

/**
 * Canonical federation repositories under the Supremeai-bd organization
 * (SSOT: Pure Single Monorepo Model - Supremeai-bd/supremeai).
 * Historical satellites remain registered for test and historical account discovery compatibility.
 */
export const CANONICAL_FEDERATION_REPOS = [
  "supremeai",
  "supremeai-studio",
  "supremeai-core",
  "supremeai-api",
  "supremeai-browser",
  "supremeai-vscode",
] as const;

export const ACTIVE_FEDERATION_REPOS = [
  "supremeai",
] as const;

export const ARCHIVED_FEDERATION_REPOS = [
  "supremeai-studio",
  "supremeai-core",
  "supremeai-api",
  "supremeai-browser",
  "supremeai-vscode",
] as const;

export const GITHUB_ORGANIZATION = "Supremeai-bd";

// In-memory registry of discovered repositories under the organization.
// Initialized with ACTIVE repos only — MCP tower monitors live code repos.
const discoveredOrgRepos = new Set<string>(ACTIVE_FEDERATION_REPOS);

/**
 * Register a newly discovered repository name under the organization.
 */
export function registerDiscoveredOrgRepo(repoName: string): void {
  const normalized = repoName.trim().toLowerCase();
  // Core Isolation: supremeai is never exposed as generic satellite
  if (normalized === "supremeai") return;
  // Constitution: Pure 3-Repository Topology. Historical archived satellites
  // (supremeai-core, api, browser, vscode, archive) must never be tracked or monitored as live services.
  if ((ARCHIVED_FEDERATION_REPOS as readonly string[]).includes(normalized)) return;
  if (normalized && !discoveredOrgRepos.has(normalized)) {
    discoveredOrgRepos.add(normalized);
  }
}

/**
 * Get all tracked repository names under the organization.
 */
export function getTrackedOrgRepos(): string[] {
  return Array.from(discoveredOrgRepos);
}

/**
 * Dynamically discover repositories under Supremeai-bd from GitHub API.
 * Updates discoveredOrgRepos in memory without requiring server restart or code edits.
 */
export async function refreshDiscoveredOrgRepos(): Promise<string[]> {
  const token =
    process.env["GITHUB_TOKEN"] ||
    process.env["GH_TOKEN"] ||
    process.env["GITHUB_PAT"] ||
    process.env["GITHUB_PAT_PAYKARIBAZARONLINE"];
  try {
    const res = await fetch(`https://api.github.com/orgs/${GITHUB_ORGANIZATION}/repos?per_page=100`, {
      headers: {
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });
    if (res.ok) {
      const repos = (await res.json()) as Array<{ name?: string }>;
      for (const r of repos) {
        if (r.name) registerDiscoveredOrgRepo(r.name);
      }
    }
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }
  return getTrackedOrgRepos();
}

/**
 * Registry is built dynamically from env at startup.
 * Adding a new account = add env vars + add entry here.
 */
export function buildAccountRegistry(): ProviderAccount[] {
  const hasAnyRenderKey =
    isAvailable("RENDER_API_KEY") ||
    isAvailable("RENDER_API_TOKEN") ||
    isAvailable("RENDER_API_KEY_PAYKARI");

  const hasAnyGithubToken =
    isAvailable("GITHUB_PAT_PAYKARIBAZARONLINE") ||
    isAvailable("GITHUB_TOKEN") ||
    isAvailable("GH_TOKEN") ||
    isAvailable("GITHUB_PAT") ||
    isAvailable("OPEN_SYNC_PAT") ||
    isAvailable("SYNC_PAT");

  return [
    // ── Render ──────────────────────────────────────────
    {
      // বাংলা (V.3 registry drift fix 2027-01-02): render-primary আসলে core
      // primary-node (srv-dau7…, env.render.primary) — displayName আগে ভুলভাবে
      // api-green বলত। api-green = নিচে render-account-9 (srv-dcrc…, key_9)।
      id: "render-primary",
      provider: "render",
      displayName: "Render Core Primary (supremeai-primary-node)",
      role: "core-api-green",
      slotGroup: "api",
      slotColor: "green",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_1",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN", "RENDER_API_KEY_PAYKARI"],
      url: env.render.primary.url,
      serviceId: env.render.primary.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_1") || hasAnyRenderKey || Boolean(env.render.primary.url),
    },
    {
      id: "render-worker",
      provider: "render",
      displayName: "Render Worker Blue (supremeai-worker-blue)",
      role: "async-worker-blue",
      slotGroup: "worker",
      slotColor: "blue",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_2",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN", "RENDER_API_KEY_PAYKARI"],
      url: env.render.worker.url,
      serviceId: env.render.worker.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_2") || hasAnyRenderKey || Boolean(env.render.worker.url),
    },
    {
      id: "render-scraper",
      provider: "render",
      displayName: "Render Worker Green (supremeai-worker-green)",
      role: "async-worker-green",
      slotGroup: "worker",
      slotColor: "green",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_3",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN", "RENDER_API_KEY_PAYKARI"],
      url: env.render.scraper.url,
      serviceId: env.render.scraper.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_3") || hasAnyRenderKey || Boolean(env.render.scraper.url),
    },
    {
      id: "render-mcp",
      provider: "render",
      displayName: "Render MCP Blue (supremeai-mcp-blue)",
      role: "mcp-control-blue",
      slotGroup: "mcp",
      slotColor: "blue",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_PAYKARI",
      apiKeyRefs: ["RENDER_API_KEY_PAYKARI"],
      url: env.render.controlTower.url,
      serviceId: env.render.controlTower.serviceId,
      healthPath: "/health",
      available: Boolean(env.render.controlTower.apiKey || env.render.controlTower.url),
    },
    {
      id: "render-api",
      provider: "render",
      displayName: "Render API Blue (supremeai-api-blue)",
      role: "gateway-api-blue",
      slotGroup: "api",
      slotColor: "blue",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_5",
      apiKeyRefs: ["RENDER_API_KEY_API", "RENDER_API_KEY", "RENDER_API_TOKEN", "RENDER_API_KEY_PAYKARI"],
      url: env.render.api.url,
      serviceId: env.render.api.serviceId,
      healthPath: "/readyz",
      available: isAvailable("RENDER_API_KEY_5") || isAvailable("RENDER_API_KEY_API") || hasAnyRenderKey || Boolean(env.render.api.url),
    },
    {
      id: "render-brain",
      provider: "render",
      displayName: "Render Brain (supremeai-brain)",
      role: "micro-ai-brain",
      slotGroup: "standalone",
      slotColor: "standalone",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_6",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN", "RENDER_API_KEY_PAYKARI"],
      url: env.render.brain.url,
      serviceId: env.render.brain.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_6") || hasAnyRenderKey || Boolean(env.render.brain.url),
    },
    {
      id: "render-mcp-green",
      provider: "render",
      displayName: "Render MCP Green (supremeai-mcp-green)",
      role: "mcp-control-green",
      slotGroup: "mcp",
      slotColor: "green",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_4",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN"],
      url: env.render.controlTowerBackup.url,
      serviceId: env.render.controlTowerBackup.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_4") || Boolean(env.render.controlTowerBackup.url),
    },
    {
      id: "render-browser",
      provider: "render",
      displayName: "Render Browser (supremeai-browser-live)",
      role: "live-browser-node",
      slotGroup: "standalone",
      slotColor: "standalone",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_7",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN"],
      url: env.render.browser.url,
      serviceId: env.render.browser.serviceId,
      healthPath: "/health",
      available: isAvailable("RENDER_API_KEY_7") || hasAnyRenderKey || Boolean(env.render.browser.url),
    },
    {
      // বাংলা মন্তব্য: Render Account 9 (RENDER_API_KEY_9 — supremeai-api-green, srv-dcrcgdrl550s73cd7deg)
      id: "render-account-9",
      provider: "render",
      displayName: "Render Account 9 (supremeai-api-green)",
      role: "core-api-green-account9",
      slotGroup: "standalone",
      slotColor: "standalone",
      environment: "production",
      capabilities: ["health", "logs", "deploy", "restart", "env_vars"],
      apiKeyRef: "RENDER_API_KEY_9",
      apiKeyRefs: ["RENDER_API_KEY", "RENDER_API_TOKEN"],
      url: process.env.RENDER_API_GREEN_9_URL || "https://supremeai-api-green.onrender.com",
      serviceId: process.env.RENDER_API_GREEN_9_SERVICE_ID || "srv-dcrcgdrl550s73cd7deg",
      healthPath: "/healthz",
      available: isAvailable("RENDER_API_KEY_9") || hasAnyRenderKey,
    },

    // ── GitHub — SupremeAI Primary (Supremeai-bd/supremeai) ────────
    {
      id: "github-primary",
      provider: "github",
      displayName: `GitHub Repo (${GITHUB_ORGANIZATION}/supremeai)`,
      role: "source-control",
      environment: "production",
      capabilities: ["health", "logs", "metrics"],
      apiKeyRef: "GITHUB_TOKEN",
      apiKeyRefs: ["GH_TOKEN", "GITHUB_PAT", "GITHUB_PAT_PAYKARIBAZARONLINE", "OPEN_SYNC_PAT", "SYNC_PAT"],
      url: `https://api.github.com/repos/${GITHUB_ORGANIZATION}/supremeai`,
      available: hasAnyGithubToken,
    },

    // ── GitHub — SupremeAI Public (Supremeai-bd/supremeai-public) ──
    {
      id: "github-supremeai-public",
      provider: "github",
      displayName: `GitHub Repo (${GITHUB_ORGANIZATION}/supremeai-public)`,
      role: "source-control",
      environment: "production",
      capabilities: ["health", "logs", "metrics"],
      apiKeyRef: "GITHUB_TOKEN",
      apiKeyRefs: ["GH_TOKEN", "GITHUB_PAT", "GITHUB_PAT_PAYKARIBAZARONLINE", "OPEN_SYNC_PAT", "SYNC_PAT"],
      url: `https://api.github.com/repos/${GITHUB_ORGANIZATION}/supremeai-public`,
      available: hasAnyGithubToken,
    },

    // ── GitHub — Supremeai-bd Organization Level Monitor ──
    {
      id: "github-org-supremeai-bd",
      provider: "github",
      displayName: `GitHub Organization (${GITHUB_ORGANIZATION})`,
      role: "organization",
      environment: "production",
      capabilities: ["health", "metrics"],
      apiKeyRef: "GITHUB_TOKEN",
      apiKeyRefs: ["GH_TOKEN", "GITHUB_PAT", "GITHUB_PAT_PAYKARIBAZARONLINE", "OPEN_SYNC_PAT", "SYNC_PAT"],
      url: `https://api.github.com/orgs/${GITHUB_ORGANIZATION}`,
      available: hasAnyGithubToken,
    },

    // ── GitHub — Supremeai-bd federation (Dynamic Org-Wide Auto-Discovery) ──
    ...getTrackedOrgRepos().filter((repoName) => repoName !== "supremeai").map((repoName) => ({
      id: `github-pay-${repoName}`,
      provider: "github" as const,
      displayName: `GitHub Repo (${GITHUB_ORGANIZATION}/${repoName})`,
      role: "source-control",
      environment: "production" as const,
      capabilities: ["health", "logs", "metrics"] as Capability[],
      apiKeyRef: "GITHUB_TOKEN",
      apiKeyRefs: ["GH_TOKEN", "GITHUB_PAT", "GITHUB_PAT_PAYKARIBAZARONLINE", "OPEN_SYNC_PAT", "SYNC_PAT"],
      url: `https://api.github.com/repos/${GITHUB_ORGANIZATION}/${repoName}`,
      available: hasAnyGithubToken,
    })),

    // ── Supabase ──────────────────────────────────────────
    {
      id: "supabase-primary",
      provider: "supabase",
      displayName: "Supabase Primary (Postgres + Auth)",
      role: "primary-db",
      environment: "production",
      capabilities: ["health", "metrics"],
      apiKeyRef: "SUPABASE_SERVICE_ROLE_KEY",
      apiKeyRefs: ["SUPABASE_KEY", "SUPABASE_ANON_KEY"],
      url: env.supabase.url,
      available:
        isAvailable("SUPABASE_SERVICE_ROLE_KEY") ||
        isAvailable("SUPABASE_KEY") ||
        isAvailable("SUPABASE_ANON_KEY") ||
        isAvailable("SUPABASE_DATABASE_URL"),
    },

    // ── Redis (Upstash) — Auto-Rotating Multi-Account Chain (#26) ────
    (() => {
      const active = getActiveRedisAccount();
      const label = active?.label || "primary";
      const tokenRef = label === "primary" ? "UPSTASH_REDIS_REST_TOKEN" : `UPSTASH_REDIS_${label.toUpperCase()}_REST_TOKEN`;
      return {
        id: "redis-primary",
        provider: "redis" as const,
        displayName: label === "primary" ? "Upstash Redis (Multi-Account Chain: 5 accounts)" : `Upstash Redis (Multi-Account Chain: 5 accounts [auto-rotated: ${label}])`,
        role: "cache",
        environment: "production" as const,
        capabilities: ["health", "metrics", "storage"] as const,
        apiKeyRef: tokenRef,
        // Prefer the active account's REST URL (https, port 443)
        url: active?.restUrl || env.redis.restUrl || env.redis.url,
        available: Boolean(active?.restUrl || active?.tcpUrl) || isAvailable(tokenRef) || isAvailable("UPSTASH_REDIS_REST_TOKEN") || isAvailable("REDIS_URL"),
      };
    })(),

    // ── Cloudflare (5-Account Federation Pool) ────────────
    {
      id: "cloudflare-primary",
      provider: "cloudflare",
      displayName: "Cloudflare Edge Mesh (Federation Pool: 5 accounts)",
      role: "edge",
      environment: "production",
      capabilities: ["health", "metrics", "logs"],
      apiKeyRef: "CLOUDFLARE_API_TOKEN",
      url: env.cloudflare.workerUrl,
      available:
        isAvailable("CLOUDFLARE_API_TOKEN") ||
        isAvailable("CLOUDFLARE_GLOBAL_API_KEY") ||
        isAvailable("CLOUDFLARE_SECONDARY_GLOBAL_API_KEY") ||
        isAvailable("CLOUDFLARE_TERTIARY_GLOBAL_API_KEY") ||
        isAvailable("CLOUDFLARE_QUATERNARY_GLOBAL_API_KEY") ||
        isAvailable("CLOUDFLARE_QUINARY_GLOBAL_API_KEY") ||
        Boolean(env.cloudflare.workerUrl),
    },

    // ── Infisical ─────────────────────────────────────────
    {
      id: "infisical-primary",
      provider: "infisical",
      displayName: "Infisical (Secrets Manager)",
      role: "secrets",
      environment: "production",
      capabilities: ["health", "secrets"],
      apiKeyRef: "INFISICAL_CLIENT_SECRET",
      apiKeyRefs: ["INFISICAL_TOKEN"],
      available: isAvailable("INFISICAL_CLIENT_SECRET") || isAvailable("INFISICAL_TOKEN"),
    },

    // ── Kaggle ────────────────────────────────────────────
    {
      id: "kaggle-pool",
      provider: "kaggle",
      displayName: "Kaggle Accounts Pool (6 keys)",
      role: "data-science",
      environment: "production",
      capabilities: ["health", "storage"],
      apiKeyRef: "KAGGLE_API_TOKENS",
      available: env.kaggle.tokens.length > 0,
    },

    // ── Notifications ─────────────────────────────────────
    {
      id: "telegram-primary",
      provider: "telegram",
      displayName: "Telegram Alerts Bot",
      role: "alerts",
      environment: "production",
      capabilities: ["health", "notify"],
      apiKeyRef: "TELEGRAM_BOT_TOKEN",
      available: isAvailable("TELEGRAM_BOT_TOKEN"),
    },

    // ── External Monitoring, Vector DB, Model Hub & R2 Backups ──
    {
      id: "uptimerobot-primary",
      provider: "uptimerobot",
      displayName: "UptimeRobot (Live Fleet Monitors)",
      role: "external-uptime",
      environment: "production",
      capabilities: ["health", "metrics"],
      apiKeyRef: "UPTIMEROBOT_API_KEY",
      url: "https://api.uptimerobot.com/v2",
      available: isAvailable("UPTIMEROBOT_API_KEY"),
      healthCheck: false,
    },
    {
      id: "huggingface-primary",
      provider: "huggingface",
      displayName: "Hugging Face (njelitltd/tiny-brain)",
      role: "model-hub",
      environment: "production",
      capabilities: ["health", "storage"],
      apiKeyRef: "HF_API_KEY",
      apiKeyRefs: ["HUGGINGFACE_API_KEY", "HF_TOKEN"],
      url: "https://huggingface.co/api/whoami-v2",
      available: isAvailable("HF_API_KEY") || isAvailable("HUGGINGFACE_API_KEY") || isAvailable("HF_TOKEN"),
      healthCheck: false,
    },
    {
      id: "qdrant-primary",
      provider: "qdrant",
      displayName: "Qdrant Cloud (Vector Store)",
      role: "vector-db",
      environment: "production",
      capabilities: ["health", "storage"],
      apiKeyRef: "QDRANT_API_KEY",
      url: process.env.QDRANT_URL || "",
      available: isAvailable("QDRANT_URL") && isAvailable("QDRANT_API_KEY"),
      healthCheck: false,
    },
    {
      // বাংলা মন্তব্য (Rule 12 Hard-Cut): কার্ড-ফ্রি স্ট্যাকে Cloudflare R2 অব্যবহৃত;
      // আসল নাইটলি DB ব্যাকআপ `ops/backup/pg_nightly_backup.py` + `BACKUP_ENCRYPTION_KEY` দিয়ে চলে।
      id: "encrypted-db-backup",
      provider: "github",
      displayName: "Encrypted Nightly DB Backups (AES-256)",
      role: "backup-storage",
      environment: "production",
      capabilities: ["health", "storage"],
      apiKeyRef: "BACKUP_ENCRYPTION_KEY",
      available: isAvailable("BACKUP_ENCRYPTION_KEY"),
      healthCheck: false,
    },
  ];
}

export const ADMIN_ONLY_GITHUB_REPOS = new Set([
  "github-org-supremeai-bd",
]);

/**
 * Role-aware repository & account filter:
 * - Admin & supremeadmin (rank >= 2): see all accounts (primary monorepo, org monitor, satellites).
 * - Agent (rank 1): see the primary monorepo SSOT repository ('supremeai') for autonomous task execution and bridge PRs.
 *   Organization monitor is strictly restricted to admin.
 * - Viewer / guest / restricted_viewer (rank 0): only see public-safe SSOT repository ('supremeai' for GitHub).
 */
export function getAccountsForRole(role?: UserRole): ProviderAccount[] {
  const allAccounts = buildAccountRegistry();
  const rank = roleRank(role);

  if (rank >= 2) {
    return allAccounts;
  }

  return allAccounts.filter((account) => {
    if (account.provider !== "github") {
      return true;
    }
    // Organization monitor: admin-only
    if (account.id === "github-org-supremeai-bd" || account.role === "organization") {
      return false;
    }

    // Extract repo name
    const match = /\/repos\/([^/]+)\/([^/?#]+)/.exec(account.url ?? "");
    const repoName = (match ? match[2].replace(/\.git$/, "") : account.id.replace(/^github-pay-/, "")).toLowerCase();

    // Admin-only core and operational infrastructure repos
    if (ADMIN_ONLY_GITHUB_REPOS.has(repoName)) {
      return false;
    }

    // Archived satellites must never be exposed as live accounts
    if ((ARCHIVED_FEDERATION_REPOS as readonly string[]).includes(repoName)) {
      return false;
    }

    // Agent and viewer: see primary monorepo SSOT repository ('supremeai')
    if (rank <= 1) {
      return repoName === "supremeai" || account.id === "github-primary";
    }

    return true;
  });
}

/** Accounts that should appear in routine system.health output. */
export function getHealthCheckAccountsForRole(role?: UserRole): ProviderAccount[] {
  return getAccountsForRole(role).filter((account) => account.healthCheck !== false);
}
