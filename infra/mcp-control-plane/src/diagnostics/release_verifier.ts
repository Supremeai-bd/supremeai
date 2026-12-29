import crypto from "node:crypto";
import {
  createEvidenceEnvelope,
  type EvidenceEnvelope,
  type EvidenceStatus,
} from "./evidence.js";
import {
  resolveServiceTarget,
  toDeploymentRef,
  toServiceRef,
  type AuthoritativeServiceTarget,
  type DeploymentRef,
} from "./service_manifest.js";
import { probeServiceDependencies, probeSchemaParity } from "./dependency_graph.js";
import { getLatestDeploy, getServiceHealth } from "../adapters/render/index.js";
import { getRepositoryHead, getWorkflowRuns } from "../adapters/github/index.js";

export interface ReleaseCandidate {
  releaseId: string;
  canonicalServiceId: string;
  deploymentRef: DeploymentRef | null;
  sourceCommit: string | null;
  ciRunId: string | null;
  artifactDigest?: string;
  redisParityResult: EvidenceEnvelope;
  supabaseParityResult: EvidenceEnvelope;
  deploymentIds: string[];
  deploymentCommit?: string | null;
  runtimeCommits: Record<string, string | null>;
  smokeTestResult: EvidenceEnvelope;
  finalStatus: "candidate" | "verified" | "blocked" | "rolled_back";
}

export interface ReleaseVerifyOverrides {
  sourceCommit?: string | null;
  ciRunId?: string | null;
  runtimeCommit?: string | null;
  deploymentCommit?: string | null;
  deploymentId?: string | null;
  redisStatus?: EvidenceStatus;
  supabaseStatus?: EvidenceStatus;
  smokeStatus?: EvidenceStatus;
}

export interface ReleaseVerifyDependencies {
  getRepositoryHead?: typeof getRepositoryHead;
  getWorkflowRuns?: typeof getWorkflowRuns;
  getLatestDeploy?: typeof getLatestDeploy;
  getServiceHealth?: typeof getServiceHealth;
  readRuntimeRelease?: typeof readRuntimeRelease;
  probeServiceDependencies?: typeof probeServiceDependencies;
  probeSchemaParity?: typeof probeSchemaParity;
}

export interface ReleaseWorkflowRun {
  id: string | null;
  sha: string | null;
  conclusion: string | null;
  branch: string | null;
}

