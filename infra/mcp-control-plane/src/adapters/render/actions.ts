import { ActionPlan } from "../../actions/plan.js";
import { env } from "../../lib/env.js";
import { httpRequest, bearerAuth } from "../../lib/http.js";
import { createHash } from "node:crypto";
import { deleteServiceEnvVar, getEnvVarKeys, getServiceEnvVarValue, setServiceEnvVar } from "./index.js";

// বাংলা মন্তব্য (হেলথ-গেট, ২০২৬-১২-৩০): আগের verifyFn ছিল ভুয়া ("we simulate" — সবসময়
// true), ফলে ব্যর্থ deploy "SUCCESS" হিসেবে রেকর্ড হতো আর rollback-এর কোনো পথই ছিল না।
// এখন: (1) deploy-এর আগে বর্তমান live deployId ধরা হয় (rollback target),
// (2) execute-এর পর deploy status poll করা হয় যতক্ষণ না live / terminal-fail / timeout,
// (3) verify ব্যর্থ হলে executor-এর rollback step আগের live deploy-এ ফিরিয়ে দেয়
// (POST /rollback — render.rollback টুলের একই endpoint, adapter index-এর সাথে একই চুক্তি)।
// Poll/timeout env দিয়ে টিউনযোগ্য (ডিফল্ট: 10s ব্যবধানে, সর্বোচ্চ 10 মিনিট) — টেস্টে ছোট মান।

const DEPLOY_LIVE = "live";
const DEPLOY_TERMINAL_FAILURES = new Set([
  "build_failed", "update_failed", "deactivated", "canceled", "cancelled",
]);

