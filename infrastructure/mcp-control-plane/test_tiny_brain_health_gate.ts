/**
 * F5 (Refs #2544 → #2514 F5/G5 → #4) — loud Tiny Brain health gate.
 *
 * Static source-scan (deploy-independent), following the test_health_hollow_guard
 * / test_annotations_floor precedent: assert the CODE SHAPES that make a
 * silently-disconnected Brain consumer impossible to miss —
 *   1. /health main payload exposes `tinyBrain: { configured }` reading
 *      TINY_BRAIN_URL (additive key; aggregate status untouched);
 *   2. the boot listener warns (console.warn) when TINY_BRAIN_URL is unset;
 *   3. the client-facing DISABLED payload + reason stay intact (callers
 *      already saw the reason; F5 adds the OPERATOR-facing signal).
 *
 * Comments are stripped before every assertion so prose can never satisfy
 * (or defeat) a code-shape check.
 *
 * Run: tsx test_tiny_brain_health_gate.ts  (wired as `test:tiny-brain-health-gate`)
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = dirname(fileURLToPath(import.meta.url));
const HEALTH_SRC = join(ROOT, "src", "http", "health_routes.ts");
const SERVER_SRC = join(ROOT, "src", "http_server.ts");
const TOOLS_SRC = join(ROOT, "src", "tools", "tiny_brain.tools.ts");

let failed = false;
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) {
    console.log(`[tiny-brain-health-gate] ok — ${name}`);
  } else {
    failed = true;
    console.error(`[tiny-brain-health-gate] FAIL — ${name}${detail ? ` (${detail})` : ""}`);
  }
}

/** Strip line/block comments AND keep string literals intact (URLs contain `//`),
 *  copied from test_health_hollow_guard so prose cannot satisfy assertions. */
function stripComments(s: string): string {
  let out = "";
  let i = 0;
  while (i < s.length) {
    if (s.startsWith("//", i)) {
      while (i < s.length && s[i] !== "\n") i++;
    } else if (s.startsWith("/*", i)) {
      const close = s.indexOf("*/", i + 2);
      i = close === -1 ? s.length : close + 2;
    } else if (s.startsWith('"', i) || s.startsWith("'", i) || s.startsWith("`", i)) {
      const q = s[i];
      out += s[i++];
      while (i < s.length && s[i] !== q) {
        if (s[i] === "\\") out += s[i++];
        out += s[i++] ?? "";
      }
      if (i < s.length) out += s[i++];
    } else {
      out += s[i++];
    }
  }
  return out;
}

const health = stripComments(readFileSync(HEALTH_SRC, "utf8"));
const server = stripComments(readFileSync(SERVER_SRC, "utf8"));
const tools = stripComments(readFileSync(TOOLS_SRC, "utf8"));

// ── 1. /health metric: additive tinyBrain.configured key ─────────────────────
check(
  "main /health payload exposes tinyBrain.configured",
  /tinyBrain:\s*\{\s*configured:/.test(health),
  "expected `tinyBrain: { configured: ... }` in the withTimestamp payload",
);
check(
  "tinyBrain.configured reads TINY_BRAIN_URL (not a constant)",
  /tinyBrain:\s*\{\s*configured:.*TINY_BRAIN_URL/.test(health.replace(/\n/g, " ")),
  "configured must derive from process.env.TINY_BRAIN_URL at request time",
);

// ── 2. Boot warning: loud operator signal when unset ─────────────────────────
const listenIdx = server.indexOf("httpServer.listen");
check("httpServer.listen boot callback present", listenIdx !== -1);
const bootRegion = listenIdx === -1 ? "" : server.slice(listenIdx, listenIdx + 1500);
check(
  "boot listener warns via console.warn for unset TINY_BRAIN_URL",
  /console\.warn\(/.test(bootRegion) && /TINY_BRAIN_URL/.test(bootRegion),
  "listen callback must console.warn mentioning TINY_BRAIN_URL",
);
check(
  "boot warning fires only when UNSET (guard present)",
  /!\s*\(\s*process\.env\.TINY_BRAIN_URL/.test(bootRegion) || /if\s*\(\s*!\s*process\.env\.TINY_BRAIN_URL/.test(bootRegion),
  "warning must be gated on TINY_BRAIN_URL being unset",
);

// ── 3. Client-facing DISABLED payload stays intact ───────────────────────────
check(
  "DISABLED_TINY_BRAIN payload + reason still present for callers",
  /DISABLED_TINY_BRAIN\s*=/.test(tools) && /TINY_BRAIN_URL is not configured/.test(tools),
);

if (failed) {
  process.exit(1);
}
console.log("tiny brain health gate: all assertions passed");