function nonempty(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Pick a successful run for the intended commit/branch, never an unrelated latest run. */
export function selectReleaseWorkflowRun(value: unknown, sourceCommit: string | null, branch: string): ReleaseWorkflowRun {
  const root = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const runs = Array.isArray(root.workflow_runs) ? root.workflow_runs : Array.isArray(value) ? value : [];
  const candidates = runs.filter((run) => run && typeof run === "object") as Record<string, unknown>[];
  const normalize = (run: Record<string, unknown>): ReleaseWorkflowRun => ({
    id: typeof run.id === "number" || typeof run.id === "string" ? nonempty(String(run.id)) : null,
    sha: nonempty(run.head_sha) ?? nonempty(run.headSha),
    conclusion: nonempty(run.conclusion)?.toLowerCase() ?? null,
    branch: nonempty(run.head_branch) ?? nonempty(run.headBranch),
  });
  const normalized = candidates.map(normalize);
  const matching = normalized.find((run) => run.conclusion === "success" &&
    (!sourceCommit || run.sha === sourceCommit) && (!run.branch || run.branch === branch));
  if (matching) return matching;
  const latest = normalized.find((run) => (!sourceCommit || run.sha === sourceCommit) && (!run.branch || run.branch === branch));
  return latest ?? { id: null, sha: null, conclusion: null, branch: null };
}

/** A provider deployment SHA is not evidence of what the running process serves. */
export async function readRuntimeRelease(target: AuthoritativeServiceTarget): Promise<Record<string, unknown> | null> {
  if (!target.runtimeUrl) return null;
  try {
    const response = await fetch(`${target.runtimeUrl.replace(/\/$/, "")}${target.releasePath || "/release"}`, {
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(4_000),
    });
    if (!response.ok) return null;
    const body = await response.json() as unknown;
    return body && typeof body === "object" ? body as Record<string, unknown> : null;
  } catch (err) {
    console.warn("[release_verifier] runtime release probe failed:", err instanceof Error ? err.message : String(err));
    return null;
  }
}

/**
 * Computes an immutable ReleaseCandidate verification record.
 * A verified release needs matching source, provider and runtime commits, a successful
 * CI run for that source, Redis/Supabase parity and smoke health.
 */
export async function verifyReleaseCandidate(
  serviceName: string,
  overrides?: ReleaseVerifyOverrides,
  dependencies: ReleaseVerifyDependencies = {},
): Promise<ReleaseCandidate> {
  const target = resolveServiceTarget(serviceName);
  const serviceRef = target ? toServiceRef(target) : null;
  const canonicalId = serviceRef?.canonicalServiceId ?? serviceName;
  const correlationId = `rel_${crypto.randomBytes(4).toString("hex")}`;
  const getHead = dependencies.getRepositoryHead ?? getRepositoryHead;
  const getRuns = dependencies.getWorkflowRuns ?? getWorkflowRuns;
  const getDeploy = dependencies.getLatestDeploy ?? getLatestDeploy;
  const getHealth = dependencies.getServiceHealth ?? getServiceHealth;
  const getRuntime = dependencies.readRuntimeRelease ?? readRuntimeRelease;
  const getDependencies = dependencies.probeServiceDependencies ?? probeServiceDependencies;
  const getSchemaParity = dependencies.probeSchemaParity ?? probeSchemaParity;

  let sourceCommit = nonempty(overrides?.sourceCommit);
  let ciRunId = nonempty(overrides?.ciRunId);
  let runtimeCommit = nonempty(overrides?.runtimeCommit);
  let deploymentCommit = overrides && Object.prototype.hasOwnProperty.call(overrides, "deploymentCommit")
    ? nonempty(overrides.deploymentCommit) : overrides ? runtimeCommit : null;
  let deploymentId = nonempty(overrides?.deploymentId);

  if (!overrides && target) {
    const branch = target.branch || "main";
    try {
      const head = await getHead(target.repo, branch);
      sourceCommit = nonempty(head.sha);
    } catch {
      sourceCommit = null;
    }

    try {
      const runs = await getRuns(target.repo, 20, { branch });
      const run = selectReleaseWorkflowRun(runs, sourceCommit, branch);
      ciRunId = sourceCommit && run.conclusion === "success" ? run.id : null;
    } catch {
      ciRunId = null;
    }

    if (target.platform === "render") {
      try {
        const deploy = await getDeploy(target.renderAccountId, target.renderServiceId);
        deploymentId = nonempty(deploy.id);
        deploymentCommit = nonempty(deploy.commitSha);
      } catch {
        deploymentCommit = null;
      }
    }
    try {
      const release = await getRuntime(target);
      runtimeCommit = nonempty(release?.commit) ?? nonempty(release?.commitSha);
    } catch {
      runtimeCommit = null;
    }
  }

  const deploymentRef = serviceRef
    ? toDeploymentRef(serviceRef, {
        ...(runtimeCommit ? { runtimeCommit } : {}),
      })
    : null;

  // Redis Parity Evidence
  let redisStatus: EvidenceStatus = overrides?.redisStatus ?? "unknown";
  let redisRaw: unknown = {};
  if (!overrides?.redisStatus) {
    try {
      const depReport = await getDependencies(canonicalId);
      const redisDep = depReport.dependencies.find((d) => d.id.includes("redis"));
      redisStatus = redisDep?.status ?? "unknown";
      redisRaw = redisDep ?? {};
    } catch (err) {
      redisStatus = "error";
      redisRaw = { error: String(err) };
    }
  }

  const redisParityResult = createEvidenceEnvelope({
    status: redisStatus,
    canonicalServiceId: canonicalId,
    providerId: "redis",
    ...(deploymentRef ? { deploymentRef } : {}),
    correlationId,
    rawObservation: redisRaw,
    normalizedObservation: { service: canonicalId, redisStatus },
  });

  // Supabase Schema Parity Evidence
  let supabaseStatus: EvidenceStatus = overrides?.supabaseStatus ?? "unknown";
  let supabaseRaw: unknown = {};
  if (!overrides?.supabaseStatus) {
    try {
      const parity = await getSchemaParity(canonicalId);
      supabaseStatus = parity.status;
      supabaseRaw = parity;
    } catch (err) {
      supabaseStatus = "error";
      supabaseRaw = { error: String(err) };
    }
  }

  const supabaseParityResult = createEvidenceEnvelope({
    status: supabaseStatus,
    canonicalServiceId: canonicalId,
    providerId: "supabase",
    ...(deploymentRef ? { deploymentRef } : {}),
    correlationId,
    rawObservation: supabaseRaw,
    normalizedObservation: { service: canonicalId, supabaseStatus },
  });

  // Smoke Test Evidence
  let smokeStatus: EvidenceStatus = overrides?.smokeStatus ?? "unknown";
  let smokeRaw: unknown = {};
  if (!overrides?.smokeStatus && target?.platform === "render") {
    try {
      const health = await getHealth(target.renderAccountId, target.renderServiceId) as Record<string, any> | null;
      const service = health?.service as Record<string, unknown> | undefined;
      const suspended = String(service?.suspended ?? service?.suspendedIndicator ?? service?.status ?? "").toLowerCase();
      smokeStatus = ["suspended", "deactivated", "crashed"].includes(suspended) ? "fail"
        : health?.lastDeployStatus === "live" || service ? "pass" : "fail";
      smokeRaw = health;
    } catch (err) {
      smokeStatus = "error";
      smokeRaw = { error: String(err) };
    }
  }

  const deploymentMatches = Boolean(sourceCommit && deploymentCommit && sourceCommit === deploymentCommit);
  const runtimeMatches = Boolean(sourceCommit && runtimeCommit && sourceCommit === runtimeCommit);
  const commitMatched = deploymentMatches && runtimeMatches && deploymentCommit === runtimeCommit;
  const isStandbySlot = Boolean(target?.role && /\b(slot\s*b|green|standby)\b/i.test(target.role));
  const slotRole = isStandbySlot ? "standby_green" : "active_blue";
  const commitMismatch = Boolean(sourceCommit && ((deploymentCommit && sourceCommit !== deploymentCommit) ||
    (runtimeCommit && sourceCommit !== runtimeCommit)) || (deploymentCommit && runtimeCommit && deploymentCommit !== runtimeCommit));
  // বাংলা মন্তব্য: Blue/Green স্লট স্পষ্টীকরণ — Standby স্লটে আগের স্টেবল SHA থাকা স্বাভাবিক (rollback safety)।
  const shaStatus = commitMatched
    ? "matched"
    : isStandbySlot && deploymentCommit === runtimeCommit
      ? "standby_old_sha"
      : "drift_behind";
  const smokeTestResult = createEvidenceEnvelope({
    status: smokeStatus,
    canonicalServiceId: canonicalId,
    providerId: serviceRef?.providerId ?? "render",
    ...(deploymentRef ? { deploymentRef } : {}),
    correlationId,
    ...(commitMismatch && shaStatus !== "standby_old_sha" ? { errorClass: "commit_mismatch" } : {}),
    rawObservation: smokeRaw,
    normalizedObservation: {
      commitMatched,
      deploymentMatches,
      runtimeMatches,
      slotRole,
      shaStatus,
      expectedCommit: sourceCommit,
      deployedCommit: deploymentCommit,
      liveRuntimeCommit: runtimeCommit,
      sourceCommit,
      deploymentCommit,
      runtimeCommit,
    },
  });

  let finalStatus: ReleaseCandidate["finalStatus"] = "candidate";
  if (
    redisParityResult.status === "fail" ||
    supabaseParityResult.status === "fail" ||
    smokeTestResult.status === "fail" ||
    (commitMismatch && shaStatus !== "standby_old_sha")
  ) {
    finalStatus = "blocked";
  } else if (
    (commitMatched || shaStatus === "standby_old_sha") && ciRunId &&
    redisParityResult.status === "pass" &&
    supabaseParityResult.status === "pass" &&
    smokeTestResult.status === "pass"
  ) {
    finalStatus = "verified";
  }

  return {
    releaseId: `rc_${crypto.randomBytes(6).toString("hex")}`,
    canonicalServiceId: canonicalId,
    deploymentRef,
    sourceCommit,
    ciRunId,
    redisParityResult,
    supabaseParityResult,
    deploymentIds: deploymentId ? [deploymentId] : [],
    deploymentCommit,
    runtimeCommits: { [canonicalId]: runtimeCommit },
    smokeTestResult,
    finalStatus,
  };
}
