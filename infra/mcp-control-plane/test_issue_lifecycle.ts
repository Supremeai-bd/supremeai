import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { createLifecycleCoordinator, lifecycleEvent, LIFECYCLE_INTERVAL_MS } from "./src/lib/issue_lifecycle.js";
import type { NormalizedEvent } from "./src/events/normalizer.js";

const event = (type: string, payload: Record<string, unknown>): NormalizedEvent => ({
  source: "github", type, severity: "INFO", message: "offline", timestamp: "2026-12-02T00:00:00Z",
  payload: { repository: { full_name: "Supremeai-bd/supremeai" }, ...payload },
});
assert.equal(LIFECYCLE_INTERVAL_MS, 60_000);
for (const type of ["issues", "pull_request", "issue_comment"]) {
  assert.ok(lifecycleEvent(event(type, { action: "opened" })));
}
assert.ok(lifecycleEvent(event("issues", { action: "labeled", label: { name: "status:claimed" } })));
assert.ok(!lifecycleEvent(event("issues", { action: "labeled", label: { name: "area:ci" } })));
assert.ok(!lifecycleEvent(event("workflow_run", {})));
assert.ok(!lifecycleEvent(event("issues", { repository: { full_name: "other/repo" } })));
assert.ok(!lifecycleEvent(event("issue_comment", { issue: { pull_request: {} } })));
assert.ok(!lifecycleEvent(event("issue_comment", { comment: { body: "<!-- cross-repo-local -->" } })));
assert.ok(!lifecycleEvent(event("issue_comment", { comment: { body: "<!-- cross-repo-comment:src=x -->" } })));
assert.ok(lifecycleEvent(event("pull_request", { repository: { full_name: "Supremeai-bd/supremeai-public" } })));

let finish!: () => void;
let active = 0, maximumActive = 0, runs = 0;
const coordinator = createLifecycleCoordinator(async () => {
  active++; runs++; maximumActive = Math.max(maximumActive, active);
  if (runs === 1) await new Promise<void>((resolve) => { finish = resolve; });
  active--;
});
const first = coordinator.wake();
const second = coordinator.wake();
const third = coordinator.wake();
assert.equal(first, second);
assert.equal(second, third);
finish();
await first;
assert.equal(maximumActive, 1, "concurrent tool/webhook/timer wakes must serialize");
assert.equal(runs, 2, "event bursts coalesce into one follow-up pass");
assert.equal(coordinator.status.running, false);
assert.ok(coordinator.status.completedAt);

let attempts = 0;
const logs: string[] = [];
const recovery = createLifecycleCoordinator(async () => {
  if (++attempts === 1) throw new Error("injected outage");
}, (text) => logs.push(text));
await recovery.wake();
assert.ok(recovery.status.failedAt);
assert.equal(recovery.status.completedAt, null, "failure must not stamp a success");
await recovery.wake();
assert.equal(attempts, 2);
assert.ok(recovery.status.completedAt);
assert.equal(logs.length, 1);

const index = readFileSync(new URL("./src/index.ts", import.meta.url), "utf8");
assert.ok(index.includes("startIssueLifecycleWatchdog();"));
const runtime = readFileSync(new URL("./src/lib/issue_lifecycle.ts", import.meta.url), "utf8");
assert.ok(runtime.includes("setInterval(wakeIssueLifecycle, LIFECYCLE_INTERVAL_MS)"));
assert.ok(runtime.includes('new URL("../../sidecars/issue_lifecycle.py"'));
assert.ok(existsSync(new URL("./sidecars/issue_lifecycle.py", import.meta.url)));
const docker = readFileSync(new URL("./Dockerfile", import.meta.url), "utf8");
assert.ok(docker.includes("COPY sidecars ./sidecars"));
assert.ok(docker.includes("python3"));
assert.ok(!runtime.includes("workflow_dispatch"), "expiry must not dispatch Actions");
// bridge.tools.ts retired in #1908 — the two remaining tool modules still wake the watchdog.
for (const file of ["github.tools.ts", "integrations.tools.ts"]) {
  assert.ok(readFileSync(new URL(`./src/tools/${file}`, import.meta.url), "utf8").includes("wakeIssueLifecycle();"));
}
console.log("PASS — Tower lifecycle event, serialization, outage/recovery, boot and container wiring contracts");
