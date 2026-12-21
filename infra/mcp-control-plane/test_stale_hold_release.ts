import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { staleHoldEvent, STALE_HOLD_INTERVAL_MS, HOLD_LABEL } from "./src/lib/stale_hold_release.js";
import type { NormalizedEvent } from "./src/events/normalizer.js";

const event = (type: string, payload: Record<string, unknown>): NormalizedEvent => ({
  source: "github", type, severity: "INFO", message: "offline", timestamp: "2026-12-04T00:00:00Z",
  payload: { repository: { full_name: "Supremeai-bd/supremeai" }, ...payload },
});
assert.equal(HOLD_LABEL, "hold:needs-fix");
assert.ok(STALE_HOLD_INTERVAL_MS <= 30 * 60_000, "safety tick must beat the old 6h cron by far");
// Wakes: a new head, a fresh hold, a review, or CI finishing.
assert.ok(staleHoldEvent(event("pull_request", { action: "synchronize" })));
assert.ok(staleHoldEvent(event("pull_request", { action: "reopened" })));
assert.ok(staleHoldEvent(event("pull_request", { action: "labeled", label: { name: "hold:needs-fix" } })));
assert.ok(staleHoldEvent(event("pull_request_review", { action: "submitted" })));
assert.ok(staleHoldEvent(event("check_suite", { action: "completed" })));
assert.ok(staleHoldEvent(event("workflow_run", { action: "completed" })));
// Noise must not wake it.
assert.ok(!staleHoldEvent(event("pull_request", { action: "labeled", label: { name: "area:ci" } })));
assert.ok(!staleHoldEvent(event("pull_request", { action: "unlabeled", label: { name: "hold:needs-fix" } })));
assert.ok(!staleHoldEvent(event("workflow_run", { action: "requested" })));
assert.ok(!staleHoldEvent(event("issues", { action: "opened" })));
assert.ok(!staleHoldEvent(event("pull_request", { action: "synchronize", repository: { full_name: "other/repo" } })));
assert.ok(!staleHoldEvent({ ...event("pull_request", { action: "synchronize" }), source: "system" }));

const runtime = readFileSync(new URL("./src/lib/stale_hold_release.ts", import.meta.url), "utf8");
assert.ok(runtime.includes('new URL("../../sidecars/release_stale_holds.py"'));
assert.ok(runtime.includes("setInterval(wakeStaleHoldRelease, STALE_HOLD_INTERVAL_MS)"));
assert.ok(runtime.includes("createLifecycleCoordinator("), "must reuse the serializing coordinator");
assert.ok(!runtime.includes("workflow_dispatch"), "release must not dispatch Actions");
assert.ok(!/execute\("python3", \[[^\]]*token/i.test(runtime), "token must never be passed in argv");
assert.ok(existsSync(new URL("./sidecars/release_stale_holds.py", import.meta.url)));
const sidecar = readFileSync(new URL("./sidecars/release_stale_holds.py", import.meta.url), "utf8");
assert.ok(!sidecar.includes("subprocess"), "Tower image has no gh binary");
const index = readFileSync(new URL("./src/index.ts", import.meta.url), "utf8");
assert.ok(index.includes("startStaleHoldWatchdog();"));
assert.ok(!existsSync(new URL("../../.github/workflows/stale-hold-release.yml", import.meta.url)), "the 6h cron is retired");
console.log("PASS — Tower stale-hold wake filter, coordinator reuse, sidecar and boot wiring contracts");
