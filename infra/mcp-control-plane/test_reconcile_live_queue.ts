/**
 * reconcileLiveQueue — pure-core unit tests (no network, no fetch-stub needed).
 *
 * বাংলা: 2026-12-02-এ পাওয়া বাস্তব ঘটনার উপর ভিত্তি করে — কমিটেড
 * config/pr_pipeline_queue.yaml-এর ২০টি এন্ট্রির ১৯টিই ইতিমধ্যে merged/closed
 * ছিল, rank-1 একটি ১১+ ঘণ্টা আগে merged PR-কে দেখাচ্ছিল। এই ফাংশনটি সেই ক্লাসের
 * বাগকে pr_queue.re_rank-এর প্রতিটি কলে স্বয়ংক্রিয়ভাবে ঠিক করে দেয়।
 */
import assert from "node:assert/strict";
import { reconcileLiveQueue, type PrQueueEntry } from "./src/lib/pr_queue.js";

function entry(pr: number, repo: string, reason = "x"): PrQueueEntry {
  return { pr, repo, level: 2, lane: repo === "supremeai-public" ? "owner-merge" : "agent", status: "open", reason };
}

function main(): void {
  console.log("=== Testing reconcileLiveQueue (queue self-healing) ===");

  // ── ১. ঠিক ২০২৬-১২-০২ এর বাস্তব ঘটনা: ১৯/২০ স্টেল ──────────────────────────
  const staleQueue = [
    entry(1147, "supremeai"), entry(1121, "supremeai"),
    entry(301, "supremeai-public"), entry(302, "supremeai-public"),
    entry(1077, "supremeai"), entry(1217, "supremeai", "still open"),
  ];
  // বাংলা মন্তব্য (#3147): KNOWN_REPOS-এর সব repo live-map-এ থাকতে হবে (supremeai-blood-সহ)
  // — নইলে reconcileLiveQueue-এর fail-open guard পুরো reconcile no-op করে দেয়।
  const live = {
    supremeai: new Set([1209, 1211, 1214, 1217]),
    "supremeai-public": new Set([374]),
    "supremeai-blood": new Set([]),
  };
  const { entries: healed, report } = reconcileLiveQueue(staleQueue, live);
  assert.equal(report.dropped.length, 5, "৫টি merged/closed এন্ট্রি বাদ যাবে");
  assert.deepEqual(new Set(report.dropped), new Set(["supremeai#1147", "supremeai#1121", "supremeai-public#301", "supremeai-public#302", "supremeai#1077"]));
  assert.ok(healed.some((e) => e.pr === 1217 && e.reason === "still open"), "লাইভ এন্ট্রির নিজস্ব reason/level/lane সংরক্ষিত");
  assert.ok(healed.some((e) => e.pr === 1209), "কিউ-বহির্ভূত লাইভ PR যোগ হয়েছে");
  assert.ok(healed.some((e) => e.pr === 374 && e.lane === "owner-merge"), "cross-repo নতুন এন্ট্রি সঠিক lane পায়");
  assert.equal(healed.length, 5, "১টি রক্ষিত + ৪টি নতুন = ৫");
  assert.equal(healed[0].pr, 1217, "বিদ্যমান-ক্রম-রক্ষা: রক্ষিত এন্ট্রি আগে, নতুনগুলো পরে");

  // ── ২. fail-safe: কোনো repo-র live সেট null হলে কিছুই বদলাবে না ─────────────
  const unchangedIfIncomplete = reconcileLiveQueue(staleQueue, { supremeai: null, "supremeai-public": new Set([374]), "supremeai-blood": new Set() });
  assert.deepEqual(unchangedIfIncomplete.entries, staleQueue, "অসম্পূর্ণ snapshot-এ entries অপরিবর্তিত ফেরা আবশ্যক");
  assert.equal(unchangedIfIncomplete.report.dropped.length, 0);

  // ── ৩. সব লাইভ হলে কিছুই বদলাবে না (কোনো false-positive drop নয়) ──────────
  const allLive = [entry(10, "supremeai"), entry(11, "supremeai")];
  const { entries: same, report: noopReport } = reconcileLiveQueue(allLive, { supremeai: new Set([10, 11]), "supremeai-public": new Set() });
  assert.deepEqual(same, allLive);
  assert.equal(noopReport.reordered, false);
  assert.equal(noopReport.added.length, 0);
  assert.equal(noopReport.dropped.length, 0);

  // ── ৪. খালি কিউ + কোনো লাইভ PR নেই → খালি-ই থাকবে (empty-queue গার্ড ভাঙবে না) ──
  const empty = reconcileLiveQueue([], { supremeai: new Set(), "supremeai-public": new Set(), "supremeai-blood": new Set() });
  assert.deepEqual(empty.entries, []);

  // ── ৫. একাধিক কিউ-বহির্ভূত লাইভ PR → সংখ্যা-ক্রমে (lowest-first) যোগ হয় ────
  const multiAdd = reconcileLiveQueue([], { supremeai: new Set([50, 20, 30]), "supremeai-public": new Set(), "supremeai-blood": new Set() });
  assert.deepEqual(multiAdd.entries.map((e) => e.pr), [20, 30, 50], "sorted lowest-first, insertion-order নয়");

  console.log("✅ All reconcileLiveQueue tests PASSED!");
}

main();
