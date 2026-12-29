import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { env } from "../lib/env.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../../../..");

const CANDIDATE_REGISTRY_PATHS = [
  path.join(REPO_ROOT, "config", "service_registry.yaml"),
  path.join(process.cwd(), "config", "service_registry.yaml"),
  path.join(__dirname, "../../../../config", "service_registry.yaml"),
  path.join(__dirname, "../../config", "service_registry.yaml"),
  path.join(__dirname, "../config", "service_registry.yaml"),
  "/app/config/service_registry.yaml",
];

export interface AuthoritativeServiceTarget {
  name: string;
  role: string;
  platform: string;
  renderAccountId: string;
  renderServiceId: string;
  runtimeUrl: string;
  healthPath: string;
  readinessPath: string;
  releasePath: string;
  repo: string;
  branch: string;
  watchPaths?: string[];
  excludePaths?: string[];
  source?: "env" | "registry" | "default";
}

/**
 * Account ID mapping for Render services.
 * Mirrors account.registry.ts Render accounts 1..6 and paykari.
 */
const ACCOUNT_MAP: Record<string, string> = {
  api: "render-api",
  core: "render-primary",
  worker: "render-worker",
  scraper: "render-scraper",
  mcp: "render-mcp",
  brain: "render-brain",
};

/**
 * Environment render object key mapping (e.g. core -> primary, mcp -> controlTower)
 */
const ENV_RENDER_KEY_MAP: Record<string, string> = {
  core: "primary",
  api: "api",
  worker: "worker",
  scraper: "scraper",
  mcp: "controlTower",
  brain: "brain",
};

/**
 * Embedded SSOT topology defaults.
 * Guarantees containerized runtimes (Docker/Render) resolve canonical URLs, ports,
 * and service IDs even when config/service_registry.yaml is not mounted in the image.
 */