function envPositiveInt(name: string, fallback: number): number {
  const parsed = Number.parseInt(process.env[name] ?? "", 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Render deploy list/single responses wrap the object as {deploy:{...}} or return it bare. */
function unwrapDeploy(payload: unknown): Record<string, unknown> | null {
  if (!payload || typeof payload !== "object") return null;
  const record = payload as Record<string, unknown>;
  const inner = record.deploy;
  return inner && typeof inner === "object" ? (inner as Record<string, unknown>) : record;
}

export function buildRenderDeployAction(serviceId: string, clearCache: boolean = false): ActionPlan {
  let newDeployId: string | null = null;
  let previousLiveDeployId: string | null = null;

  const apiKeyOrThrow = (): string => {
    const { apiKey } = env.render.primary;
    if (!apiKey) throw new Error("RENDER_API_KEY missing");
    return apiKey;
  };

  return {
    context: { provider: "render", action: "deploy" },
    description: `Deploy Render Service ${serviceId} (Clear Cache: ${clearCache}) with health-gated verification and auto-rollback to the previous live deploy on failure`,
    parameters: { serviceId, clearCache },
    executeFn: async () => {
      const apiKey = apiKeyOrThrow();
      // Rollback target: the currently-live deploy BEFORE we deploy (best-effort —
      // list failure must not block the deploy itself; rollback then honestly
      // reports "no previous live deploy").
      try {
        const list = await httpRequest(
          `https://api.render.com/v1/services/${serviceId}/deploys?limit=10`,
          { headers: bearerAuth(apiKey) },
        );
        if (list.ok && Array.isArray(list.data)) {
          for (const item of list.data) {
            const deploy = unwrapDeploy(item);
            if (deploy?.status === DEPLOY_LIVE && typeof deploy.id === "string") {
              previousLiveDeployId = deploy.id;
              break;
            }
          }
        }
      } catch {
        previousLiveDeployId = null;
      }

      const res = await httpRequest(`https://api.render.com/v1/services/${serviceId}/deploys`, {
        method: "POST",
        headers: bearerAuth(apiKey),
        body: { clearCache },
      });
      if (!res.ok) {
        throw new Error(`Render deploy create failed (HTTP ${res.status}): ${JSON.stringify(res.data)}`);
      }
      const created = unwrapDeploy(res.data);
      newDeployId = typeof created?.id === "string" ? created.id : null;
      return res.data;
    },
    verifyFn: async (): Promise<boolean> => {
      if (!newDeployId) return false;
      const apiKey = apiKeyOrThrow();
      const pollMs = envPositiveInt("RENDER_DEPLOY_POLL_MS", 10_000);
      const timeoutMs = envPositiveInt("RENDER_DEPLOY_VERIFY_TIMEOUT_MS", 600_000);
      const deadline = Date.now() + timeoutMs;
      for (;;) {
        const res = await httpRequest(
          `https://api.render.com/v1/services/${serviceId}/deploys/${newDeployId}`,
          { headers: bearerAuth(apiKey) },
        );
        const deploy = unwrapDeploy(res.data);
        const status = typeof deploy?.status === "string" ? deploy.status : "";
        if (status === DEPLOY_LIVE) return true;
        if (DEPLOY_TERMINAL_FAILURES.has(status)) return false;
        // অজানা/মধ্যবর্তী status (building/pending/…) — timeout পর্যন্ত অপেক্ষা।
        const remaining = deadline - Date.now();
        if (remaining <= 0) return false;
        await sleep(Math.min(pollMs, remaining));
      }
    },
    rollbackFn: async (): Promise<void> => {
      if (!previousLiveDeployId) {
        throw new Error("No previous live deploy captured — cannot auto-rollback (manual recovery required)");
      }
      const apiKey = apiKeyOrThrow();
      const res = await httpRequest(`https://api.render.com/v1/services/${serviceId}/rollback`, {
        method: "POST",
        headers: bearerAuth(apiKey),
        body: { deployId: previousLiveDeployId },
      });
      if (!res.ok) {
        throw new Error(`Render rollback failed (HTTP ${res.status}): ${JSON.stringify(res.data)}`);
      }
    },
  };
}

/** বাংলা: env মানের SHA-256 (hex) — approval/audit-এ শুধু এই hash থাকে, মান নয়। */
export function renderEnvValueHash(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

/**
 * বাংলা (২০২৬-১২-৩০, plan P1-5): env var SET — executor-action, R2 HITL।
 * মান শুধু এই closure-তেই থাকে: parameters/result/audit-এ কখনো যায় না (শুধু
 * valueHash — executor audit `plan.parameters` লিখলেও leak নেই)। execute-এর
 * আগে আগের মান (যদি থাকে) closure-তে ধরা হয় — verify ব্যর্থ হলে rollback
 * আগের মান ফেরত দেয় বা (আগে না থাকলে) key মুছে দেয়। verify = key উপস্থিতি
 * পুনরায় পড়া (presence-only; মান কখনো পড়া/echo হয় না)।
 */
export function buildRenderSetEnvAction(
  accountId: string,
  serviceId: string,
  key: string,
  value: string,
): ActionPlan {
  let previousValue: string | undefined;
  let captured = false;
  const valueHash = renderEnvValueHash(value);

  return {
    context: { provider: "render", action: "set_env_var" },
    description: `Set env var ${key} on Render Service ${serviceId} (value hash ${valueHash.slice(0, 12)}…; value never printed) with presence verification and rollback to the previous value on failure`,
    parameters: { accountId, serviceId, key, valueHash },
    executeFn: async () => {
      previousValue = await getServiceEnvVarValue(accountId, serviceId, key);
      captured = true;
      await setServiceEnvVar(accountId, serviceId, key, value);
      return { serviceId, key, previouslySet: previousValue !== undefined };
    },
    verifyFn: async (): Promise<boolean> => {
      const keys = await getEnvVarKeys(accountId, serviceId);
      return keys.includes(key);
    },
    rollbackFn: async (): Promise<void> => {
      if (!captured) {
        throw new Error("Env-set rollback unavailable: previous value was not captured before execute");
      }
      if (previousValue !== undefined) {
        await setServiceEnvVar(accountId, serviceId, key, previousValue);
      } else {
        await deleteServiceEnvVar(accountId, serviceId, key);
      }
    },
  };
}
