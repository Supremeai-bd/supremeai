/**
 * Supreme Teleport Phase 1 — Gate T-1 contract tests
 * (SUPREME_TELEPORT plan; issues #581/#1544)
 *
 * Run: npm run test:teleport   (wired into test:unit)
 *
 * চুক্তি: fail-closed dispatch (missing/unknown target), register → heartbeat →
 * dispatch → list → report handshake, honest terminal states (double-report
 * rejected), presence online/stale window, bounded queue eviction,
 * urgent-before-normal ordering।
 */
import assert from "node:assert/strict";

import { defaultClientScopes, registerClient } from "./src/policy/client-registry.js";
import {
  DISPATCH_QUEUE_CAP,
  TELEPORT_ONLINE_WINDOW_MS,
  forcePresenceLastSeen,
  getPresence,
  listPresence,
  resetDispatchQueue,
} from "./src/tasks/dispatch_queue.js";
import {
  handleClientHeartbeat,
  handleDeviceStatus,
  handleTaskDispatch,
  handleTaskList,
  handleTaskReport,
} from "./src/tools/teleport.tools.js";

resetDispatchQueue();

// ── Handshake prerequisite: a registered target client (client.register) ──
const registered = registerClient(
  "Teleport Sidecar",
  "agent",
  defaultClientScopes("agent"),
  undefined,
  "custom",
  "stdio",
  "tenant_default",
  "antigravity_local"
);
const clientId = registered.client.id;

// ── Gate T-1: fail-closed dispatch ─────────────────────────────────────────
const missingTarget = handleTaskDispatch({
  target: "   ",
  prompt: "run tests",
  priority: "normal",
  origin: "telegram",
});
assert.equal(missingTarget.ok, false, "dispatch without target must fail closed");
assert.match(
  missingTarget.ok === false ? missingTarget.error : "",
  /target \(client_id\) is required/
);

const unknownTarget = handleTaskDispatch({
  target: "never_registered_device",
  prompt: "run tests",
  priority: "normal",
  origin: "dashboard",
});
assert.equal(unknownTarget.ok, false, "dispatch to unknown client must fail closed");
assert.match(
  unknownTarget.ok === false ? unknownTarget.error : "",
  /unknown target 'never_registered_device'/
);

const emptyPrompt = handleTaskDispatch({
  target: clientId,
  prompt: "   ",
  priority: "normal",
  origin: "api",
});
assert.equal(emptyPrompt.ok, false, "empty prompt must fail closed");

// ── Happy path: dispatch → list (urgent first) ─────────────────────────────
const normal = handleTaskDispatch({
  target: clientId,
  prompt: "summarize the repo",
  priority: "normal",
  origin: "telegram",
});
assert.equal(normal.ok, true, "dispatch to registered client succeeds");
const normalTask = normal.ok ? (normal.data as { id: string; state: string; target: string }) : null;
assert.ok(normalTask?.id.startsWith("DSP-"));
assert.equal(normalTask?.state, "queued");
assert.equal(normalTask?.target, clientId);

const urgent = handleTaskDispatch({
  target: "all",
  prompt: "abort the runaway build NOW",
  priority: "urgent",
  origin: "dashboard",
});
assert.equal(urgent.ok, true, "target 'all' is allowed");
const urgentTask = urgent.ok ? (urgent.data as { id: string; priority: string }) : null;
assert.equal(urgentTask?.priority, "urgent");

const listed = handleTaskList({ target: clientId });
assert.equal(listed.ok, true);
const listedData = listed.ok
  ? (listed.data as { count: number; tasks: { id: string; priority: string }[] })
  : null;
assert.equal(listedData?.count, 1, "list filters by target");
assert.equal(listedData?.tasks[0]?.id, normalTask?.id);

const allListed = handleTaskList({});
assert.equal(allListed.ok, true);
const allData = allListed.ok ? (allListed.data as { count: number; tasks: { priority: string }[] }) : null;
assert.equal(allData?.count, 2, "list without filter sees every task");
assert.equal(allData?.tasks[0]?.priority, "urgent", "urgent tasks surface first");