export const CANONICAL_TOPOLOGY_DEFAULTS: Record<string, AuthoritativeServiceTarget> = {
  api: {
    name: "api",
    role: "API Slot A — Blue (supremeai-api-blue) · Public API Gateway & Multi-LLM Router",
    platform: "render",
    renderAccountId: "render-api",
    renderServiceId: env.render.api.serviceId || "srv-dbappass728c7396p580",
    runtimeUrl: env.render.api.url || "https://supremeai-api-ulw0.onrender.com",
    healthPath: "/healthz",
    readinessPath: "/readyz",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    // #2567 রি-স্ট্রাকচার: gateway/ → apps/gateway/ (config/service_registry.yaml SSOT-সহ sync)
    watchPaths: ["apps/gateway/**", "render.yaml", "ops/runtime/infisical_bootstrap.py"],
    excludePaths: ["ops/lib/render_client.py", "apps/gateway/tests/**"],
    source: "default",
  },
  core: {
    name: "core",
    role: "API Slot B — Green (supremeai-api-green) · Primary Core Intelligence Runtime",
    platform: "render",
    renderAccountId: "render-primary",
    renderServiceId: env.render.primary.serviceId || "srv-dau7c9ek1f9s73almn0g",
    runtimeUrl: env.render.primary.url || "https://supremeai-primary-node-5xso.onrender.com",
    healthPath: "/health",
    readinessPath: "/health/ready",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    // #2567: backend/→apps/core; SSOT yaml-এর সাথে হুবহু
    watchPaths: ["apps/core/**", "render.yaml"],
    excludePaths: ["apps/core/tests/**"],
    source: "default",
  },
  worker: {
    name: "worker",
    role: "Worker Slot A — Blue (supremeai-worker-blue) · Background Async Task Worker",
    platform: "render",
    renderAccountId: "render-worker",
    renderServiceId: env.render.worker.serviceId || "srv-dabm7evqj5pc738jkf30",
    runtimeUrl: env.render.worker.url || "https://supremeai-worker-node.onrender.com",
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["apps/core/**", "render.yaml"],
    excludePaths: ["apps/core/tests/**"],
    source: "default",
  },
  scraper: {
    name: "scraper",
    role: "Worker Slot B — Async Worker Green (supremeai-worker-green)",
    platform: "render",
    renderAccountId: "render-scraper",
    renderServiceId: env.render.scraper.serviceId || "srv-dabm7gfqj5pc738jkicg",
    runtimeUrl: env.render.scraper.url || "https://supremeai-scraper-node.onrender.com",
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["apps/core/**", "render.yaml"],
    excludePaths: ["apps/core/tests/**"],
    source: "default",
  },
  browser: {
    name: "browser",
    role: "Dedicated Live Remote Browser & Stealth Web Automation Node (supremeai-browser-live)",
    platform: "render",
    renderAccountId: "render-browser",
    renderServiceId: env.render.browser.serviceId || "srv-dcp7brkipgvc739rj0e0",
    runtimeUrl: env.render.browser.url || "https://supremeai-browser-live-4wp8.onrender.com",
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["apps/browser/Dockerfile", "apps/browser/requirements.txt", "apps/browser/*.py", "render.yaml"],
    excludePaths: ["apps/browser/*/**"],
    source: "default",
  },
  mcp: {
    name: "mcp",
    role: "MCP Control Plane Slot A — Blue (supremeai-mcp-blue)",
    platform: "render",
    renderAccountId: "render-mcp",
    renderServiceId: env.render.controlTower.serviceId || "srv-dbv1u0ou01pc73cil0tg",
    runtimeUrl: env.render.controlTower.url || "https://supremeai-mcp-tower-live.onrender.com",
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["infra/mcp-control-plane/**", "ops/runtime/infisical_bootstrap.py", "render.yaml"],
    excludePaths: [
      "infra/mcp-control-plane/test_*.ts",
      "infra/mcp-control-plane/test/**",
      "infra/mcp-control-plane/*.md",
      "infra/mcp-control-plane/**/*.md",
    ],
    source: "default",
  },
  mcp_green: {
    name: "mcp_green",
    role: "MCP Control Plane Slot B — Green (supremeai-mcp-green)",
    platform: "render",
    renderAccountId: "render-mcp-green",
    renderServiceId: env.render.controlTowerBackup.serviceId || "srv-dabm7inqj5pc738jkrt0",
    runtimeUrl: env.render.controlTowerBackup.url,
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["infra/mcp-control-plane/**", "ops/runtime/infisical_bootstrap.py", "render.yaml"],
    excludePaths: [
      "infra/mcp-control-plane/test_*.ts",
      "infra/mcp-control-plane/test/**",
      "infra/mcp-control-plane/*.md",
      "infra/mcp-control-plane/**/*.md",
    ],
    source: "default",
  },
  brain: {
    name: "brain",
    role: "Dedicated Tiny AI Brain Node (Qdrant & Small Local Models)",
    platform: "render",
    renderAccountId: "render-brain",
    renderServiceId: env.render.brain.serviceId || "srv-dbirv58ae00c73chgsb0",
    runtimeUrl: env.render.brain.url || "https://supremeai-tiny-brain.onrender.com",
    healthPath: "/health",
    readinessPath: "/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["apps/core/services/brain/**", "render.yaml"],
    source: "default",
  },
  frontend: {
    name: "frontend",
    role: "SupremeAI Studio Public Mission Control UI",
    platform: "cloudflare",
    renderAccountId: "none",
    renderServiceId: "",
    // Verified 2026-11-21: the live SPA is served by Cloudflare Pages.
    // The audit's frontend repository is the public client repo, not backend.
    // বাংলা মন্তব্য: Cloudflare Pages-এ `/release` হিট করলে SPA fallback হিসেবে HTML (`index.html`) আসে;
    // প্রকৃত Edge JSON হেলথ ও রিলিজ ম্যানিফেস্ট সার্ভ হয় `/api/health` এবং `/api/releases/latest` পাথে।
    runtimeUrl: "https://supremeai-studio.pages.dev",
    healthPath: "/api/health",
    readinessPath: "/api/health",
    releasePath: "/api/releases/latest",
    repo: "Supremeai-bd/supremeai-public",
    branch: "main",
    watchPaths: ["src/**", "server.ts", "package.json", "version.json"],
    source: "default",
  },
  cloudflare: {
    name: "cloudflare",
    role: "Global Zero-Trust & Keepwarm Mesh Edge Proxy",
    platform: "cloudflare",
    renderAccountId: "none",
    renderServiceId: "",
    // Worker code and route are defined by
    // infra/cloudflare-studio-proxy/src/index.js and
    // config/service_registry.yaml (production_url + /cf-health).
    // বাংলা মন্তব্য (audit F3): supremeai.live DNS-dead (NXDOMAIN); লাইভ Cloudflare Pages origin।
    runtimeUrl: "https://supremeai-studio.pages.dev",
    healthPath: "/api/health",
    readinessPath: "/api/health",
    releasePath: "/release",
    repo: "Supremeai-bd/supremeai",
    branch: "main",
    watchPaths: ["infra/cloudflare*/**"],
    source: "default",
  },
};

