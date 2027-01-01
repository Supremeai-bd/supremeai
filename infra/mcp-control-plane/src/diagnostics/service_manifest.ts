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
  /**
   * বাংলা মন্তব্য (#3147, লাইভ-অডিট): blue-green slot-pair / ডিজাইন-করা শেয়ার্ড origin গ্রুপ।
   * একই originGroup-এর সার্ভিসগুলোর runtimeUrl/providerNativeId ওভারল্যাপ ইচ্ছাকৃত
   * (Slot A/Slot B একই লাইভ হোস্টে active; frontend+cloudflare Pages-origin শেয়ার) —
   * detectCatalogCollisions সেগুলোকে collision হিসেবে গণনা করে না।
   */
  originGroup?: string;
}

/**
 * Account ID mapping for Render services.
 * Mirrors account.registry.ts Render accounts 1..6 and paykari.
 */
// বাংলা মন্তব্য (#3147, লাইভ-অডিট): blue/green slot key-গুলো আগে ম্যাপ করা ছিল না —
// loader-এর ACCOUNT_MAP[currentKey] || "render-primary" fallback সব slot-কেই
// render-primary-তে ফেলে দিত (ভুল API key দিয়ে Render কল → 404)। Mapping সূত্র:
// service_registry.yaml-এর canonical_api_key_env (api_blue→RENDER_API_KEY_5→render-api,
// api_green→RENDER_API_KEY_1→render-primary, worker_blue→2, worker_green→3,
// mcp_blue→PAYKARI, mcp_green→RENDER_API_KEY_4→render-mcp-green)।
const ACCOUNT_MAP: Record<string, string> = {
  api: "render-api",
  api_blue: "render-api",
  api_green: "render-primary",
  core: "render-primary",
  worker: "render-worker",
  worker_blue: "render-worker",
  worker_green: "render-scraper",
  scraper: "render-scraper",
  mcp: "render-mcp",
  mcp_blue: "render-mcp",
  mcp_green: "render-mcp-green",
  brain: "render-brain",
};

/**
 * Environment render object key mapping (e.g. core -> primary, mcp -> controlTower)
 */
const ENV_RENDER_KEY_MAP: Record<string, string> = {
  core: "primary",
  api: "api",
  api_blue: "api",
  api_green: "primary",
  worker: "worker",
  worker_blue: "worker",
  worker_green: "scraper",
  scraper: "scraper",
  mcp: "controlTower",
  mcp_blue: "controlTower",
  mcp_green: "controlTowerBackup",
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
    originGroup: "api",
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
    // বাংলা (V.3 registry drift fix 2027-01-02): এই entry-র serviceId (srv-dau7…)
    // core primary-node-এর — api-green নয়। api-green আলাদা entry-তে আছে
    // (render-account-9, srv-dcrc…, RENDER_API_KEY_9)।
    role: "Core Primary (supremeai-primary-node) · Primary Core Intelligence Runtime",
    originGroup: "api",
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
    originGroup: "worker",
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
    originGroup: "worker",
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
    originGroup: "mcp",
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
    originGroup: "mcp",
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
    originGroup: "studio-pages",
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
    originGroup: "studio-pages",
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

        // বাংলা মন্তব্য (#3147): YAML-এর blue_green_pair মেটাডেটা originGroup-এ ট্রান্সলেট —
        // "null" স্ট্রিং বা অনুপস্থিত মানে কোনো গ্রুপ নয়।
        const blueGreenPairRaw = (currentBlock.blue_green_pair || "").trim();
        const originGroup = blueGreenPairRaw && blueGreenPairRaw !== "null"
          ? blueGreenPairRaw
          : defaultTarget?.originGroup;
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
          ...(originGroup ? { originGroup } : {}),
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

  // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 1): টাওয়ারের নিজের observe-tools
  // (system_health / resources_dashboard / status / render.* ফ্যামিলি) সার্ভিস
  // আইডি হিসেবে রিসোর্স-আইডি ফেরত দেয় — যেমন "render-primary", "render-mcp-green"।
  // এজেন্ট ওই আইডিই ডায়াগনস্টিক টুলে পাস করে → SERVICE_NOT_MAPPED → কোনো provider
  // query হতো না। এখন একই নাম-স্পেসে normalize করি: "render-" প্রিফিক্স স্ট্রিপ +
  // kebab→snake (mcp-green → mcp_green)। ডিরেক্ট-হিটের আগে-পরে দুই জায়গায় চেক
  // করা হয় যাতে ইতিমধ্যে ক্যানোনিকাল নাম দিলে আচরণ অপরিবর্তিত থাকে।
  const stripped = normalized.replace(/^render-/, "");
  if (catalog[stripped]) return catalog[stripped];
  const snake = stripped.replace(/-/g, "_");
  if (catalog[snake]) return catalog[snake];

  // বাংলা মন্তব্য (#3147): অ্যালায়াস-চেকও stripped নামের বিপরীতে — "render-primary" →
  // strip → "primary" → core-অ্যালায়াস। (stripped === normalized যখন প্রিফিক্স নেই)
  if (stripped === "backend-api" || stripped === "gateway") {
    return catalog["api"] ?? null;
  }
  if (stripped === "primary" || stripped === "supremeai-core") {
    return catalog["core"] ?? null;
  }
  if (stripped === "browser") {
    return catalog["scraper"] ?? null;
  }
  if (stripped === "tower" || stripped === "control-tower") {
    return catalog["mcp"] ?? null;
  }
  if (stripped === "tiny-brain") {
    return catalog["brain"] ?? null;
  }

  return null;
}