// ── Honest terminal states via task_report ─────────────────────────────────
const reported = handleTaskReport({
  taskId: normalTask!.id,
  status: "succeeded",
  output: "done — 0 regressions",
});
assert.equal(reported.ok, true);
const reportedTask = reported.ok ? (reported.data as { state: string; result?: string }) : null;
assert.equal(reportedTask?.state, "succeeded");
assert.equal(reportedTask?.result, "done — 0 regressions");

const doubleReport = handleTaskReport({
  taskId: normalTask!.id,
  status: "failed",
  output: "rewrite attempt",
});
assert.equal(doubleReport.ok, false, "double-report of a terminal task is rejected");
assert.match(doubleReport.ok === false ? doubleReport.error : "", /already terminal/);

const unknownReport = handleTaskReport({ taskId: "DSP-doesnot", status: "succeeded" });
assert.equal(unknownReport.ok, false, "unknown task report fails closed");

const failedReport = handleTaskReport({
  taskId: urgentTask!.id,
  status: "failed",
  output: "connection refused by sidecar",
});
assert.equal(failedReport.ok, true);
const failedTask = failedReport.ok ? (failedReport.data as { state: string; result?: string }) : null;
assert.equal(failedTask?.state, "failed");
assert.equal(failedTask?.result, "connection refused by sidecar");

// State filter view
const queuedOnly = handleTaskList({ state: "queued" });
assert.equal(queuedOnly.ok, true);
assert.equal(
  queuedOnly.ok ? (queuedOnly.data as { count: number }).count : -1,
  0,
  "no task remains queued after both reports"
);

// ── Heartbeat + presence (Gate T-1: register → heartbeat) ──────────────────
const badHb = handleClientHeartbeat({ clientId: "ghost_device" });
assert.equal(badHb.ok, false, "heartbeat for unknown client fails closed");
assert.match(badHb.ok === false ? badHb.error : "", /register before heartbeat/);

const hb = handleClientHeartbeat({ clientId });
assert.equal(hb.ok, true, "registered client heartbeat succeeds");
const hbData = hb.ok ? (hb.data as { clientId: string; online: boolean; lastSeenAt: string }) : null;
assert.equal(hbData?.clientId, clientId);
assert.equal(hbData?.online, true);

const present = getPresence(clientId);
assert.equal(present?.online, true);

// Stale window: backdate beyond the 90s online window → offline, record kept.
forcePresenceLastSeen(
  clientId,
  new Date(Date.now() - TELEPORT_ONLINE_WINDOW_MS - 1_000).toISOString()
);
const stale = getPresence(clientId);
assert.equal(stale?.online, false, "presence older than the window is stale");

const devices = handleDeviceStatus();
assert.equal(devices.ok, true);
const deviceList = devices.ok ? (devices.data as { devices: { clientId: string; online: boolean }[] }).devices : [];
assert.ok(deviceList.some((d) => d.clientId === clientId && d.online === false));
assert.equal(listPresence().length, 1, "presence is registry-truth — no mock devices");

// ── Bounded queue: FIFO eviction at the cap ────────────────────────────────
resetDispatchQueue();
for (let i = 0; i < DISPATCH_QUEUE_CAP + 5; i++) {
  const r = handleTaskDispatch({
    target: clientId,
    prompt: `filler ${i}`,
    priority: "normal",
    origin: "api",
  });
  assert.equal(r.ok, true);
}
const capped = handleTaskList({});
assert.equal(capped.ok, true);
assert.equal(
  capped.ok ? (capped.data as { count: number }).count : -1,
  DISPATCH_QUEUE_CAP,
  `queue never exceeds the cap (${DISPATCH_QUEUE_CAP})`
);

// ── Tenant scoping ─────────────────────────────────────────────────────────
resetDispatchQueue();
handleTaskDispatch({
  target: clientId,
  prompt: "tenant A work",
  priority: "normal",
  origin: "api",
  tenantId: "tenant_a",
});
handleTaskDispatch({
  target: clientId,
  prompt: "tenant B work",
  priority: "normal",
  origin: "api",
  tenantId: "tenant_b",
});
const tenantA = handleTaskList({ tenantId: "tenant_a" });
assert.equal(tenantA.ok ? (tenantA.data as { count: number }).count : -1, 1);

console.log("teleport dispatch (Gate T-1) contract tests passed");
