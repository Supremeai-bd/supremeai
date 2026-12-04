/**
 * #116 — Test wiring runner + guard (poka-yoke against silent test rot).
 *
 * Problem: nine Tower test files were referenced by NO npm script and NO CI
 * job — they compiled but never executed anywhere, so the #2596 task-engine
 * contract suite (lease locks, duplicate-claim rejection, heartbeat expiry)
 * never ran in CI.
 *
 * Two modes:
 *
 * 1. Runner (default):
 *      tsx scripts/test-runner.ts <test-file> [REQUIRED_ENV_VAR ...]
 *    Runs the given test file via tsx. When any REQUIRED_ENV_VAR is absent
 *    from the environment the suite is SKIPPED with exit 0 and a documented
 *    reason (per #116: "wire with a documented env-skip" — never silently
 *    dead). Any test file wired without required vars runs unconditionally.
 *
 * 2. Wiring guard (reachability-based since #1613):
 *      tsx scripts/test-runner.ts --guard
 *    Asserts every `test_*.ts` file at the package root and every `.ts` file
 *    under `test/` is referenced by an npm script that CI actually REACHES.
 *    Roots = `test:ci` plus every `npm run <script>` in a workflow step that
 *    runs in infrastructure/mcp-control-plane; from there `npm run X` chains
 *    are followed. A file referenced only by an unreachable script fails —
 *    unless that script is in LIVE_ONLY with an honest reason.
 *    Before #1613 the guard only checked "named by SOME script": it printed
 *    "all 118 test files referenced" while CI ran 6 scripts, and red/stale
 *    tests piled up unseen (#1596).
 *
 * No external dependencies; Node/Bun compatible.
 */

import { spawnSync } from "node:child_process";
import { readFileSync, readdirSync, existsSync } from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const PKG_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function runTest(file: string, requiredEnv: string[]): number {
  const missing = requiredEnv.filter((name) => {
    const value = process.env[name];
    return value === undefined || value === "";
  });
  if (missing.length > 0) {
    console.log(
      `⏭️  SKIP ${file}: missing required env [${missing.join(", ")}] ` +
        `(documented env-skip per #116 — wire target for #98 offline-mode work)`
    );
    return 0;
  }
  console.log(`▶️  RUN ${file}${requiredEnv.length ? ` (env: ${requiredEnv.join(",")})` : ""}`);
  const result = spawnSync("tsx", [file], { stdio: "inherit", cwd: PKG_ROOT, shell: true });
  if (result.error) {
    console.error(`❌ failed to spawn tsx for ${file}: ${String(result.error)}`);
    return 1;
  }
  return result.status ?? 1;
}

function collectTestFiles(): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(PKG_ROOT)) {
    if (/^test_.*\.ts$/.test(entry)) files.push(entry);
  }
  const testDir = path.join(PKG_ROOT, "test");
  if (existsSync(testDir)) {
    for (const entry of readdirSync(testDir)) {
      if (entry.endsWith(".ts")) files.push(path.join("test", entry));
    }
  }
  return files.sort();
}

/**
 * #1613: scripts that legitimately need live services and therefore are NOT
 * reachable from the hermetic CI chain. Every entry needs a reason. A test
 * file referenced only by these scripts passes the guard; any other
 * unreachable test file fails.
 */
export const LIVE_ONLY: Readonly<Record<string, string>> = {
  "test:smoke": "live GitHub API via test_adapters.ts (needs real tokens; not hermetic)",
  "test:bridge-freshness": "live GitHub API (reads real bridge branches/PRs)",
  "test:integration": "needs a running Tower at MCP_URL (env-gated live integration)",
};

const CI_ROOT = "test:ci";
const PKG_DIR_REL = "infrastructure/mcp-control-plane";
const NPM_RUN_RE = /\bnpm\s+run(?:\s+(?:--silent|-s))?\s+([A-Za-z0-9:._-]+)/g;

function npmRunTargets(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(NPM_RUN_RE)) out.push(m[1]);
  // `npm test` / `npm t` is shorthand for the `test` script.
  if (/\bnpm\s+(?:test|t)\b/.test(text)) out.push("test");
  return out;
}

/**
 * Workflow roots: `npm run X` inside a step whose block mentions this package
 * directory (working-directory, cd or --prefix). Plain text scan, no YAML
 * dependency: a step block runs from its `- ` line to the next line at the
 * same or lower indent.
 */
