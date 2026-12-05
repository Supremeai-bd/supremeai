/**
 * Golden-file tests for the bridge-lane unified-diff applier's
 * EOF / trailing-newline semantics (#539 defect-class guard).
 *
 * Background: the "\ No newline at end of file" marker is the most
 * error-prone area of the applier. A one-sided marker was previously
 * mis-attributed to BOTH sides, silently dropping or adding the final
 * newline, and a last hunk that did not reach EOF unconditionally
 * appended "\n". Each case below pins the EXACT expected output
 * (golden), so any future drift in newline handling fails loudly.
 *
 * Offline, pure, zero-dep (house style: node:assert + plain script).
 * Run: tsx scripts/test-runner.ts test_unified_diff_eof.ts
 */

import assert from "node:assert/strict";
import { applyUnifiedDiff, parseUnifiedDiff } from "./src/lib/unified_diff.js";

interface GoldenCase {
  name: string;
  base: string;
  diff: string;
  expected: string;
}

const h = (body: string[]) => ["--- a/file.txt", "+++ b/file.txt", "@@ -1,3 +1,3 @@", ...body].join("\n");

const GOLDEN: GoldenCase[] = [
  {
    // বাংলা: transport metadata CRLF হলেও hunk bytes কখনো normalize নয়।
    name: "CRLF git metadata and SQL hunk preserve exact bytes",
    base: "-- old\r\nkeep\r\n",
    diff: ["diff --git a/f b/f\r", "index 123abcd..456abcd 100644\r", "--- a/f\r", "+++ b/f\r", "@@ -1,2 +1,2 @@\r", "--- old\r", "+-- new\r", " keep\r", ""].join("\n"),
    expected: "-- new\r\nkeep\r\n",
  },

  {
    // বাংলা (#1190): সাধারণ git diff-এর metadata হাতে strip করতে হবে না।
    name: "standard git diff index header accepted",
    base: "before\n",
    diff: ["diff --git a/f b/f", "index 123abcd..456abcd 100644", "--- a/f", "+++ b/f", "@@ -1 +1 @@", "-before", "+after", ""].join("\n"),
    expected: "after\n",
  },
  {
    // বাংলা: deletion-এর '-' + SQL '-- ' কখনো নতুন file header নয়।
    name: "SQL comment and header-looking additions remain hunk data",
    base: "-- old comment\nkeep\n",
    diff: ["--- a/f", "+++ b/f", "@@ -1,2 +1,3 @@", "--- old comment", "+-- new comment", "+++ heading", " keep", ""].join("\n"),
    expected: "-- new comment\n++ heading\nkeep\n",
  },
  {
    name: "index metadata without file mode accepted",
    base: "before\n",
    diff: ["diff --git a/f b/f", "index 123abcd..456abcd", "--- a/f", "+++ b/f", "@@ -1 +1 @@", "-before", "+after"].join("\n"),
    expected: "after\n",
  },

  {
    // Diff ADDS a trailing newline: marker after the last "-" line only.
    name: "adds trailing newline at EOF",
    base: "line1\nline2\nline3",
    diff: h([" line1", " line2", "-line3", "\\ No newline at end of file", "+line3"]),
    expected: "line1\nline2\nline3\n",
  },
  {
    // Diff REMOVES the trailing newline: marker after the last "+" line only.
    name: "removes trailing newline at EOF",
    base: "line1\nline2\nline3\n",
    diff: h([" line1", " line2", "-line3", "+line3", "\\ No newline at end of file"]),
    expected: "line1\nline2\nline3",
  },
  {
    // Both sides lack the newline: two markers, one per side.
    name: "both sides lack trailing newline",
    base: "line1\nline2\nline3",
    diff: h([" line1", " line2", "-line3", "\\ No newline at end of file", "+line3-modified", "\\ No newline at end of file"]),
    expected: "line1\nline2\nline3-modified",
  },
  {
    // Plain mid-file change: base newline state carried into the result.
    name: "plain mid-file change keeps trailing newline",
    base: "a\nb\nc\n",
    diff: h([" a", "-b", "+B", " c"]),
    expected: "a\nB\nc\n",
  },
  {
    // Last hunk does NOT reach EOF: base WITHOUT trailing newline must be
    // preserved (no silent "\n" append).
    name: "non-EOF hunk preserves base without trailing newline",
    base: "a\nb\nc",
    diff: ["--- a/f", "+++ b/f", "@@ -1,1 +1,1 @@", "-a", "+A"].join("\n"),
    expected: "A\nb\nc",
  },
  {
    // Marker after "-" line while "+" lines follow: old side lacks the
    // newline, new side (with added lines) HAS one.
    name: "old-side marker with appended lines gains newline",
    base: "x\ny",
    diff: ["--- a/f", "+++ b/f", "@@ -1,2 +1,3 @@", " x", "-y", "\\ No newline at end of file", "+y2", "+z"].join("\n"),
    expected: "x\ny2\nz\n",
  },
  {
    // Two hunks applied in order, second rewrites the EOF line.
    name: "multi-hunk monotone apply",
    base: "a\nb\nc\nd\ne\n",
    diff: ["--- a/f", "+++ b/f", "@@ -1,2 +1,2 @@", " a", "-b", "+B", "@@ -4,2 +4,2 @@", " d", "-e", "+E"].join("\n"),
    expected: "a\nB\nc\nd\nE\n",
  },
];

