/**
 * #2760 — devtools runner-launch smoke (runbook ধাপ ৩: রিগ্রেশন গার্ড)।
 * House style: tsx script, hard asserts, exit code = verdict।
 *
 * উদ্দেশ্য: ভাঙা/বাসি রানার নীরবে ২০০-টুল census ঢেকে রাখতে পারবে না —
 *   (১) হোস্টে launch-verified CDP রানার থাকলে আসল launchChrome() লঞ্চ প্রমাণ,
 *   (২) exit-127-শ্রেণির ভাঙা বাইনারি হলে structured unavailable envelope
 *       (ক্র্যাশ/হলো-২০০ নয় — #2673 চুক্তি)।
 *
 * স্কিপ-নীতি: হোস্টে কোনো CDP-capable ক্যান্ডিডেট না থাকলে এটি পরিবেশের
 * বৈশিষ্ট্য — সৎ SKIP (exit 0); রানটাইমে এই অবস্থা system_deep_health-এর
 * probes.devtools সত্যভাবে জানাবে (#1032 রোলআপ)।
 */
import { mkdtempSync, writeFileSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { launchChrome, resolveChromeCandidates, isObscuraBinary, probeDevtoolsRunner } from "./src/adapters/devtools/cdp.js";
import { collectConsoleErrors } from "./src/adapters/devtools/audit.js";

let failures = 0;
function check(name: string, cond: boolean, detail?: string): void {
  if (cond) console.log(`  ✓ ${name}`);
  else { failures += 1; console.error(`  ✗ ${name}${detail ? ` — ${detail}` : ""}`); }
}

async function main(): Promise<void> {
  const candidates = resolveChromeCandidates();
  const chromeLike = candidates.filter((c) => !isObscuraBinary(c));
  // বাংলা মন্তব্য (#2760): probe-ই launch-যোগ্যতার কর্তৃত্বপূর্ণ বিচারক —
  // probe healthy না হলে আসল লঞ্চের চেষ্টা নয় (অবিদ্যমান নামও candidate হয়,
  // যেমন env-default "chrome" — সেটা পরিবেশের সত্য, রিগ্রেশন নয়)।
  const probe = probeDevtoolsRunner(8000);
  console.log(`probe: status=${probe.status} probed=${probe.probedBinary ?? "-"} version=${probe.version ?? "-"}`);
  console.log(`candidates: ${JSON.stringify(candidates)}`);

  if (probe.status !== "healthy" || chromeLike.length === 0) {
    console.log("SKIP: এই হোস্টে launch-verified CDP রানার নেই — রানটাইমে system_deep_health probes.devtools সেটাই সৎভাবে জানাবে।");
    process.exit(0);
  }

  // (১) আসল রানার-লঞ্চ: প্রথম CDP-capable ক্যান্ডিডেট দিয়ে throwaway Chrome লঞ্চ
  let handle: Awaited<ReturnType<typeof launchChrome>> | null = null;
  try {
    handle = await launchChrome(15000, chromeLike[0]);
    check("runner launch-verified (DevTools WebSocket URL প্রাপ্ত)", typeof handle.wsUrl === "string" && handle.wsUrl.startsWith("ws://"), handle.wsUrl);
    check("throwaway user-data-dir তৈরি হয়েছে", typeof handle.userDataDir === "string" && handle.userDataDir.length > 0);
  } catch (err) {
    // বাংলা মন্তব্য: এটাই #2760-শ্রেণির রিগ্রেশন — ক্যান্ডিডেট আছে অথচ লঞ্চ ব্যর্থ
    failures += 1;
    console.error(`  ✗ runner launch failed — ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    handle?.kill();
  }

  // (২) exit-127-শ্রেণি ভাঙা বাইনারি → structured unavailable envelope (ক্র্যাশ নয়)
  const brokenDir = mkdtempSync(join(tmpdir(), "devtools-broken-"));
  const brokenBin = join(brokenDir, "broken-chrome");
  writeFileSync(brokenBin, "#!/bin/sh\n# বাংলা মন্তব্য: obscura exit-127 শ্রেণির সিমুলেশন (লোডার/অসামঞ্জস্য ব্যর্থতা)\nexit 127\n", { mode: 0o755 });
  chmodSync(brokenBin, 0o755);
  const deadRes = await collectConsoleErrors("http://127.0.0.1:1/nothing", 300, 4000, brokenBin);
  check("ভাঙা রানার -> structured unavailable envelope (ok:false)", deadRes.ok === false && (deadRes as any).available === false, JSON.stringify(deadRes).slice(0, 200));
  check("ভাঙা রানার -> actionable hint উপস্থিত", typeof (deadRes as any).hint === "string" && (deadRes as any).hint.length > 0, JSON.stringify((deadRes as any).hint));

  console.log(failures === 0 ? "\nRUNNER-LAUNCH SMOKE ALL PASS" : `\nRUNNER-LAUNCH SMOKE FAILED: ${failures}`);
  process.exit(failures === 0 ? 0 : 1);
}

main();
