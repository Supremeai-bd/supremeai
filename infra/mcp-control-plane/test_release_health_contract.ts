import assert from "node:assert/strict";
import type { IncomingMessage, ServerResponse } from "node:http";
import { verifyReleaseCandidate, selectReleaseWorkflowRun, type ReleaseVerifyDependencies } from "./src/diagnostics/release_verifier.js";
import { HealthCache, globalHealthCache, isImpairedHealthStatus, type HealthSnapshot } from "./src/health/snapshot.js";
import { handleHealthLiveRoutes, handleHealthOpsRoutes } from "./src/http/health_routes.js";
import type { RouteContext } from "./src/http/common.js";

const source = "a".repeat(40);
const stale = "b".repeat(40);
const branch = "main";
const repo = "Supremeai-bd/supremeai";

function dependencies(overrides: Partial<ReleaseVerifyDependencies> = {}): ReleaseVerifyDependencies {
  return {
    getRepositoryHead: async (targetRepo, targetBranch) => {
      assert.equal(targetRepo, repo);
      assert.equal(targetBranch, branch);
      return { repository: repo, branch, sha: source, url: `https://github.com/${repo}` };
    },
    getWorkflowRuns: async (targetRepo, limit, filters) => {
      assert.equal(targetRepo, repo);
      assert.equal(limit, 20);
      assert.deepEqual(filters, { branch });
      return { workflow_runs: [
        { id: 1, head_sha: stale, head_branch: branch, conclusion: "success" },
        { id: 2, head_sha: source, head_branch: "other", conclusion: "success" },
        { id: 3, head_sha: source, head_branch: branch, conclusion: "failure" },
        { id: 4, head_sha: source, head_branch: branch, conclusion: "success" },
      ] };
    },
    getLatestDeploy: async () => ({ serviceId: "srv-api", id: "dep-1", status: "live", commitSha: source, createdAt: null, finishedAt: null }),
    getServiceHealth: async () => ({ service: { suspended: "not_suspended" }, lastDeployStatus: "live" }),
    readRuntimeRelease: async () => ({ commit: source }),
    probeServiceDependencies: async () => ({ service: "api", overallStatus: "pass", dependencies: [{ id: "redis", status: "pass" }], impactedDownstreamServices: [] }),
    probeSchemaParity: async () => ({ name: "schema_parity", status: "pass" }),
    ...overrides,
  };
}

const verified = await verifyReleaseCandidate("api", undefined, dependencies());
assert.equal(verified.sourceCommit, source);
assert.equal(verified.ciRunId, "4");
assert.equal(verified.deploymentCommit, source);
assert.deepEqual(verified.runtimeCommits, { api: source });
assert.equal(verified.finalStatus, "verified");

const mismatch = await verifyReleaseCandidate("api", undefined, dependencies({
  getLatestDeploy: async () => ({ serviceId: "srv-api", id: "dep-old", status: "live", commitSha: stale, createdAt: null, finishedAt: null }),
  readRuntimeRelease: async () => ({ commit: stale }),
}));
assert.equal(mismatch.finalStatus, "blocked");
assert.equal(mismatch.smokeTestResult.errorClass, "commit_mismatch");
assert.equal(mismatch.deploymentCommit, stale);
assert.deepEqual(mismatch.runtimeCommits, { api: stale });

const runtimeDrift = await verifyReleaseCandidate("api", undefined, dependencies({ readRuntimeRelease: async () => ({ commit: stale }) }));
assert.equal(runtimeDrift.finalStatus, "blocked");
assert.equal(runtimeDrift.deploymentCommit, source);
assert.equal(runtimeDrift.runtimeCommits.api, stale);

const noCi = await verifyReleaseCandidate("api", undefined, dependencies({ getWorkflowRuns: async () => ({ workflow_runs: [
  { id: 1, head_sha: stale, head_branch: branch, conclusion: "success" },
  { id: 2, head_sha: source, head_branch: "other", conclusion: "success" },
] }) }));
assert.equal(noCi.ciRunId, null);
assert.equal(noCi.finalStatus, "candidate");

