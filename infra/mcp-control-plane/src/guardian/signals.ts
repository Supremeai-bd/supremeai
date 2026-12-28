/**
 * PR Guardian — Evidence → Metric extraction.
 *
 * Turns raw GitHub evidence (patch hunks, file list, check runs) into objective
 * metric samples that the improvement engine can compare. Everything here is
 * deterministic: no LLM, no heuristic that cannot be reproduced from the diff.
 */

import type { MetricSample } from "./improvement.js";
import type {
  CheckRunEvidence,
  PullRequestEvidence,
  PullRequestFileEvidence,
} from "./github-api.js";

export interface SignalRule {
  name: string;
  /** Matched against a single added or removed source line. */
  pattern: RegExp;
  /** Larger = more damaging when it regresses. */
  criticality: number;
  /** Larger = more influence on the improvement score. */
  weight: number;
}

/**
 * Code-quality signals. Each metric is compared as
 * `added occurrences` (candidate) vs `removed occurrences` (baseline), which is
 * exactly what the PR does to the repository — regardless of CI status.
 */
export const SIGNAL_RULES: SignalRule[] = [
  {
    name: "debug_artifacts",
    pattern: /(console\.(log|debug)\s*\(|(^|\s)debugger;?\s*$|(^|\s)print\s*\(|pdb\.set_trace\s*\(|binding\.pry)/,
    criticality: 1,
    weight: 1,
  },
  {
    name: "code_markers",
    pattern: /(\bTODO\b|\bFIXME\b|\bHACK\b|\bXXX\b)/,
    criticality: 1,
    weight: 1,
  },
  {
    name: "hardcoded_secrets",
    pattern: /(password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)\s*[:=]\s*["'][^"']{6,}["']/i,
    criticality: 5,
    weight: 2,
  },
  {
    name: "localhost_refs",
    pattern: /(localhost:\d+|\b127\.0\.0\.1\b)/,
    criticality: 1.5,
    weight: 1,
  },
  {
    name: "swallowed_errors",
    pattern: /(except\s*:\s*$|except\s+Exception\s*:\s*pass|catch\s*\([^)]*\)\s*\{\s*\})/,
    criticality: 2,
    weight: 1.5,
  },
  {
    name: "disabled_tests",
    // বাংলা মন্তব্য (#996): Python/Node exit() বা submit.skip() নামের suffix
    // disabled-test marker নয়; JS identifiers-এর $-ও boundary-তে গণ্য।
    pattern: /(@Ignore\b|@pytest\.mark\.skip|(?<![\w$])(?:it|test|describe)\.(?:skip|todo)\s*\(|(?<![\w$])(?:xit|xdescribe)\s*\()/,
    criticality: 3,
    weight: 2,
  },
  {
    name: "type_suppressions",
    pattern: /(@ts-ignore|@ts-nocheck|#\s*type:\s*ignore|#\s*noqa\b|eslint-disable)/,
    criticality: 2,
    weight: 1.5,
  },
];

const TEST_FILE_PATTERN = /(^|\/)(tests?|spec|__tests__)\/|\.(test|spec)\./i;

export interface SignalCounts {
  [signal: string]: { added: number; removed: number };
}

export interface CiSummary {
  total: number;
  passed: number;
  failed: number;
  pending: number;
  /** Average wall-clock duration (seconds) of completed check runs. */
  avgDurationSec: number | null;
}

export interface MetricBuildResult {
  metrics: MetricSample[];
  signals: SignalCounts;
  ci: { candidate: CiSummary; baseline: CiSummary | null };
  /** Signals/metrics deliberately not evaluated, with the reason. */
  skipped: string[];
}

/** Count every signal rule across the diff hunks of all changed files. */
export function countDiffSignals(files: PullRequestFileEvidence[]): SignalCounts {
  const counts: SignalCounts = {};
  for (const rule of SIGNAL_RULES) counts[rule.name] = { added: 0, removed: 0 };

  for (const file of files) {
    const patch = file.patch;
    if (!patch) continue;
    for (const line of patch.split("\n")) {
      // Skip hunk headers and file markers — only real content lines count.
      if (line.startsWith("+++") || line.startsWith("---")) continue;
      const isAdded = line.startsWith("+");
      const isRemoved = line.startsWith("-");
      if (!isAdded && !isRemoved) continue;
      const body = line.slice(1);
      for (const rule of SIGNAL_RULES) {
        if (rule.pattern.test(body)) {
          if (isAdded) counts[rule.name].added += 1;
          else counts[rule.name].removed += 1;
        }
      }
    }
  }
  return counts;
}

function durationSeconds(run: CheckRunEvidence): number | null {
  if (!run.startedAt || !run.completedAt) return null;
  const start = Date.parse(run.startedAt);
  const end = Date.parse(run.completedAt);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  return Math.round(((end - start) / 1000) * 10) / 10;
}

export function summarizeChecks(runs: CheckRunEvidence[]): CiSummary {
  let passed = 0;
  let failed = 0;
  let pending = 0;
  const durations: number[] = [];

  for (const run of runs) {
    if (run.status !== "completed") {
      pending += 1;
      continue;
    }
    const conclusion = (run.conclusion ?? "").toLowerCase();
    if (conclusion === "success" || conclusion === "neutral" || conclusion === "skipped") passed += 1;
    else failed += 1;

    const seconds = durationSeconds(run);
    if (seconds !== null) durations.push(seconds);
  }

  const avg = durations.length
    ? Math.round((durations.reduce((a, b) => a + b, 0) / durations.length) * 10) / 10
    : null;

  return { total: runs.length, passed, failed, pending, avgDurationSec: avg };
}

/** Test/spec files deleted by the PR — an unconditional coverage regression. */
export function countRemovedTestFiles(files: PullRequestFileEvidence[]): number {
  return files.filter((f) => f.status === "removed" && TEST_FILE_PATTERN.test(f.filename)).length;
}

export function countOutOfScopeFiles(files: PullRequestFileEvidence[], scopePrefixes: string[]): number {
  if (scopePrefixes.length === 0) return 0;
  return files.filter((f) => !scopePrefixes.some((p) => f.filename.startsWith(p))).length;
}

export interface EvidenceBundle {
  pr: PullRequestEvidence;
  files: PullRequestFileEvidence[];
  candidateChecks: CheckRunEvidence[];
  baselineChecks: CheckRunEvidence[];
  /** Optional declared scope; empty array means "scope not asserted". */
  scopePrefixes?: string[];
}

/**
 * Build the full metric set. Candidate values describe the PR head; baseline
 * values describe what already exists (removed lines / base branch checks).
 */
export function buildMetricsFromEvidence(bundle: EvidenceBundle): MetricBuildResult {
  const { pr, files, candidateChecks, baselineChecks } = bundle;
  const scopePrefixes = bundle.scopePrefixes ?? [];
  const signals = countDiffSignals(files);
  const skipped: string[] = [];
  const metrics: MetricSample[] = [];

  for (const rule of SIGNAL_RULES) {
    const counts = signals[rule.name];
    // A signal the diff neither adds nor removes carries no information.
    if (counts.added === 0 && counts.removed === 0) continue;
    metrics.push({
      name: rule.name,
      candidate: counts.added,
      baseline: counts.removed,
      direction: "lower_is_better",
      criticality: rule.criticality,
      weight: rule.weight,
    });
  }

  const removedTests = countRemovedTestFiles(files);
  if (removedTests > 0) {
    metrics.push({
      name: "removed_test_files",
      candidate: removedTests,
      baseline: 0,
      direction: "lower_is_better",
      criticality: 4,
      weight: 2,
    });
  }

  const outOfScope = countOutOfScopeFiles(files, scopePrefixes);
  if (scopePrefixes.length > 0 && outOfScope > 0) {
    metrics.push({
      name: "out_of_scope_files",
      candidate: outOfScope,
      baseline: 0,
      direction: "lower_is_better",
      criticality: 2,
      weight: 1,
    });
  }

  // Merge conflicts are a hard structural regression: the branch no longer
  // integrates cleanly with its base.
  if (pr.mergeable === false) {
    metrics.push({
      name: "merge_conflicts",
      candidate: 1,
      baseline: 0,
      direction: "lower_is_better",
      criticality: 5,
      weight: 3,
    });
  }

  const candidateCi = summarizeChecks(candidateChecks);
  const baselineCi = baselineChecks.length > 0 ? summarizeChecks(baselineChecks) : null;

  // বাংলা মন্তব্য (#3001): PR-লেন ও main-লেনের চেক-নাম/সেট ভিন্ন হওয়া স্বাভাবিক
  // (PR-লেনে "PR CI", main-লেনে পূর্ণ পাইপলাইন) — সম্পূর্ণ সেট মিলিয়ে সংখ্যা-তুলনা
  // করলে "passing_checks 18 vs 46" জাতীয় ভুয়া regression ও "failing_checks -100%"
  // জাতীয় ভুয়া improvement তৈরি হয় (প্রমাণ: PR #2995-র ভুল ESCALATE_TO_ADMIN,
  // যদিও তার নিজ লেনের CI 18/18 পাস)। সত্য-নীতি (fail-closed):
  // (১) নতুন ভাঙা চেক = প্রার্থী-লেনের ফেল-নাম − base-লেনের ফেল-নাম (main-এ আগে
  //     থেকেই ফেল চেক PR-এর দায় নয় — CI evidence গেট নয়);
  // (২) পাস-সংখ্যার তুলনা কেবল দুই লেনের চেক-নাম-সেট হুবহু মিললে বৈধ;
  // (৩) duration তুলনা কেবল কমন নামের চেকে; (৪) অতুলনীয় হলে skipped-এ সৎ প্রকাশ।
  const candidateNames = new Set(candidateChecks.map((run) => run.name));
  const baselineNames = new Set(baselineChecks.map((run) => run.name));
  const commonNames = [...candidateNames].filter((name) => baselineNames.has(name));
  const setsEqual = candidateNames.size > 0 && candidateNames.size === baselineNames.size
    && commonNames.length === candidateNames.size;
  const candidateFailedNames = new Set(candidateChecks.filter((run) => run.status === "completed"
    && (run.conclusion ?? "").toLowerCase() !== "success" && (run.conclusion ?? "").toLowerCase() !== "neutral"
    && (run.conclusion ?? "").toLowerCase() !== "skipped").map((run) => run.name));
  const baselineFailedNames = new Set(baselineChecks.filter((run) => run.status === "completed"
    && (run.conclusion ?? "").toLowerCase() !== "success" && (run.conclusion ?? "").toLowerCase() !== "neutral"
    && (run.conclusion ?? "").toLowerCase() !== "skipped").map((run) => run.name));
  const newFailingNames = [...candidateFailedNames].filter((name) => !baselineFailedNames.has(name));
  const commonCandidateCi = commonNames.length > 0
    ? summarizeChecks(candidateChecks.filter((run) => commonNames.includes(run.name)))
    : null;
  const commonBaselineCi = commonNames.length > 0
    ? summarizeChecks(baselineChecks.filter((run) => commonNames.includes(run.name)))
    : null;

  if (newFailingNames.length > 0) {
    metrics.push({
      name: "failing_checks",
      candidate: newFailingNames.length,
      baseline: 0,
      direction: "lower_is_better",
      criticality: 3,
      weight: 1.5,
    });
  }
  if (baselineCi && setsEqual && (candidateCi.passed > 0 || baselineCi.passed > 0)) {
    metrics.push({
      name: "passing_checks",
      candidate: candidateCi.passed,
      baseline: baselineCi.passed,
      direction: "higher_is_better",
      criticality: 1,
      weight: 1.5,
    });
  }
  if (commonCandidateCi?.avgDurationSec !== null && commonBaselineCi?.avgDurationSec !== null
    && commonCandidateCi && commonBaselineCi) {
    metrics.push({
      name: "check_duration_seconds",
      candidate: commonCandidateCi.avgDurationSec,
      baseline: commonBaselineCi.avgDurationSec,
      direction: "lower_is_better",
      tolerancePct: 20,
      criticality: 1,
      weight: 1,
    });
  }
  if (baselineCi === null) {
    skipped.push("check_based_metrics: no baseline check runs available for the base commit");
  } else if (!setsEqual || commonNames.length === 0) {
    skipped.push(
      `check_based_metrics: PR-লেন ও base-লেনের চেক-সেট ভিন্ন (প্রার্থী ${candidateCi.total}টি / বেসলাইন ${baselineCi.total}টি, কমন ${commonNames.length}টি) — পাস-সংখ্যা তুলনাযোগ্য নয় (missing ≠ failed); কেবল নতুন-ভাঙা চেক সংকেত ধরা হয়`,
    );
  }

  return { metrics, signals, ci: { candidate: candidateCi, baseline: baselineCi }, skipped };
}