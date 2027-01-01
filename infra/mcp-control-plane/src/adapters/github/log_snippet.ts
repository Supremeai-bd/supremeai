/**
 * Error-focused log snippets for GitHub Actions job logs.
 *
 * বাংলা মন্তব্য (2027-01-01 live প্রমাণ): `github.get_failed_logs` আগে job log-এর
 * শেষ N অক্ষর দিত। কিন্তু GitHub Actions job log-এর শেষ অংশ সবসময় "Post job
 * cleanup" boilerplate (git config, safe.directory, "Cleaning up orphan processes") —
 * আসল ত্রুটি (`##[error]`, `Traceback`, `exit code`) থাকে আগে। public run
 * 53013218753-এর Colab job-এর 2000-char tail-এ `##[error]`/`Traceback`/`429`/`exit code`
 * কোনোটাই ছিল না — agent ব্যর্থতার কারণ জানতই না। এই module anchor-line খুঁজে
 * সেগুলোর চারপাশ দেয়; anchor না পেলে আগের মতোই tail (পশ্চাদগামী-সামঞ্জস্য)।
 */

export interface ErrorSnippet {
  /** নির্বাচিত অংশ (timestamp prefix ছাড়া) */
  snippet: string;
  /** কোন কোন ধরনের anchor মিলেছে */
  matched: string[];
  /** anchor না পাওয়া গেলে true — তখন snippet = log-এর শেষাংশ */
  fallbackToTail: boolean;
  /** সীমার কারণে কাটা পড়েছে */
  truncated: boolean;
}

const TIMESTAMP_PREFIX = /^\d{4}-\d{2}-\d{2}T[\d:.]+Z ?/;
/** GitHub log-এ থাকা ANSI রঙ-কোড (\u001b[36;1m … \u001b[0m) — agent-এর কাছে শুধু নয়েজ। */
const ANSI_ESCAPE = /\u001b\[[0-9;?]*[ -\/]*[@-~]/g;

/** anchor: একটি লাইনে এগুলোর কোনোটা থাকলে সেটি ত্রুটির সম্ভাব্য কেন্দ্র। */
const ANCHOR_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "github_error", re: /##\[error\]/ },
  { label: "traceback", re: /Traceback \(most recent call last\)/ },
  { label: "exception", re: /^\s*(E\s+)?[A-Za-z_][\w.]*(Error|Exception|Interrupt)\b/ },
  { label: "exit_code", re: /Process completed with exit code|exited with (code|status) [1-9]|exit code [1-9]|exit status [1-9]/ },
  { label: "npm_err", re: /npm ERR!|ELIFECYCLE|npm error code/ },
  { label: "module_not_found", re: /ModuleNotFoundError|Cannot find module|No module named/ },
  { label: "assertion", re: /AssertionError|assertion .* failed|expected .* but got|FAILED\b/ },
  { label: "http_status", re: /\bHTTP[ /]?(4\d\d|5\d\d)\b|status(code)?[:= ]+(4\d\d|5\d\d)\b|\b(429|500|502|503|504) (Too Many|Internal|Bad Gateway|Service Unavailable|Gateway)/ },
  { label: "fatal", re: /\bfatal:|\bFatal\b|FATAL/ },
  { label: "command_failed", re: /Command failed|Error: Command not found|command not found/ },
];

const CONTEXT_BEFORE = 2;
const CONTEXT_AFTER = 14;
const MAX_WINDOWS = 4;
export const DEFAULT_SNIPPET_CHARS = 2000;
export const MAX_SNIPPET_CHARS = 20000;

export function stripLogTimestamp(line: string): string {
  return line.replace(TIMESTAMP_PREFIX, "").replace(ANSI_ESCAPE, "");
}

/**
 * Anchor-কেন্দ্রিক অংশ বের করা। প্রথম দেখা anchor-কে অগ্রাধিকার (সাধারণত root cause);
 * overlapping window একত্রিত; মোট দৈর্ঘ্য `maxChars`-এ সীমিত।
 */
export function extractErrorSnippet(log: string, maxChars = DEFAULT_SNIPPET_CHARS): ErrorSnippet {
  // নিচের সীমা adapter-এর clampLogTail-এর সঙ্গে এক (100): tail_chars=100 চুক্তি অক্ষত।
  const limit = Math.min(MAX_SNIPPET_CHARS, Math.max(100, Math.round(maxChars)));
  const lines = (log ?? "").split("\n").map(stripLogTimestamp);
  const anchors: Array<{ index: number; label: string }> = [];
  lines.forEach((line, index) => {
    for (const pattern of ANCHOR_PATTERNS) {
      if (pattern.re.test(line)) {
        anchors.push({ index, label: pattern.label });
        break;
      }
    }
  });
  if (anchors.length === 0) {
    const tail = lines.join("\n").slice(-limit);
    return { snippet: tail, matched: [], fallbackToTail: true, truncated: tail.length < lines.join("\n").length };
  }

  // overlapping window একত্রিত
  const windows: Array<{ start: number; end: number; first: number }> = [];
  for (const anchor of anchors) {
    const start = Math.max(0, anchor.index - CONTEXT_BEFORE);
    const end = Math.min(lines.length - 1, anchor.index + CONTEXT_AFTER);
    const last = windows[windows.length - 1];
    if (last && start <= last.end + 1) last.end = Math.max(last.end, end);
    else windows.push({ start, end, first: anchor.index });
  }
  const matched = Array.from(new Set(anchors.map((a) => a.label)));

  const blocks: string[] = [];
  let used = 0;
  let truncated = false;
  for (const [position, window] of windows.slice(0, MAX_WINDOWS).entries()) {
    const block = lines.slice(window.start, window.end + 1).join("\n");
    const gap = blocks.length ? 2 : 0; // "…\n" separator between non-adjacent windows
    const room = limit - used - gap;
    // প্রথম window সবসময় থাকে (সীমায়িত হলেও) — snippet কখনো খালি নয়।
    if (position === 0) {
      const take = block.slice(0, Math.max(0, room));
      blocks.push(take);
      used += take.length;
      if (block.length > Math.max(0, room)) truncated = true;
      continue;
    }
    if (room < 120) {
      truncated = true;
      break;
    }
    if (block.length > room) {
      blocks.push(block.slice(0, room));
      used += gap + room;
      truncated = true;
      break;
    }
    blocks.push(block);
    used += gap + block.length;
  }
  if (windows.length > MAX_WINDOWS) truncated = true;
  return { snippet: blocks.join("\n…\n"), matched, fallbackToTail: false, truncated };
}