const noRuntime = await verifyReleaseCandidate("api", undefined, dependencies({ readRuntimeRelease: async () => null }));
assert.equal(noRuntime.runtimeCommits.api, null);
assert.equal(noRuntime.finalStatus, "candidate");
const unknownParity = await verifyReleaseCandidate("api", undefined, dependencies({ probeSchemaParity: async () => ({ name: "schema_parity", status: "unknown" }) }));
assert.equal(unknownParity.finalStatus, "candidate");
const unknownDependencies = await verifyReleaseCandidate("api", undefined, dependencies({ probeServiceDependencies: async () => ({ service: "api", overallStatus: "unknown", dependencies: [], impactedDownstreamServices: [] }) }));
assert.equal(unknownDependencies.finalStatus, "candidate");

const suspended = await verifyReleaseCandidate("api", undefined, dependencies({ getServiceHealth: async () => ({ service: { suspended: "suspended" } }) }));
assert.equal(suspended.finalStatus, "blocked");
assert.equal(selectReleaseWorkflowRun({ workflow_runs: [{ id: 9, head_sha: source, head_branch: "other", conclusion: "success" }] }, source, branch).id, null);

function snapshot(provider: string, status: HealthSnapshot["status"]): HealthSnapshot {
  return { provider, status, lastCheckMs: Date.now(), checkedAt: new Date().toISOString(), latencyMs: 1, evidence: { kind: "provider_response", summary: "test" }, impactedServices: [], consecutiveFailures: 0 };
}

const cache = new HealthCache();
cache.setSnapshot(snapshot("render", "healthy"));
cache.setAccountSnapshot(snapshot("render-api", "degraded"));
assert.deepEqual(Object.keys(cache.getAllSnapshots()), ["render"]);
assert.deepEqual(Object.keys(cache.getAllAccountSnapshots()), ["render-api"]);
assert.deepEqual(Object.keys(cache.getDashboardSnapshots()), ["render", "render-api"]);
assert.equal(cache.getSnapshot("render-api")?.status, "degraded");
assert.equal(isImpairedHealthStatus("circuit_open"), true);
assert.equal(isImpairedHealthStatus("unknown"), false);
assert.equal(isImpairedHealthStatus("unconfigured"), false);
cache.clear();
assert.deepEqual(cache.getDashboardSnapshots(), {});

async function route(pathname: string, handler: typeof handleHealthLiveRoutes): Promise<Record<string, any>> {
  let body = "";
  const req = { method: "GET" } as IncomingMessage;
  const res = { writeHead: () => undefined, end: (value?: string) => { body = value ?? ""; } } as unknown as ServerResponse;
  const ctx = { req, res, url: pathname, pathname, role: undefined, client: null, healthWatchdogBootedAtMs: Date.now() } as unknown as RouteContext;
  assert.equal(await handler(ctx), true);
  return JSON.parse(body);
}

globalHealthCache.clear();
globalHealthCache.setSnapshot(snapshot("render", "healthy"));
globalHealthCache.setSnapshot(snapshot("kaggle", "circuit_open"));
globalHealthCache.setSnapshot(snapshot("stripe", "unknown"));
globalHealthCache.setAccountSnapshot(snapshot("render-api", "healthy"));
const root = await route("/health", handleHealthLiveRoutes);
assert.equal(root.scope, "provider");
assert.deepEqual(root.services, { healthy: 1, degraded: 1, unknown: 1, unconfigured: 0, total: 3 });
assert.equal(root.status, "degraded");
const summary = await route("/health/summary", handleHealthOpsRoutes);
assert.equal(summary.scope, "provider");
assert.equal(summary.serviceCount, 3);
assert.equal(summary.unhealthyCount, 1);
assert.equal(summary.services.some((service: { provider: string }) => service.provider === "render-api"), false);
globalHealthCache.clear();

console.log("release and health scope contracts passed");
