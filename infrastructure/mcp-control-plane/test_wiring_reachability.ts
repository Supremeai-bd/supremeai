/**
 * #1613 — contract tests for the reachability-based wiring guard in
 * scripts/test-runner.ts. Hermetic: synthetic package scripts + workflow text.
 */
import assert from "node:assert/strict";
import { evaluateWiring, reachableScripts, workflowRoots } from "./scripts/test-runner.js";

const workflow = [
  "jobs:",
  "  tower:",
  "    steps:",
  "      - name: Tower tests",
  "        working-directory: infrastructure/mcp-control-plane",
  "        run: |",
  "          npm run build",
  "          npm run --silent test:access",
  "          NODE_OPTIONS=x npm run test:ci",
  "      - name: Other package",
  "        working-directory: infrastructure/edge-gateway",
  "        run: npm run test:edge-only",
].join("\n");

// 1. Only steps that run in this package contribute roots.
const roots = workflowRoots([workflow]);
assert.deepEqual([...roots].sort(), ["build", "test:access", "test:ci"]);

// 2. `npm run X` chains are followed transitively; unknown names are ignored.
const scripts: Record<string, string> = {
  "test:ci": "npm run test:unit && npm run test:extra",
  "test:unit": "tsx test_a.ts && npm run -s test:nested",
  "test:nested": "tsx test_b.ts",
  "test:extra": "tsx scripts/test-runner.ts test_c.ts SOME_ENV",
  "test:access": "tsx test_access.ts",
  "test:orphan": "tsx test_orphan.ts",
  "test:live": "tsx test_live.ts",
};
const reach = reachableScripts(scripts, new Set(["test:ci", "test:access", "build"]));
assert.deepEqual([...reach].sort(), ["test:access", "test:ci", "test:extra", "test:nested", "test:unit"]);

// 3. A file named only by an unreachable script fails; LIVE_ONLY passes with a note.
const files = ["test_a.ts", "test_b.ts", "test_c.ts", "test_access.ts", "test_orphan.ts", "test_live.ts", "test/x.ts"];
const result = evaluateWiring(scripts, files, new Set(["test:ci", "test:access"]), { "test:live": "needs live API" });
assert.deepEqual(result.errors, [
  "test_orphan.ts: only in script(s) CI never reaches: test:orphan",
  "test/x.ts: referenced by NO npm script",
]);
assert.deepEqual(result.liveOnlyFiles, ["test_live.ts (test:live)"]);

// 4. A stale LIVE_ONLY entry (script removed) is itself an error.
const stale = evaluateWiring(scripts, ["test_a.ts"], new Set(["test:ci"]), { "test:gone": "removed" });
assert.ok(stale.errors.some((e) => e.includes('LIVE_ONLY entry "test:gone"')));

// 5. Missing test:ci root is reported.
const noRoot = evaluateWiring({ "test:x": "tsx test_a.ts" }, ["test_a.ts"], new Set(["test:x"]), {});
assert.ok(noRoot.errors.some((e) => e.includes('root "test:ci"')));

console.log("wiring reachability guard contract tests passed (#1613)");