/**
 * বাংলা মন্তব্য (#3147): SERVICE_NOT_MAPPED এরর-এ বৈধ নামের তালিকা জুড়ে দেওয়ার
 * একক সোর্স — এজেন্ট প্রথম কলেই self-correct করতে পারবে (আগে কালো-অন্ধকার
 * ব্যর্থতা ছিল)। resolveServiceTarget-এর ক্যাটালগ থেকেই গণনা — কোনো
 * হাতে-লেখা তালিকা নয়, drift অসম্ভব।
 */
export function listResolvableServiceNames(): string[] {
  const catalog = loadAuthoritativeServices();
  const direct = new Set(Object.keys(catalog));
  // বাংলা মন্তব্য (#3147): observe-tools যে আইডি ফেরায় (render-*) সেগুলোও তালিকায় —
  // catalog key-এর kebab রূপ + লেগাসি অ্যালায়াসের render-prefixed রূপ দুটোই।
  const aliases = ["backend-api", "gateway", "primary", "supremeai-core", "tower", "control-tower", "tiny-brain"];
  for (const key of Object.keys(catalog)) {
    const kebab = key.replace(/_/g, "-");
    if (kebab !== key) direct.add(kebab);
    direct.add(`render-${kebab}`);
  }
  for (const alias of aliases) direct.add(`render-${alias}`);
  return [...direct, ...aliases].sort();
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

  // বাংলা মন্তব্য (#3147, লাইভ-অডিট): একই originGroup-এর সার্ভিসগুলোর ওভারল্যাপ ডিজাইন-করা
  // (blue-green slot-pair একই লাইভ হোস্ট শেয়ার করে; frontend+cloudflare Pages-origin
  // শেয়ার করে) — প্রকৃত collision শুধু ভিন্ন originGroup জুড়ে হলেই রিপোর্ট হয়।
  const spansOriginGroups = (field: "providerNativeId" | "runtimeUrl", value: string): boolean => {
    const services = field === "providerNativeId" ? byNativeId.get(value) ?? [] : byUrl.get(value) ?? [];
    const groups = new Set<string>();
    for (const name of services) {
      const entry = Object.values(catalog).find((candidate) => (candidate.name || "") === name);
      groups.add(entry?.originGroup ?? name);
    }
    return groups.size > 1;
  };

  const collisions: Array<{
    field: "providerNativeId" | "runtimeUrl";
    value: string;
    services: string[];
  }> = [];

  for (const [value, services] of byNativeId.entries()) {
    if (services.length > 1 && spansOriginGroups("providerNativeId", value)) {
      collisions.push({ field: "providerNativeId", value, services });
    }
  }
  for (const [value, services] of byUrl.entries()) {
    if (services.length > 1 && spansOriginGroups("runtimeUrl", value)) {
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