/**
 * Find the first existing service registry path on disk.
 */
export function findServiceRegistryPath(): string | null {
  for (const candidate of CANDIDATE_REGISTRY_PATHS) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

/**
 * Lightweight, zero-dependency YAML service registry parser.
 * Reads config/service_registry.yaml directly to provide authoritative topology,
 * falling back gracefully to typed canonical topology defaults if the file is absent.
 */
export function loadAuthoritativeServices(): Record<string, AuthoritativeServiceTarget> {
  const result: Record<string, AuthoritativeServiceTarget> = {
    ...CANONICAL_TOPOLOGY_DEFAULTS,
  };

  const registryPath = findServiceRegistryPath();
  if (!registryPath) {
    return result;
  }

  try {
    const raw = fs.readFileSync(registryPath, "utf-8");
    const lines = raw.split(/\r?\n/);

    let inServices = false;
    let currentKey = "";
    let currentBlock: Record<string, string> = {};
    let currentLists: Record<string, string[]> = {};
    let currentListKey = "";

    function flush() {
      if (currentKey && currentBlock.render_name) {
        const renderAccountId = ACCOUNT_MAP[currentKey] || "render-primary";
        const envIdVar = currentBlock.canonical_service_id_env;
        const envUrlVar = currentBlock.canonical_url_env;

        let source: "env" | "registry" | "default" = "registry";
        let renderServiceId = "";
        let runtimeUrl = "";

        if (envIdVar && process.env[envIdVar]?.trim()) {
          renderServiceId = process.env[envIdVar]!.trim();
          source = "env";
        } else if (currentBlock.render_service_id) {
          renderServiceId = currentBlock.render_service_id;
        }

        if (envUrlVar && process.env[envUrlVar]?.trim()) {
          runtimeUrl = process.env[envUrlVar]!.trim();
          source = "env";
        } else if (currentBlock.production_url) {
          runtimeUrl = currentBlock.production_url;
        }

        // Fallback to env.render configuration
        const envKey = ENV_RENDER_KEY_MAP[currentKey] || currentKey;
        const envRenderObj = (env.render as Record<string, any>)?.[envKey];
        if (envRenderObj) {
          if (!renderServiceId && envRenderObj.serviceId) renderServiceId = envRenderObj.serviceId;
          if (!runtimeUrl && envRenderObj.url) runtimeUrl = envRenderObj.url;
        }

        // Final fallback to typed defaults
        const defaultTarget = CANONICAL_TOPOLOGY_DEFAULTS[currentKey];
        if (!renderServiceId && defaultTarget?.renderServiceId) {
          renderServiceId = defaultTarget.renderServiceId;
        }
        if (!runtimeUrl && defaultTarget?.runtimeUrl) {
          runtimeUrl = defaultTarget.runtimeUrl;
        }

        result[currentKey] = {
          name: currentKey,
          role: currentBlock.role || defaultTarget?.role || "",
          platform: currentBlock.platform || defaultTarget?.platform || "render",
          renderAccountId,
          renderServiceId,
          runtimeUrl,
          healthPath: currentBlock.health_path || defaultTarget?.healthPath || "/health",
          readinessPath: currentBlock.readiness_path || defaultTarget?.readinessPath || "/health",
          releasePath: currentBlock.release_path || defaultTarget?.releasePath || "/release",
          repo: currentBlock.source_repo || defaultTarget?.repo || "Supremeai-bd/supremeai",
          branch: currentBlock.branch || defaultTarget?.branch || "main",
          watchPaths: currentLists.watch_paths || defaultTarget?.watchPaths || [],
          excludePaths: currentLists.exclude_paths || defaultTarget?.excludePaths || [],
          source,
        };
      }
      currentBlock = {};
      currentLists = {};
      currentListKey = "";
    }

    for (const line of lines) {
      if (line.trim().startsWith("#") || !line.trim()) continue;

      if (line.startsWith("services:")) {
        inServices = true;
        continue;
      }

      if (!inServices) continue;

      const topMatch = line.match(/^  ([a-zA-Z0-9_-]+):$/);
      if (topMatch) {
        flush();
        currentKey = topMatch[1];
        continue;
      }

      if (currentKey) {
        const listItemMatch = line.match(/^\s{6,8}-\s*["']?(.*?)["']?\s*$/);
        if (listItemMatch && currentListKey) {
          if (!currentLists[currentListKey]) currentLists[currentListKey] = [];
          currentLists[currentListKey].push(listItemMatch[1]);
          continue;
        }

        if (line.startsWith("    ")) {
          const propMatch = line.trim().match(/^([a-zA-Z0-9_-]+):\s*(.*)$/);
          if (propMatch) {
            const key = propMatch[1];
            let val = propMatch[2].trim();
            if (val === "" || val === "[]") {
              currentListKey = key;
              currentLists[key] = [];
              continue;
            }
            currentListKey = "";
            if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
              val = val.slice(1, -1);
            }
            currentBlock[key] = val;
          }
        }
      }
    }

    flush();
  } catch (err) { console.error(err instanceof Error ? err.name : "error"); }

  return result;
}

export function resolveServiceTarget(serviceName: string): AuthoritativeServiceTarget | null {
  const catalog = loadAuthoritativeServices();
  const normalized = serviceName.trim().toLowerCase();

  // Direct hit or alias resolution
  if (catalog[normalized]) return catalog[normalized];

  if (normalized === "backend-api" || normalized === "gateway") {
    return catalog["api"] ?? null;
  }
  if (normalized === "primary" || normalized === "supremeai-core") {
    return catalog["core"] ?? null;
  }
  if (normalized === "browser") {
    return catalog["scraper"] ?? null;
  }
  if (normalized === "tower" || normalized === "control-tower") {
    return catalog["mcp"] ?? null;
  }
  if (normalized === "tiny-brain") {
    return catalog["brain"] ?? null;
  }

  return null;
}

export interface ServiceIdentity {
  logicalName: string;
  provider: "render" | "cloudflare" | "vercel" | "external";
  accountId: string;
  serviceId: string;
  runtimeUrl: string;
  healthPath: string;
  readinessPath: string;
  releasePath: string;
  repo: string;
  branch: string;
  watchPaths: string[];
  source: "registry" | "env" | "default";
  verified: boolean;
  verificationError?: string;
  registryFound: boolean;
  registryPath: string | null;
}

export function resolveServiceIdentity(serviceName: string): ServiceIdentity | null {
  const target = resolveServiceTarget(serviceName);
  if (!target) return null;

  const errors: string[] = [];
  if (target.platform === "render") {
    if (!target.renderServiceId) {
      errors.push("missing render service id");
    } else if (!/^srv-[a-zA-Z0-9]+$/i.test(target.renderServiceId)) {
      errors.push(`invalid service id format: ${target.renderServiceId}`);
    }
  }

  if (!target.runtimeUrl || !/^https?:\/\//i.test(target.runtimeUrl)) {
    errors.push("missing or invalid runtime url");
  }

  const regPath = findServiceRegistryPath();

  return {
    logicalName: target.name,
    provider: (target.platform as ServiceIdentity["provider"]) || "render",
    accountId: target.renderAccountId,
    serviceId: target.renderServiceId,
    runtimeUrl: target.runtimeUrl,
    healthPath: target.healthPath,
    readinessPath: target.readinessPath,
    releasePath: target.releasePath,
    repo: target.repo,
    branch: target.branch,
    watchPaths: target.watchPaths || [],
    source: target.source || "default",
    verified: errors.length === 0,
    ...(errors.length ? { verificationError: errors.join("; ") } : {}),
    registryFound: Boolean(regPath),
    registryPath: regPath,
  };
}

export interface ServiceRef {
  canonicalServiceId: string;
  providerId: string;
  providerNativeId: string;
  deploymentId?: string;
  deploymentSha?: string;
  environment: "development" | "staging" | "production";
  tenantId?: string;
  region?: string;
  instanceId?: string;
  capabilityVersion: string;
}

export interface DeploymentRef {
  service: ServiceRef;
  artifactDigest?: string;
  runtimeCommit?: string;
  schemaVersion?: string;
  rolloutGeneration?: string;
}

/**
 * Converts a service name or AuthoritativeServiceTarget into a canonical ServiceRef.
 * Prevents ID drift across health probes, diagnostic graphs, and remediation gates.
 */
export function toServiceRef(
  serviceOrTarget: string | AuthoritativeServiceTarget,
  overrides: Partial<ServiceRef> = {},
): ServiceRef | null {
  const target =
    typeof serviceOrTarget === "string"
      ? resolveServiceTarget(serviceOrTarget)
      : serviceOrTarget;
  if (!target) return null;

  return {
    canonicalServiceId: target.name,
    providerId: target.platform || "render",
    providerNativeId: target.renderServiceId,
    environment: overrides.environment ?? "production",
    capabilityVersion: overrides.capabilityVersion ?? "v2",
    ...overrides,
  };
}

/**
 * Builds an immutable DeploymentRef binding a canonical ServiceRef to runtime commit & schema state.
 */
export function toDeploymentRef(
  serviceOrTarget: string | AuthoritativeServiceTarget | ServiceRef,
  meta: Omit<DeploymentRef, "service"> = {},
): DeploymentRef | null {
  const serviceRef =
    typeof serviceOrTarget === "object" && "canonicalServiceId" in serviceOrTarget
      ? serviceOrTarget
      : toServiceRef(serviceOrTarget);
  if (!serviceRef) return null;

  return {
    service: serviceRef,
    ...meta,
  };
}

/**
 * Detects duplicate providerNativeId or runtimeUrl collisions across the service catalog.
 */
export function detectCatalogCollisions(): Array<{
  field: "providerNativeId" | "runtimeUrl";
  value: string;
  services: string[];
}> {
  const catalog = loadAuthoritativeServices();
  const byNativeId = new Map<string, string[]>();
  const byUrl = new Map<string, string[]>();

  for (const [key, entry] of Object.entries(catalog)) {
    if (entry.renderServiceId) {
      const list = byNativeId.get(entry.renderServiceId) ?? [];
      if (!list.includes(entry.name || key)) list.push(entry.name || key);
      byNativeId.set(entry.renderServiceId, list);
    }
    if (entry.runtimeUrl) {
      const normalizedUrl = entry.runtimeUrl.replace(/\/+$/, "").toLowerCase();
      const list = byUrl.get(normalizedUrl) ?? [];
      if (!list.includes(entry.name || key)) list.push(entry.name || key);
      byUrl.set(normalizedUrl, list);
    }
  }

  const collisions: Array<{
    field: "providerNativeId" | "runtimeUrl";
    value: string;
    services: string[];
  }> = [];

  for (const [value, services] of byNativeId.entries()) {
    if (services.length > 1) {
      collisions.push({ field: "providerNativeId", value, services });
    }
  }
  for (const [value, services] of byUrl.entries()) {
    if (services.length > 1) {
      collisions.push({ field: "runtimeUrl", value, services });
    }
  }

  return collisions;
}

/**
 * Task 3.1 & 3.2 Free-Tier Safeguard:
 * Detects if multiple Render services share the same Render Account ID or API Key,
 * which would violate the Render 750h free-tier isolation policy.
 */
export function detectRenderAccountCollisions(): Array<{
  renderAccountId: string;
  services: string[];
  violation: boolean;
}> {
  const catalog = loadAuthoritativeServices();
  const byAccount = new Map<string, string[]>();

  for (const [key, entry] of Object.entries(catalog)) {
    if (entry.platform === "render" && entry.renderAccountId) {
      const list = byAccount.get(entry.renderAccountId) ?? [];
      const serviceName = entry.name || key;
      if (!list.includes(serviceName)) list.push(serviceName);
      byAccount.set(entry.renderAccountId, list);
    }
  }

  const accountCollisions: Array<{
    renderAccountId: string;
    services: string[];
    violation: boolean;
  }> = [];

  for (const [renderAccountId, services] of byAccount.entries()) {
    if (services.length > 1) {
      accountCollisions.push({
        renderAccountId,
        services,
        violation: true,
      });
    }
  }

  return accountCollisions;
}

/**
 * Audits complete Render Free-Tier 750h account isolation compliance.
 */
export function auditRenderFreeTierIsolation(): {
  compliant: boolean;
  accountsAllocated: number;
  totalServices: number;
  collisions: Array<{ renderAccountId: string; services: string[] }>;
} {
  const collisions = detectRenderAccountCollisions();
  const catalog = loadAuthoritativeServices();
  const renderServices = Object.values(catalog).filter((s) => s.platform === "render");
  const uniqueAccounts = new Set(renderServices.map((s) => s.renderAccountId).filter(Boolean));

  return {
    compliant: collisions.length === 0,
    accountsAllocated: uniqueAccounts.size,
    totalServices: renderServices.length,
    collisions: collisions.map((c) => ({ renderAccountId: c.renderAccountId, services: c.services })),
  };
}