export function workflowRoots(workflowTexts: string[]): Set<string> {
  const roots = new Set<string>();
  for (const text of workflowTexts) {
    const lines = text.split(/\r?\n/);
    for (let i = 0; i < lines.length; i++) {
      const start = /^(\s*)- /.exec(lines[i]);
      if (!start) continue;
      const indent = start[1].length;
      let j = i + 1;
      while (j < lines.length) {
        const line = lines[j];
        if (line.trim() !== "") {
          const ind = line.length - line.trimStart().length;
          if (ind < indent || (ind === indent && line.trimStart().startsWith("- "))) break;
        }
        j++;
      }
      const block = lines.slice(i, j).join("\n");
      if (block.includes(PKG_DIR_REL)) {
        for (const name of npmRunTargets(block)) roots.add(name);
      }
    }
  }
  return roots;
}

/** Follow `npm run X` chains from the roots through package.json scripts. */
export function reachableScripts(scripts: Record<string, string>, roots: Iterable<string>): Set<string> {
  const seen = new Set<string>();
  const queue = [...roots].filter((name) => name in scripts);
  while (queue.length > 0) {
    const name = queue.pop() as string;
    if (seen.has(name)) continue;
    seen.add(name);
    for (const next of npmRunTargets(scripts[name])) {
      if (next in scripts && !seen.has(next)) queue.push(next);
    }
  }
  return seen;
}

function readWorkflows(): string[] | null {
  const dir = path.resolve(PKG_ROOT, "..", "..", ".github", "workflows");
  if (!existsSync(dir)) return null;
  return readdirSync(dir)
    .filter((f) => f.endsWith(".yml") || f.endsWith(".yaml"))
    .sort()
    .map((f) => readFileSync(path.join(dir, f), "utf-8"));
}

export function evaluateWiring(
  scripts: Record<string, string>,
  testFiles: string[],
  roots: Set<string>,
  liveOnly: Readonly<Record<string, string>> = LIVE_ONLY,
): { errors: string[]; reachable: Set<string>; liveOnlyFiles: string[] } {
  const errors: string[] = [];
  for (const name of Object.keys(liveOnly)) {
    if (!(name in scripts)) errors.push(`LIVE_ONLY entry "${name}" is not an npm script (stale allowlist)`);
  }
  if (!roots.has(CI_ROOT) || !(CI_ROOT in scripts)) {
    errors.push(`root "${CI_ROOT}" missing from package.json scripts`);
  }
  const reachable = reachableScripts(scripts, roots);
  const liveOnlyFiles: string[] = [];
  for (const file of testFiles) {
    const base = path.basename(file);
    const refs = Object.keys(scripts).filter((name) => scripts[name].includes(base));
    if (refs.some((name) => reachable.has(name))) continue;
    if (refs.length > 0 && refs.every((name) => name in liveOnly)) {
      liveOnlyFiles.push(`${file} (${refs.join(", ")})`);
      continue;
    }
    errors.push(
      refs.length === 0
        ? `${file}: referenced by NO npm script`
        : `${file}: only in script(s) CI never reaches: ${refs.join(", ")}`,
    );
  }
  return { errors, reachable, liveOnlyFiles };
}

function guard(): number {
  const pkg = JSON.parse(readFileSync(path.join(PKG_ROOT, "package.json"), "utf-8")) as {
    scripts?: Record<string, string>;
  };
  const scripts = pkg.scripts ?? {};
  const workflows = readWorkflows();
  const roots = new Set<string>([CI_ROOT]);
  if (workflows === null) {
    console.log(`ℹ️  wiring guard: .github/workflows not found — roots = {${CI_ROOT}} only`);
  } else {
    for (const name of workflowRoots(workflows)) roots.add(name);
  }
  const files = collectTestFiles();
  const { errors, reachable, liveOnlyFiles } = evaluateWiring(scripts, files, roots);
  if (errors.length > 0) {
    console.error(`❌ wiring guard: ${errors.length} problem(s) (#1613 reachability):`);
    for (const err of errors) console.error(`   - ${err}`);
    console.error(
      `Wire each test into a script reachable from ${CI_ROOT} (e.g. test:unit / test:hermetic-extra), ` +
        `or add the script to LIVE_ONLY in scripts/test-runner.ts with a reason.`,
    );
    return 1;
  }
  console.log(
    `✅ wiring guard: ${files.length - liveOnlyFiles.length}/${files.length} test file(s) reachable from CI ` +
      `(roots: ${[...roots].sort().join(", ")}; ${reachable.size} scripts reachable)`,
  );
  for (const entry of liveOnlyFiles) console.log(`   ⏭️  LIVE_ONLY: ${entry}`);
  return 0;
}

function main(): number {
  const args = process.argv.slice(2);
  if (args[0] === "--guard") return guard();
  const file = args[0];
  if (!file || !file.endsWith(".ts")) {
    console.error("usage: tsx scripts/test-runner.ts <test-file.ts> [REQUIRED_ENV_VAR ...] | --guard");
    return 2;
  }
  return runTest(file, args.slice(1));
}

// Run only as a CLI so the helpers stay importable from tests.
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main());
}