// Fail-closed guards: (name, base, diff, errorFragment)
interface GuardCase {
  name: string;
  base: string;
  diff: string;
  errorFragment: string;
}

const GUARDS: GuardCase[] = [
  {
    name: "multiple git file sections rejected",
    base: "a\n",
    diff: ["diff --git a/f b/f", "--- a/f", "+++ b/f", "@@ -1 +1 @@", "-a", "+b", "diff --git a/g b/g", "--- a/g", "+++ b/g", "@@ -1 +1 @@", "-b", "+c"].join("\n"),
    errorFragment: "multiple file",
  },
  {
    name: "multiple bare file headers rejected",
    base: "a\nz\n",
    diff: ["--- a/f", "+++ b/f", "@@ -1 +1 @@", "-a", "+b", "--- a/g", "+++ b/g", "@@ -2 +2 @@", "-z", "+Z"].join("\n"),
    errorFragment: "multiple file",
  },
  {
    name: "malformed index metadata rejected",
    base: "a\n",
    diff: ["diff --git a/f b/f", "index arbitrary payload", "--- a/f", "+++ b/f", "@@ -1 +1 @@", "-a", "+b"].join("\n"),
    errorFragment: "index metadata",
  },
  {
    name: "late metadata rejected",
    base: "a\n",
    diff: ["--- a/f", "+++ b/f", "index 123abcd..456abcd 100644", "@@ -1 +1 @@", "-a", "+b"].join("\n"),
    errorFragment: "index metadata",
  },
  {
    name: "rename headers rejected",
    base: "a\n",
    diff: ["--- a/f", "+++ b/g", "@@ -1 +1 @@", "-a", "+b"].join("\n"),
    errorFragment: "rename",
  },
  {
    name: "unknown backslash marker rejected",
    base: "a\n",
    diff: ["--- a/f", "+++ b/f", "@@ -1 +1 @@", "-a", "+b", "\\ arbitrary marker"].join("\n"),
    errorFragment: "newline marker",
  },

  {
    name: "creation diff rejected",
    base: "x\n",
    diff: ["--- /dev/null", "+++ b/f", "@@ -0,0 +1,1 @@", "+x"].join("\n"),
    errorFragment: "creation diff",
  },
  {
    name: "deletion diff rejected",
    base: "x\n",
    diff: ["--- a/f", "+++ /dev/null", "@@ -1,1 +0,0 @@", "-x"].join("\n"),
    errorFragment: "deletion diff",
  },
  {
    name: "context mismatch rejected",
    base: "a\nb\nc\n",
    diff: h([" a", "-z", "+Z", " c"]),
    errorFragment: "context mismatch",
  },
  {
    name: "malformed @@ header rejected",
    base: "a\n",
    diff: ["--- a/f", "+++ b/f", "@@ junk @@", " a"].join("\n"),
    errorFragment: "malformed @@ header",
  },
  {
    // Hunk reaches EOF, base lacks the newline, but the diff carries NO
    // old-side marker → inconsistent diff → fail-closed.
    name: "EOF hunk without required old-side marker rejected",
    base: "a\nb\nc",
    diff: h([" a", " b", "-c", "+C"]),
    errorFragment: "base lacks the trailing newline",
  },
  {
    // Old-side marker present but base HAS the trailing newline → fail-closed.
    name: "old-side marker against newline-terminated base rejected",
    base: "a\nb\nc\n",
    diff: h([" a", " b", "-c", "\\ No newline at end of file", "+C"]),
    errorFragment: "not EOF-without-newline",
  },
];

// বাংলা: pre-push parser-ও শূন্য-count মিথ্যা header reject করবে, শুধু applier নয়।
let passed = 0;
for (const [header, body] of [
  ["@@ -0,0 +1,1 @@", "-a\n+b"],
  ["@@ -1,1 +0,0 @@", "-a\n+b"],
]) {
  assert.throws(() => parseUnifiedDiff(`--- a/f\n+++ b/f\n${header}\n${body}\n`), /line count/);
  passed++;
}

for (const c of GOLDEN) {
  const result = applyUnifiedDiff(c.base, c.diff);
  assert.equal(result.result, c.expected, `golden case '${c.name}': exact output drift`);
  passed++;
  console.log(`✔ ${c.name}`);
}
for (const c of GUARDS) {
  assert.throws(
    () => applyUnifiedDiff(c.base, c.diff),
    (err: Error) => err.message.includes(c.errorFragment),
    `guard case '${c.name}' must fail-closed with '${c.errorFragment}'`
  );
  passed++;
  console.log(`✔ ${c.name} (fail-closed)`);
}

console.log(`unified_diff EOF golden tests passed (${passed} cases)`);
