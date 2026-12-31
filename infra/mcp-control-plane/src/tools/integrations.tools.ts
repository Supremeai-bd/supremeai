import { createHash } from "node:crypto";
import { prepareIssueLabels } from "../lib/issue_label_policy.js";
import { wakeIssueLifecycle } from "../lib/issue_lifecycle.js";
import { secretMetadataOnly } from "../lib/key_probe.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { RequestContextStore, roleRank } from "../policy/auth.context.js";
import { globalApprovalManager, type ApprovalRequest } from "../policy/approvals/lifecycle.js";
import { globalHITLManager } from "../policy/approvals/hitl.js";
import { globalRiskEngine } from "../policy/risk.engine.js";
import { assertBranchWriteAllowed, claimBranch, listBranchClaims } from "../lib/branch_claim.js"; // #1099 multi-agent branch-ownership guard
import { applyPrQueueOp, assertValidEntries, parsePrQueue, serializePrQueue, reconcileLiveQueue, planQueueLabels, QUEUE_PATH, QUEUE_REPO, KNOWN_REPOS } from "../lib/pr_queue.js"; // rank-changer core (pr_pipeline_policy.agent_re_rank_via_mcp)
import { env } from "../lib/env.js";

// বাংলা মন্তব্য: agent, admin ও supremeadmin রোলের জন্য অনুমতি যাচাই।
function requireAgentOrAbove(): void {
  if (roleRank(RequestContextStore.getRole()) < 1) {
    throw new Error("Forbidden: agent, admin, or supremeadmin role required");
  }
}

// বাংলা মন্তব্য: #757-এর ফাঁক বন্ধ — রেপো allowlist ও ব্রাঞ্চ গার্ড থাকলেও মানব-অনুমোদন
// ছিল না। রোল-ভিত্তিক গার্ড (requireAgentOrAbove) "কে" ঠিক করে, কিন্তু "মানুষ সম্মত কি না"
// ঠিক করে না। তাই admin-এর নিচের প্রতিটি রোলকে HITL অনুমোদনের মধ্য দিয়ে যেতে হবে —
// ঠিক guardian.tools.ts-এর merge_pr প্যাটার্ন অনুসরণ করে।
const HITL_EXEMPT_RANK = 2; // admin (2) ও supremeadmin (3) নিজেরাই অনুমোদনকারী

export interface HitlDecision {
  request: ApprovalRequest;
  riskLevel: ReturnType<typeof globalRiskEngine.evaluate>;
}

/**
 * বাংলা মন্তব্য: admin-এর নিচের রোলে একটি approval request তৈরি করে HITL-এ পাঠায়।
 * রিটার্ন করা request-টি APPROVED হলে তবেই কলার আসল কাজটি করতে পারবে।
 * admin+ হলে null ফেরত দেয় (তারা নিজেরাই অনুমোদনকারী, তাই দ্বিগুণ বাধা নয়)।
 *
 * #1296 রুট-ফিক্স: আগে এই ফাংশন শর্তহীনভাবে নতুন PENDING request বানাত — ফলে
 * কলার সঠিকভাবে APPROVED id জমা দিলেও হ্যান্ডলার আবার "HITL_APPROVAL_REQUIRED"
 * ফেরত দিত এবং আসল লেখা (merge/delete) কখনোই চালানো হত না। এখন জমা দেওয়া id
 * সত্যিই APPROVED এবং একই provider+action-এর হলে null (proceed) ফেরত যায়।
 */
export async function requestWriteApproval(
  action: string,
  metadata: Record<string, unknown>,
  provider: string = "github",
  approvalRequestId?: string,
): Promise<HitlDecision | null> {
  if (roleRank(RequestContextStore.getRole()) >= HITL_EXEMPT_RANK) return null;

  if (approvalRequestId) {
    const prior = globalApprovalManager.getRequest(approvalRequestId);
    if (
      prior &&
      prior.state === "APPROVED" &&
      prior.context.provider === provider &&
      prior.context.action === action
    ) {
      return null;
    }
  }

  const request = globalApprovalManager.createRequest({ provider, action }, metadata);
  const riskLevel = globalRiskEngine.evaluate({ provider, action });
  await globalHITLManager.requestApproval(request, riskLevel);
  return { request, riskLevel };
}

/**
 * বাংলা মন্তব্য: কলার ইতিমধ্যে একটি অনুমোদিত request উপস্থাপন করেছে কি না যাচাই।
 * fail-closed — requestId না থাকলে বা APPROVED না হলে ব্যর্থ।
 *
 * #1296 হার্ডেনিং-এর একটি রিগ্রেশন ঠিক করা হলো এখানে: আগে provider হার্ডকোড করা
 * ছিল "github" (`resolved.context.provider !== "github"`), ফলে যেকোনো
 * non-github provider (যেমন uptimerobot.set_monitor_status) genuinely-approved
 * request দিয়েও সবসময় ব্যর্থ হতো। এখন provider/action আলাদা, স্পষ্ট প্যারামিটার —
 * কোনো স্ট্রিং-পার্সিং/প্রিফিক্স-ছাঁটা অনুমান নেই।
 */
export function assertApproved(requestId: string | undefined, provider: string, action: string): void {
  const label = `${provider}.${action}`;
  if (!requestId) {
    throw new Error(
      `Forbidden: '${label}' requires human approval (HITL). ` +
        `Call once without approvalRequestId to receive a request ID, approve it via 'policy.approve' (admin role), ` +
        `then retry with approvalRequestId set.`,
    );
  }
  const resolved = globalApprovalManager.getRequest(requestId);
  if (!resolved) {
    throw new Error(`Forbidden: approval request '${requestId}' not found or expired.`);
  }
  if (resolved.state !== "APPROVED") {
    throw new Error(
      `Forbidden: approval request '${requestId}' is ${resolved.state}, not APPROVED. ` +
        `An admin must approve it via 'policy.approve' first.`,
    );
  }
  // বাংলা মন্তব্য: #1296 হার্ডেনিং — অন্য provider/action-এর অনুমোদিত request পুনঃব্যবহার বাধা।
  if (resolved.context.provider !== provider || resolved.context.action !== action) {
    throw new Error(
      `Forbidden: approval request '${requestId}' was issued for ` +
        `${resolved.context.provider}.${resolved.context.action}, not ${label}. ` +
        `Request a fresh approval for this exact action.`,
    );
  }
}

// বাংলা মন্তব্য: সব নতুন 3rd-party ইন্টিগ্রেশন এবং মিসিং কোর অ্যাকশন টুলস এক জায়গায়।
async function httpJson(url: string, init: RequestInit = {}): Promise<unknown> {
  const res = await fetch(url, init);
  const text = await res.text();
  let data: unknown = text;
  try {
    data = JSON.parse(text);
  } catch (err) { console.error(err instanceof Error ? err.name : "error_1"); }
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}: ${typeof data === "string" ? data : JSON.stringify(data)}`);
  }
  return data;
}

function ok(data: unknown) {
  return { content: [{ type: "text" as const, text: JSON.stringify(data, null, 2) }] };
}

function err(e: unknown) {
  return { isError: true, content: [{ type: "text" as const, text: `Error: ${(e as Error).message}` }] };
}

/**
 * #1057 root-fix — branch creation core (tool-handler ও টেস্ট দুই জায়গা থেকেই ব্যবহৃত)।
 * বাংলা মন্তব্য: এতদিন Tower-এ ব্রাঞ্চ-তৈরির কোনো টুল ছিল না — এজেন্ট-ওয়ার্কফ্লোর
 * প্রথম ধাপেই আটকাত (push_file-এর জন্য ব্রাঞ্চ আগে থাকতে হয়, কিন্তু ব্রাঞ্চ বানানোর পথ নেই;
 * মানুষ হাতে বানাত — মাল্টি-এজেন্ট পরিবেশে এটাই বাধা ছিল)। git refs API-তে base-head
 * থেকে ফর্ক করে; নাম-ভ্যালিডেশন ও same-base গার্ড এখানেই (টুল-হ্যান্ডলার RBAC/অথরাইজড-রিপো
 * গার্ড আগে চালায়)। নতুন ব্রাঞ্চ-নামের main-ব্লক assertSafeBranch টুল-স্তরেই।
 */
export const BRANCH_NAME_RE = /^[A-Za-z0-9._\/-]{1,200}$/;

export async function createBranchFromBase(
  owner: string,
  repo: string,
  branch: string,
  baseBranch?: string,
): Promise<unknown> {
  const base = (baseBranch || "main").trim();
  if (!BRANCH_NAME_RE.test(branch)) throw new Error(`Invalid branch name: '${branch}'`);
  if (!BRANCH_NAME_RE.test(base)) throw new Error(`Invalid base branch name: '${base}'`);
  if (base === branch) throw new Error(`New branch '${branch}' must differ from base branch '${base}'.`);

  const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
  if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
  const headers = {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "Content-Type": "application/json",
  } as Record<string, string>;

  let refRes: { object?: { sha?: string } } | undefined;
  try {
    refRes = (await httpJson(
      `https://api.github.com/repos/${owner}/${repo}/git/ref/heads/${encodeURIComponent(base)}`,
      { method: "GET", headers },
    )) as { object?: { sha?: string } } | undefined;
  } catch (e) {
    // বাংলা মন্তব্য (#1081-এরগনমিক্স): কাঁচা HTTP-এররের বদলে স্পষ্ট কারণ — এজেন্ট সরাসরি বুঝবে
    throw new Error(
      `Could not resolve head SHA of base branch '${base}' (does it exist?): ${(e as Error).message}`,
    );
  }
  const baseSha = refRes?.object?.sha;
  if (!baseSha) throw new Error(`Could not resolve head SHA of base branch '${base}'`);

  return httpJson(`https://api.github.com/repos/${owner}/${repo}/git/refs`, {
    method: "POST",
    headers,
    body: JSON.stringify({ ref: `refs/heads/${branch}`, sha: baseSha }),
  });
}

function infisicalCtx(environment?: string, secretPath?: string) {
  const token = process.env.INFISICAL_TOKEN;
  const projectId = process.env.INFISICAL_PROJECT_ID;
  if (!token || !projectId) throw new Error("INFISICAL_TOKEN or INFISICAL_PROJECT_ID not configured");
  const env = environment || process.env.INFISICAL_ENV || "prod";
  const path = secretPath || "/";
  const qs = new URLSearchParams({ workspaceId: projectId, environment: env, secretPath: path });
  return { token, projectId, env, path, qs };
}

// বাংলা মন্তব্য: সুপ্রিম এআই অনুমোদিত রিপোজিটরি তালিকা (Allowlist - Default-Deny)
export const ALLOWED_ORGS = new Set(["supremeai-bd"]);
export const ALLOWED_REPOS = new Set(["supremeai", "supremeai-public", "supremeai-blood"]);

export function assertAuthorizedRepo(owner: string, repo: string, tool: string): void {
  if (!ALLOWED_ORGS.has(owner.trim().toLowerCase()) || !ALLOWED_REPOS.has(repo.trim().toLowerCase())) {
    throw new Error(`Forbidden: Tool '${tool}' is restricted to Supremeai-bd organization repositories only (${owner}/${repo} is not permitted).`);
  }
}

// বাংলা মন্তব্য: সুরক্ষিত প্রোডাকশন ব্রাঞ্চে সরাসরি পুশ প্রতিরোধ (No direct push to main/master)
export function assertSafeBranch(branch: string | undefined, tool: string): void {
  const b = (branch || "main").trim().toLowerCase();
  if (b === "main" || b === "master" || b.startsWith("refs/heads/main") || b.startsWith("refs/heads/master")) {
    throw new Error(`Forbidden: Direct push to protected branch '${branch || "main"}' is prohibited by SupremeAI Constitution. Agents must push to a dedicated 'agent/*' or 'feature/*' branch and open a PR.`);
  }
}

// বাংলা মন্তব্য: সংবেদনশীল ফাইল সুরক্ষা (.env*, credentials, keys, pem সম্পূর্ণ ব্লক)
export const SENSITIVE_PATH_PATTERNS = [
  /(?:^|\/)\.env(?:\.|$)/i,
  /(?:^|\/)\.git\//i,
  /credential/i,
  /id_rsa/i,
  /\.(?:pem|key|p12|pfx)$/i,
  /token_vault/i,
  /secrets?\./i,
];

export function assertSafeFilePath(path: string, tool: string): void {
  const normalized = path.replace(/\\/g, "/");
  if (SENSITIVE_PATH_PATTERNS.some((p) => p.test(normalized))) {
    throw new Error(`Forbidden: Direct write to sensitive path '${path}' is blocked by '${tool}' security policy.`);
  }
}

// ── github.push_file HITL policy (2026-12-07 audit P0) ─────────────────────
// বাংলা মন্তব্য: Constitution rule 11 এজেন্টকে নিজের কাজের ব্রাঞ্চে স্বয়ংক্রিয় লেখার
// অনুমতি দেয় — মানব-গেট merge-এ (merge_pr HITL + CI)। কিন্তু আগে push_file শুধু
// main/master আটকাত, তাই এজেন্ট (ক) অন্য কারো ব্রাঞ্চে (arena/*, sync/*, mirror/*,
// release/*, অন্য contributor-এর PR ব্রাঞ্চ) লিখতে পারত, আর (খ) feature ব্রাঞ্চে
// `.github/workflows/*` বদলে একটা same-repo PR-এ repo secret-সহ কোড চালাতে পারত —
// কোনো মানুষ ছাড়াই। এখন:
//   • autonomous: শুধু PUSH_FILE_AUTONOMOUS_BRANCH_PREFIXES-এ (agent/, bridge/, feature/, chore/, fix/, docs/, refactor/)
//     এবং governance/CI-execution path ছাড়া;
//   • বাকি সব admin-এর নিচের রোলে HITL, আর অনুমোদন owner/repo/branch/path/content-hash-এ
//     বাঁধা — এক লেখার অনুমোদন অন্য লেখায় চলে না;
//   • TOWER_PUSH_FILE_HITL=always হলে admin-এর নিচে প্রতিটা push-এ HITL।
// conventional agent work namespaces (remote census 2026-12-07: bridge/ agent/ chore/ fix/ docs/ refactor/);
// arena/, sync/, mirror/, release/, main etc. stay HITL. Governance paths are HITL on every branch.
export const PUSH_FILE_AUTONOMOUS_BRANCH_PREFIXES = [
  "agent/", "bridge/", "feature/", "chore/", "fix/", "docs/", "refactor/",
] as const;

// বাংলা মন্তব্য (owner decision 2026-12-26): agent রোলের এজেন্টরা অনুমোদিত feature/agent
// ব্রাঞ্চে যেকোনো ফাইল (.github/ সহ) পুশ করে PR খুলতে পারবে; main/master সরাসরি পুশ
// আগের মতোই ব্লক থাকবে এবং merge-এর আগে ২য় গার্ড (owner_approval + Tiny Brain / Admin Approve)
// চূড়ান্ত নিরাপত্তা নিশ্চিত করবে।
export const PUSH_FILE_GOVERNANCE_PATH_PATTERNS: readonly RegExp[] = [];

export type PushFileHitlMode = "scoped" | "always";

export function pushFileHitlMode(raw: string | undefined = process.env.TOWER_PUSH_FILE_HITL): PushFileHitlMode {
  // fail-closed: কেবল "always" বাড়তি কড়া; অজানা/খালি মান = scoped (কখনো "off" নেই)।
  return (raw ?? "").trim().toLowerCase() === "always" ? "always" : "scoped";
}

// ---------------------------------------------------------------------------
// #2911: push_file content-এনকোডিং গার্ড — ডাবল base64-এনকোড নীরব-করাপশন বন্ধ
// ---------------------------------------------------------------------------

const BASE64_ALPHABET_ONLY = /^[A-Za-z0-9+/=\r\n]+$/;

function isStrictBase64(text: string): boolean {
  const compact = text.replace(/\s/g, "");
  if (compact.length === 0) return false;
  // বাংলা: Buffer.from(str, "base64")/toString("base64") স্ট্রিং-ইনপুটে কখনো throw
  // করে না (অবৈধ অক্ষর উপেক্ষিত হয়) — পুরনো defensive try/catch ছিল মৃত কোড।
  const decoded = Buffer.from(compact, "base64");
  if (decoded.length === 0) return false;
  // strict যাচাই: ডিকোড→পুনঃএনকোড round-trip হুবহু মিলতে হবে (প্যাডিং-অসামঞ্জস্য বাদ)
  return decoded.toString("base64").replace(/=+$/, "") === compact.replace(/=+$/, "");
}

/**
 * বাংলা মন্তব্য (#2911): `content` যদি নিজেই আগে-এনকোড-করা base64-টেক্সট হয় (GitHub
 * Contents API-র base64 চুক্তির অভ্যাসে এজেন্টরা যা পাঠায়), তাহলে handler-এর
 * `Buffer.from(content, "utf8").toString("base64")` সেটাকে দুইবার এনকোড করে ফাইল
 * নীরবে এক-লাইনের base64-blob হয়ে যায় — persistent issue branch ধ্বংস (প্রমাণ:
 * #2911-এর ৪টি কমিট, নেট −১০১৯ লাইন)। এই পিওর হেল্পার সেই আকৃতি শনাক্ত করে:
 * এক-লাইন-সদৃশ + শুধু base64-বর্ণমালা + strict-ডিকোডযোগ্য + ডিকোড-পরে টেক্সট-সদৃশ।
 * সত্যিকারের base64-ডেটা ফাইল (যেমন .b64) পাঠাতে হলে কলার `content_encoding:
 * "base64"` স্পষ্ট ঘোষণা করবে — তখন handler নিজেই ডিকোড করে লেখে।
 * মাল্টি-লাইন কোড/কনফিগ/মার্কডাউন কখনোই এই আকৃতিতে বসে না (স্পেস ও পাংচুয়েশন
 * প্রয়োজন) — তাই বাস্তব push এই গার্ডে আটকায় না; ছোট (<64 অক্ষর) স্ট্রিং
 * দৈবভাবে বর্ণমালায় বসতে পারে বলে সেগুলোও অবাধ। শনাক্তকরণ লিপি-নিরপেক্ষ:
 * ডিকোড-পরের বাইট বৈধ UTF-8 (কোনো U+FFFD নেই) হলে টেক্সট — বাংলা সহ;
 * বাইনারি ডেটা প্রায় কখনোই বৈধ UTF-8 হয় না।
 */
export function looksLikeDoubleEncodedBase64(content: string): boolean {
  const compact = content.replace(/[\r\n]/g, "");
  if (compact.length < 64) return false;
  if (!BASE64_ALPHABET_ONLY.test(content)) return false;
  if (!isStrictBase64(compact)) return false;
  // বাংলা: আগের defensive try/catch মৃত ছিল — Buffer.from(str, "base64") throw করে না।
  const decoded = Buffer.from(compact, "base64");
  // ডিকোড-পরে বৈধ UTF-8 টেক্সট হলেই এটা এনকোড-করা টেক্সট ছিল — লিপি-নিরপেক্ষ
  // (বাংলা কমেন্ট-সহ ফাইলও ধরা পড়বে; printable-ratio হিউরিস্টিক বাংলায় ভুল করে)।
  // বাইনারি ডেটা প্রায় কখনোই বৈধ UTF-8 হয় না — U+FFFD রিপ্লেসমেন্ট চার ফিরে আসে।
  return !decoded.toString("utf8").includes("\uFFFD");
}

// ---------------------------------------------------------------------------
// ২০২৬-১২-৩০: secret-content scan — credential-আকৃতির content HITL-এ escalate
// ---------------------------------------------------------------------------

// বাংলা মন্তব্য: ভুল-প্রতিরোধের "weapon" নীতি — আটকানো নয়, মানুষের চোখে পাঠানো।
// প্যাটার্নগুলো ইচ্ছাকৃতভাবে tight (পরিচিত credential আকৃতি মাত্র) যাতে বৈধ কোড/
// test-fixture-এ false-positive বিরল হয়; label-ই ফেরত যায়, content কখনো নয়
// (reason string-এ secret-এর অংশবিশেষও যাবে না)। মিললে push HITL পথে যায় —
// admin approve করলে fixture-এর fake key-ও যেতে পারে, আটকায় না।
const SECRET_CONTENT_PATTERNS: ReadonlyArray<{ label: string; re: RegExp }> = [
  { label: "private-key-block", re: /-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----/ },
  { label: "aws-access-key-id", re: /\bAKIA[0-9A-Z]{16}\b/ },
  { label: "github-token", re: /\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})/ },
  { label: "slack-token", re: /\bxox[baprs]-[A-Za-z0-9-]{10,}\b/ },
  { label: "google-api-key", re: /\bAIza[0-9A-Za-z_-]{35}\b/ },
  { label: "openai-style-key", re: /\bsk-(?:ant-|proj-)?[A-Za-z0-9]{20,}\b/ },
];

/** Pure scan: HITL reasons for credential-shaped content (empty = clean). */
export function secretContentReasons(content: string): string[] {
  if (!content) return [];
  const reasons: string[] = [];
  for (const { label, re } of SECRET_CONTENT_PATTERNS) {
    if (re.test(content)) {
      reasons.push(
        `content matches secret pattern '${label}' — human approval required before publish (possible credential in diff)`,
      );
    }
  }
  return reasons;
}

/**
 * বাংলা (২০২৬-১২-৩০, lockfile incident): decoded আকার (আসল ফাইলের বাইট) —
 * utf8 হলে সরাসরি byte-length; base64-ঘোষিত হলে প্যাডিং বাদে আনুমানিক decoded
 * দৈর্ঘ্য (পুরো blob materialize না করে)।
 */
export function pushFileDecodedBytes(content: string, encoding: "utf8" | "base64"): number {
  if (encoding !== "base64") return Buffer.byteLength(content, "utf8");
  const compact = content.replace(/\s/g, "");
  const padding = compact.endsWith("==") ? 2 : compact.endsWith("=") ? 1 : 0;
  return Math.max(0, Math.floor((compact.length * 3) / 4) - padding);
}

/** Contents API-র নিজস্ব সীমা (decoded) — এর উপরে blob/tree flow ব্যবহৃত হয়। */
export const CONTENTS_API_MAX_BYTES = 1_048_576;

/**
 * বাংলা (single-rule 2026-12-30): size নিয়ে একটাই gate — autonomous সীমা
 * (ডিফল্ট 256KB) cross করলে HITL reason (content-hash-bound approval)।
 * আগের >1MB hard refusal মুছে দেওয়া হয়েছে: approve করা content যেকোনো
 * আকারে যায় — ≤1MB Contents PUT, >1MB Git blob/tree/commit flow।
 * (দুই রকম নিয়ম — approve-ও করবে আবার block-ও করবে — সরানো হলো।)
 */
export function pushFileOversizeReason(content: string, encoding: "utf8" | "base64"): string | null {
  const bytes = pushFileDecodedBytes(content, encoding);
  const threshold = env.runtime.pushFileOversizeBytes;
  return bytes > threshold
    ? `content is large (${bytes} bytes > ${threshold}-byte autonomous limit) — human approval required before publish`
    : null;
}

/**
 * Git blob/tree/commit push — Contents API-র 1MB ceiling-এর উপরের ফাইলের পথ।
 * branch না দিলে repo-র default branch। Response আকৃতি Contents PUT-এর সাথে মিলিয়ে।
 */
async function pushViaGitTree(args: {
  owner: string; repo: string; path: string; branch?: string;
  contentBase64: string; message: string; token: string;
}): Promise<Record<string, unknown>> {
  const { owner, repo, path, message, token } = args;
  const api = `https://api.github.com/repos/${owner}/${repo}`;
  const headers = {
    Authorization: `Bearer ${token}`,
    Accept: "application/vnd.github+json",
    "Content-Type": "application/json",
  };
  let branch = args.branch;
  if (!branch) {
    const repoInfo = await httpJson(api, { headers }) as { default_branch?: string };
    branch = repoInfo.default_branch ?? "main";
  }
  const ref = await httpJson(`${api}/git/ref/heads/${encodeURIComponent(branch)}`, { headers }) as {
    object?: { sha?: string };
  };
  const headSha = ref.object?.sha;
  if (!headSha) throw new Error(`push_file: could not resolve branch head for '${branch}'`);
  const blob = await httpJson(`${api}/git/blobs`, {
    method: "POST", headers, body: JSON.stringify({ content: args.contentBase64, encoding: "base64" }),
  }) as { sha?: string };
  if (!blob.sha) throw new Error("push_file: blob creation returned no sha");
  const headCommit = await httpJson(`${api}/git/commits/${headSha}`, { headers }) as {
    tree?: { sha?: string };
  };
  const baseTree = headCommit.tree?.sha;
  if (!baseTree) throw new Error("push_file: head commit tree not found");
  const tree = await httpJson(`${api}/git/trees`, {
    method: "POST", headers,
    body: JSON.stringify({ base_tree: baseTree, tree: [{ path, mode: "100644", type: "blob", sha: blob.sha }] }),
  }) as { sha?: string };
  if (!tree.sha) throw new Error("push_file: tree creation returned no sha");
  const commit = await httpJson(`${api}/git/commits`, {
    method: "POST", headers,
    body: JSON.stringify({ message, tree: tree.sha, parents: [headSha] }),
  }) as { sha?: string };
  if (!commit.sha) throw new Error("push_file: commit creation returned no sha");
  await httpJson(`${api}/git/refs/heads/${encodeURIComponent(branch)}`, {
    method: "PATCH", headers, body: JSON.stringify({ sha: commit.sha }),
  });
  return { content: { path, sha: blob.sha }, commit: { sha: commit.sha }, via: "git-tree" };
}

/** Why a push needs human approval (empty = autonomous agent-branch write is allowed). */
export function pushFileHitlReasons(
  branch: string | undefined,
  _path: string,
  mode: PushFileHitlMode = pushFileHitlMode(),
): string[] {
  const reasons: string[] = [];
  const b = (branch ?? "").trim().toLowerCase().replace(/^refs\/heads\//, "");
  if (mode === "always") reasons.push("policy: TOWER_PUSH_FILE_HITL=always");
  if (!PUSH_FILE_AUTONOMOUS_BRANCH_PREFIXES.some((prefix) => b.startsWith(prefix))) {
    reasons.push(`branch '${branch ?? ""}' is outside the agent work namespaces (${PUSH_FILE_AUTONOMOUS_BRANCH_PREFIXES.join(", ")})`);
  }
  return reasons;
}

export interface PushFileBinding {
  owner: string;
  repo: string;
  branch: string;
  path: string;
  contentSha256: string;
}

export function pushFileBinding(owner: string, repo: string, branch: string | undefined, path: string, content: string): PushFileBinding {
  return {
    owner: owner.trim().toLowerCase(),
    repo: repo.trim().toLowerCase(),
    branch: (branch ?? "").trim(),
    path: path.replace(/\\/g, "/"),
    contentSha256: createHash("sha256").update(content, "utf8").digest("hex"),
  };
}

/** An APPROVED push_file request must have been issued for exactly this write. */
export function assertPushApprovalBinding(requestId: string, binding: PushFileBinding): void {
  const bound = globalApprovalManager.getRequest(requestId)?.metadata?.binding as Partial<PushFileBinding> | undefined;
  const fields: (keyof PushFileBinding)[] = ["owner", "repo", "branch", "path", "contentSha256"];
  const mismatched = fields.filter((field) => !bound || bound[field] !== binding[field]);
  if (mismatched.length) {
    throw new Error(
      `Forbidden: approval request '${requestId}' was not issued for this exact write ` +
        `(mismatched: ${mismatched.join(", ")}). Request a fresh approval for this push.`,
    );
  }
}

/**
 * বাংলা মন্তব্য (audit P1, merge_pr unreachable-pending): অনুমোদন নির্দিষ্ট লক্ষ্যে বাঁধা।
 * requestWriteApproval শুধু provider/action মেলায় — তাই PR #1-এর অনুমোদিত id দিয়ে
 * PR #2 merge বা অন্য monitor delete করা যেত। এখানে request-এর metadata.target
 * বর্তমান কলের target-এর সাথে হুবহু মিলতে হবে, নইলে fail-closed।
 */
export function approvalTarget(fields: Record<string, string | number>): string {
  return Object.keys(fields)
    .sort()
    .map((key) => `${key}=${String(fields[key]).toLowerCase()}`)
    .join("&");
}

export function assertApprovalTarget(requestId: string, target: string): void {
  const bound = globalApprovalManager.getRequest(requestId)?.metadata?.target;
  if (bound !== target) {
    throw new Error(
      `Forbidden: approval request '${requestId}' was not issued for this exact target ` +
        `(${target}). Request a fresh approval for this action.`,
    );
  }
}

/**
 * Shared HITL gate for single-target destructive writes (merge_pr, delete_monitor).
 * - no id → create a target-bound request and return its id (the caller gets an
 *   actionable HITL_APPROVAL_REQUIRED response, not a dead-end Forbidden error);
 * - id supplied → it must be APPROVED for this provider/action AND this target.
 * Returns null when the write may proceed, otherwise the pending decision.
 */
export async function gateTargetedWrite(
  provider: string,
  action: string,
  target: string,
  metadata: Record<string, unknown>,
  approvalRequestId?: string,
): Promise<HitlDecision | null> {
  const pending = await requestWriteApproval(action, { ...metadata, target }, provider, approvalRequestId);
  if (pending) {
    if (approvalRequestId) assertApproved(approvalRequestId, provider, action);
    return pending;
  }
  if (approvalRequestId && roleRank(RequestContextStore.getRole()) < HITL_EXEMPT_RANK) {
    assertApprovalTarget(approvalRequestId, target);
  }
  return null;
}

/** Shared actionable pending payload — one shape for every HITL-gated write. */
export function hitlPendingPayload(
  pending: HitlDecision,
  details: Record<string, unknown>,
  outcome: string,
): Record<string, unknown> {
  return {
    action: "HITL_APPROVAL_REQUIRED",
    requestId: pending.request.id,
    approvalRisk: pending.riskLevel,
    expiresInMs: pending.request.expiresAtMs - Date.now(),
    ...details,
    instruction:
      "An admin must approve this request via 'policy.approve'. " +
      `Then retry this exact call with approvalRequestId set. ${outcome}`,
  };
}

export async function registerIntegrationTools(server: McpServer): Promise<void> {
  // ── GitHub: Push File & Merge PR ──
  server.tool(
    "github.push_file",
    "Create or update a file in an authorized GitHub repository (main branch direct-push blocked). Content larger than TOWER_PUSH_FILE_OVERSIZE_BYTES (default 256KB) requires admin HITL approval bound to the exact content hash — approval is the only size gate: approved content of any size publishes (Contents API up to 1MB, Git blob/tree flow above it).",
    {
      owner: z.string(),
      repo: z.string(),
      path: z.string(),
      message: z.string(),
      content: z
        .string()
        .describe(
          "Plain UTF-8 file content — NOT pre-encoded base64 (#2911). This tool encodes to base64 itself; sending an already-encoded string corrupts the file into a one-line blob and fails closed here. Only set content_encoding: 'base64' when the file's real content IS base64 data.",
        ),
      contentEncoding: z
        .enum(["utf8", "base64"])
        .optional()
        .describe("#2911: content-এর এনকোডিং; ডিফল্ট utf8 — সত্যিকারের base64 ডেটা ফাইল হলে স্পষ্টভাবে 'base64' দিন"),
      branch: z.string().optional(),
      sha: z.string().optional().describe("Required when updating an existing file"),
      agentId: z.string().optional().describe("#1099 multi-agent guard: caller agent id — renews your branch claim and blocks writes to another live agent's branch"),
      approvalRequestId: z
        .string()
        .optional()
        .describe("HITL request ID (already APPROVED by an admin) — needed for writes outside agent/, bridge/, feature/ branches or to governance paths"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ owner, repo, path, message, content, contentEncoding, branch, sha, agentId, approvalRequestId }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.push_file");
        assertSafeBranch(branch, "github.push_file");
        assertSafeFilePath(path, "github.push_file");
        if (branch) assertBranchWriteAllowed(branch, agentId); // #1099: অন্য-এজেন্টের জীবিত ক্লেইম হলে স্পষ্ট বার্তায় বাধা; নিজেরটা রিনিউ

        // বাংলা মন্তব্য (#2911): content আগে-এনকোড-করা base64 হলে fail-closed (স্পষ্ট
        // বার্তা, কোনো HTTP নয়); সত্যিকারের base64 ডেটা হলে explicit flag-এ অনুমতি।
        // গার্ড HITL-প্রবাহের আগে — বিকৃত কনটেন্টে অনুমোদন-প্রবাহ নষ্ট হবে না।
        const encoding = contentEncoding ?? "utf8";
        if (encoding === "base64") {
          if (!isStrictBase64(content)) {
            throw new Error(
              "content_encoding='base64' declared but content is not valid base64 (#2911) — send plain UTF-8 text instead",
            );
          }
        } else if (looksLikeDoubleEncodedBase64(content)) {
          throw new Error(
            "content must be plain UTF-8, not base64-encoded text (#2911): this tool encodes to base64 itself, so a pre-encoded string corrupts the file into a one-line blob. Send plain UTF-8 text, or pass content_encoding: 'base64' when the file's real content is base64 data.",
          );
        }

        // বাংলা মন্তব্য (2026-12-07 audit P0): agent-branch-এর বাইরে বা governance path-এ
        // লেখার আগে HITL; অনুমোদন এই নির্দিষ্ট লেখায় (repo/branch/path/content) বাঁধা।
        const reasons = pushFileHitlReasons(branch, path);
        // বাংলা (২০২৬-১২-৩০ secret-scan): credential-আকৃতির content হলে agent-branch
        // হলেও HITL — approval binding-এ content hash থাকায় approve করা লেখাই যাবে,
        // বদলানো content-এ replay ব্যর্থ হবে। base64-ঘোষিত ডেটায় scan প্রযোজ্য নয়
        // (explicit flag-এ কaller-এর দায়িত্ব; বাইনারি blob-এ pattern মিলবে না)।
        if (encoding !== "base64") reasons.push(...secretContentReasons(content));
        // বাংলা (২০২৬-১২-৩০): oversize — 256KB cross করলে admin approval একটাই
        // gate; >1MB হলে approved content blob/tree flow দিয়ে যায় (refusal কখনো নয়)।
        const oversizeReason = pushFileOversizeReason(content, encoding);
        if (oversizeReason) reasons.push(oversizeReason);
        if (reasons.length) {
          const binding = pushFileBinding(owner, repo, branch, path, content);
          const pending = await requestWriteApproval("push_file", {
            binding, reasons, message, requestedBy: RequestContextStore.getRole(),
          }, "github", approvalRequestId);
          if (pending) {
            // supplied id that is not a matching APPROVED request → fail closed;
            // no id → hand the agent its request id (same contract as
            // gateTargetedWrite used by merge_pr / delete_monitor).
            if (approvalRequestId) assertApproved(approvalRequestId, "github", "push_file");
            return ok({
              action: "HITL_APPROVAL_REQUIRED",
              requestId: pending.request.id,
              approvalRisk: pending.riskLevel,
              expiresInMs: pending.request.expiresAtMs - Date.now(),
              owner, repo, branch, path, reasons,
              instruction:
                "An admin must approve this request via 'policy.approve'. " +
                "Then retry this exact call (same content) with approvalRequestId set. No file was written.",
            });
          }
          if (approvalRequestId) assertPushApprovalBinding(approvalRequestId, binding);
        }

        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        // বাংলা মন্তব্য (#2911): utf8 (ডিফল্ট) হলে আমরাই এনকোড করি; 'base64' ঘোষিত হলে
        // কনটেন্ট ইতিমধ্যে base64 — শুধু হোয়াইটস্পেস ছাঁটা।
        const contentBase64 =
          encoding === "base64"
            ? content.replace(/\s/g, "")
            : Buffer.from(content, "utf8").toString("base64");
        let data: unknown;
        if (pushFileDecodedBytes(content, encoding) > CONTENTS_API_MAX_BYTES) {
          // >1MB: Contents API নেবে না — blob/tree/commit flow (approval-ই যথেষ্ট)।
          data = await pushViaGitTree({ owner, repo, path, branch, contentBase64, message, token });
        } else {
          const body: Record<string, unknown> = { message, content: contentBase64 };
          if (branch) body.branch = branch;
          if (sha) body.sha = sha;
          data = await httpJson(`https://api.github.com/repos/${owner}/${repo}/contents/${path}`, {
            method: "PUT",
            headers: {
              Authorization: `Bearer ${token}`,
              Accept: "application/vnd.github+json",
              "Content-Type": "application/json",
            },
            body: JSON.stringify(body),
          });
        }
        // বাংলা (stale-base drift ২০২৬-১২-৩০): branch-এ push-এর পর main-এর সাথে
        // compare — main এগিয়ে থাকলে agent সঙ্গে সঙ্গে জানুক (block নয়, তথ্য)।
        // best-effort: compare ব্যর্থ হলে push-এর সাফল্য অক্ষত থাকে, drift বাদ যায়।
        let result: Record<string, unknown> = data as Record<string, unknown>;
        if (branch) {
          try {
            const cmp = await httpJson(
              `https://api.github.com/repos/${owner}/${repo}/compare/main...${encodeURIComponent(branch)}`,
              { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } },
            ) as { behind_by?: number; ahead_by?: number; status?: string };
            result = {
              ...result,
              baseDrift: {
                vs: "main",
                status: cmp.status ?? "unknown",
                behindBy: cmp.behind_by ?? null,
                aheadBy: cmp.ahead_by ?? null,
                ...((cmp.behind_by ?? 0) > 0
                  ? { note: `main moved ${cmp.behind_by} commit(s) since this branch point — update/rebase before merge review.` }
                  : {}),
              },
            };
          } catch {
            // drift অজানা ≠ push ব্যর্থ।
          }
        }
        return ok(result);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_2");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য (২০২৬-১২-৩০): push_file-এর জোড়া — Contents API DELETE। Governance
  // হুবহু একই (pushFileHitlReasons): agent-namespace branch-এ স্বায়ত্তশাসিত মোছা,
  // অন্য branch-এ target-bound HITL (gateTargetedWrite — merge_pr/delete_monitor-এর
  // একই চুক্তি: approval owner/repo/branch/path-এ বাঁধা, replay অন্য target-এ ব্যর্থ)।
  // sha সার্ভার-সাইডে fetch করা হয় (caller-এর দেওয়া sha-ও গ্রহণযোগ্য — mismatch-এ
  // GitHub 409 error হিসেবে ফিরবে)। main/master-এ assertSafeBranch এমনিতেই ব্লক করে।
  server.tool(
    "github.delete_file",
    "Delete a file from an authorized GitHub repository via Contents API. Agent-namespace branches (agent/, bridge/, feature/, chore/, fix/, docs/, refactor/) delete autonomously like github.push_file; any other branch requires admin HITL approval (first call returns HITL_APPROVAL_REQUIRED — retry with approvalRequestId after admin policy.approve).",
    {
      owner: z.string(),
      repo: z.string(),
      path: z.string(),
      message: z.string().optional().describe("Commit message (default: 'Delete <path>')"),
      branch: z.string().optional(),
      sha: z.string().optional().describe("Blob SHA of the file to delete; fetched server-side when omitted"),
      agentId: z.string().optional().describe("#1099 multi-agent guard: caller agent id — blocks deletes on another live agent's claimed branch"),
      approvalRequestId: z
        .string()
        .optional()
        .describe("HITL request ID from a prior call, already APPROVED by an admin (needed outside agent namespaces)"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ owner, repo, path, message, branch, sha, agentId, approvalRequestId }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.delete_file");
        assertSafeBranch(branch, "github.delete_file");
        assertSafeFilePath(path, "github.delete_file");
        if (branch) assertBranchWriteAllowed(branch, agentId);

        const reasons = pushFileHitlReasons(branch, path);
        if (reasons.length) {
          const pending = await gateTargetedWrite(
            "github",
            "delete_file",
            approvalTarget({ owner, repo, branch: branch ?? "", path }),
            { owner, repo, branch: branch ?? "", path, reasons, requestedBy: RequestContextStore.getRole() },
            approvalRequestId,
          );
          if (pending) {
            return ok(hitlPendingPayload(
              pending,
              { owner, repo, branch: branch ?? "", path, reasons },
              "No file was deleted.",
            ));
          }
        }

        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        const authHeaders = {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
        };
        let fileSha = sha;
        if (!fileSha) {
          const refQuery = branch ? `?ref=${encodeURIComponent(branch)}` : "";
          const existing = await httpJson(
            `https://api.github.com/repos/${owner}/${repo}/contents/${path}${refQuery}`,
            { headers: authHeaders },
          ) as { sha?: string };
          fileSha = existing?.sha;
          if (!fileSha) throw new Error(`File not found (no blob sha): ${path}${branch ? ` on branch ${branch}` : ""}`);
        }
        const data = await httpJson(`https://api.github.com/repos/${owner}/${repo}/contents/${path}`, {
          method: "DELETE",
          headers: authHeaders,
          body: JSON.stringify({
            message: message ?? `Delete ${path}`,
            sha: fileSha,
            ...(branch ? { branch } : {}),
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_delete_file");
        return err(e);
      }
    }
  );

  // বাংলা (২০২৬-১২-৩০, plan P2-11): branch-claim visibility — read-only (R0)।
  // এজেন্ট push-এর আগে দেখতে পারে কোন ব্রাঞ্চ কার claim-এ আছে (409 এড়ানো)।
  server.tool(
    "github.branch_claims",
    "List live branch-ownership claims (branch → agentId, expiry) registered via github.create_branch/push_file. Read-only: check before writing to a branch another agent may own. Pass agentId to see only your own claims.",
    {
      agentId: z.string().optional().describe("Filter to claims owned by this agent id (omit for all live claims)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ agentId }) => {
      try {
        requireAgentOrAbove();
        const all = listBranchClaims();
        const claims = agentId ? all.filter((c) => c.agentId === agentId.trim()) : all;
        return ok({
          count: claims.length,
          claims,
          note: "Claims live in Tower process memory (2h TTL) — empty here does not prove a branch is unclaimed on another Tower instance.",
        });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error");
        return err(e);
      }
    }
  );

  server.tool(
    "github.create_branch",
    "Create a new feature branch from a base branch in an authorized GitHub repository (git refs API). Root-fix for #1057: github.push_file requires a pre-existing branch — agents can now self-serve branch creation (new branch must not be main/master per Constitution).",
    {
      owner: z.string(),
      repo: z.string(),
      branch: z.string().describe("New branch name, e.g. 'agent/fix-issue-1057' (must not be main/master)"),
      base_branch: z.string().optional().describe("Base branch to fork from (default: 'main')"),
      agentId: z.string().optional().describe("#1099 multi-agent guard: registers a 2h branch-ownership claim so other agents' pushes to this branch fail fast with a clear message"),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ owner, repo, branch, base_branch, agentId }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.create_branch");
        assertSafeBranch(branch, "github.create_branch");
        const data = await createBranchFromBase(owner, repo, branch, base_branch);
        // বাংলা (stale-base tracking ২০২৬-১২-৩০): ref object-এর sha = base head at
        // fork time — agent পরে push/PR-এ drift মাপতে এটা ব্যবহার করতে পারে।
        const baseHeadSha = (data as { object?: { sha?: string } })?.object?.sha ?? null;
        const baseInfo = { baseBranch: (base_branch || "main").trim(), baseHeadSha };
        if (agentId) {
          const claim = claimBranch(branch, agentId); // #1099: branch-জন্মমুহূর্তেই মালিকানা-লক
          return ok({ ...(data as Record<string, unknown>), ...baseInfo, branchClaim: { agentId: claim.agentId, expiresAt: new Date(claim.expiresAt).toISOString() } });
        }
        return ok({ ...(data as Record<string, unknown>), ...baseInfo });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_2");
        return err(e);
      }
    }
  );

  server.tool(
    "github.merge_pr",
    "Merge an open pull request in an authorized GitHub repository.",
    {
      owner: z.string(),
      repo: z.string(),
      pull_number: z.number(),
      merge_method: z.enum(["merge", "squash", "rebase"]).optional(),
      commit_title: z.string().optional(),
      approvalRequestId: z
        .string()
        .optional()
        .describe("HITL request ID from a prior call, already APPROVED by an admin"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ owner, repo, pull_number, merge_method, commit_title, approvalRequestId }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.merge_pr");

        // বাংলা মন্তব্য: PR merge সবচেয়ে বিপজ্জনক লেখা — admin-এর নিচে সবসময় HITL।
        // #1296 (root-fix, PR #1305-এর call-site বাগ সংশোধন): কলারের জমা দেওয়া
        // approvalRequestId অবশ্যই ৪র্থ positional parameter-এই যেতে হবে — ৩য়
        // slot হলো provider ("github")। আগে এখানে approvalRequestId ভুলবশত ৩য়
        // slot-এ (provider) পাস হচ্ছিল, ফলে request-এর context.provider কলুষিত
        // হতো আর প্রকৃত approvalRequestId প্যারামিটার সবসময় undefined থাকত —
        // #1296-এর শর্ট-সার্কিট কখনো ট্রিগার হতো না, অনুমোদনের পরেও রিট্রাই
        // চিরকাল "HITL_APPROVAL_REQUIRED" ফেরত দিত (লাইভ রিগ্রেশন টেস্টে ধরা পড়েছে)।
        // audit P1: first call (no id) now returns the request id instead of
        // throwing before it (the old pending branch was unreachable), and the
        // approval is bound to owner/repo/pull_number — no cross-PR replay.
        const pending = await gateTargetedWrite(
          "github",
          "merge_pr",
          approvalTarget({ owner, repo, pullNumber: pull_number }),
          { owner, repo, pullNumber: pull_number, mergeMethod: merge_method ?? "squash", requestedBy: RequestContextStore.getRole() },
          approvalRequestId,
        );
        if (pending) {
          return ok(hitlPendingPayload(pending, { owner, repo, pullNumber: pull_number }, "No PR was merged."));
        }

        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        const data = await httpJson(`https://api.github.com/repos/${owner}/${repo}/pulls/${pull_number}/merge`, {
          method: "PUT",
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: "application/vnd.github+json",
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            merge_method: merge_method ?? "squash",
            ...(commit_title ? { commit_title } : {}),
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_3");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য: অনুমোদিত রিপোজিটরিতে (যেমন supremeai-public) নতুন PR খোলার টুল।
  server.tool(
    "github.create_pr",
    "Create a new pull request in an authorized GitHub repository.",
    {
      owner: z.string(),
      repo: z.string(),
      title: z.string().min(1),
      head: z.string().min(1).describe("Source branch containing changes (cannot be main/master)"),
      base: z.string().default("main").describe("Target branch to merge into (default: main)"),
      body: z.string().optional().describe("Pull request description"),
      draft: z.boolean().optional().describe("Create as a draft pull request"),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ owner, repo, title, head, base, body, draft }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.create_pr");
        assertSafeBranch(head, "github.create_pr");

        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        const data = await httpJson(`https://api.github.com/repos/${owner}/${repo}/pulls`, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: "application/vnd.github+json",
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            title,
            head,
            base,
            ...(body ? { body } : {}),
            ...(draft !== undefined ? { draft } : {}),
          }),
        });
        wakeIssueLifecycle();
        // বাংলা (২০২৬-১২-৩০ stale-base guard): PR খোলার পর compare দিয়ে base-drift
        // মাপা হয় — base এগিয়ে গেলে behind_by>0। Block নয় (base প্রতিনিয়ত নড়ে),
        // কিন্তু agent জানতে পারে rebase/update দরকার হবে merge-এর আগে ভুল ধারণা নিয়ে
        // পুরনো base-এ কাজ এগিয়ে নেওয়ার আগেই। Compare ব্যর্থ হলে unknown — PR অক্ষত।
        let baseDrift: Record<string, unknown> = { base, head, status: "unknown" };
        try {
          const cmp = await httpJson(
            `https://api.github.com/repos/${owner}/${repo}/compare/${encodeURIComponent(base)}...${encodeURIComponent(head)}`,
            { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } },
          ) as { behind_by?: number; ahead_by?: number; status?: string };
          baseDrift = {
            base,
            head,
            status: cmp.status ?? "unknown",
            behindBy: cmp.behind_by ?? null,
            aheadBy: cmp.ahead_by ?? null,
            ...((cmp.behind_by ?? 0) > 0
              ? { note: `Base '${base}' moved ${(cmp.behind_by as number)} commit(s) since the branch point — update/rebase the branch before requesting merge review.` }
              : {}),
          };
        } catch {
          // drift অজানা ≠ PR ব্যর্থ — তথ্যটা সততার সাথে unknown হিসেবে থাকুক।
        }
        return ok({ ...(data as Record<string, unknown>), baseDrift });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_4");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য (A4): এজেন্ট নিজের PR-এর title/body আপডেট ও draft→ready করতে পারবে (merge/close নয়)।
  server.tool(
    "github.update_pr",
    "Update a pull request's title, body, or mark a draft PR ready for review (non-destructive; never merges or closes).",
    {
      owner: z.string(),
      repo: z.string(),
      pull_number: z.number().int().positive(),
      title: z.string().min(1).optional().describe("Updated PR title"),
      body: z.string().optional().describe("Updated PR description"),
      ready_for_review: z.boolean().optional().describe("When true, marks a draft PR as ready for review"),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ owner, repo, pull_number, title, body, ready_for_review }) => {
      try {
        requireAgentOrAbove();
        assertAuthorizedRepo(owner, repo, "github.update_pr");

        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        const headers = {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
        };

        let prData: Record<string, unknown> | null = null;
        if (title !== undefined || body !== undefined) {
          prData = (await httpJson(
            `https://api.github.com/repos/${owner}/${repo}/pulls/${pull_number}`,
            {
              method: "PATCH",
              headers,
              body: JSON.stringify({
                ...(title !== undefined ? { title } : {}),
                ...(body !== undefined ? { body } : {}),
              }),
            },
          )) as Record<string, unknown>;
        } else {
          prData = (await httpJson(
            `https://api.github.com/repos/${owner}/${repo}/pulls/${pull_number}`,
            { method: "GET", headers },
          )) as Record<string, unknown>;
        }

        let markedReady = false;
        if (ready_for_review && prData && prData.node_id) {
          await httpJson("https://api.github.com/graphql", {
            method: "POST",
            headers,
            body: JSON.stringify({
              query: "mutation($id: ID!) { markPullRequestReadyForReview(input: { pullRequestId: $id }) { pullRequest { number isDraft } } }",
              variables: { id: String(prData.node_id) },
            }),
          });
          markedReady = true;
        }
        return ok({ pull_number, marked_ready: markedReady, url: prData?.html_url ?? null });
      } catch (e) {
        console.error(e instanceof Error ? e.name : "error_update_pr");
        return err(e);
      }
    }
  );

  // ── Supabase: Delete Rows ──
  server.tool(
    "supabase.delete_rows",
    "Delete rows from a Supabase table matching a PostgREST filter.",
    {
      table: z.string(),
      filter: z.string().describe("PostgREST filter, e.g. 'id=eq.123'"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ table, filter }) => {
      try {
        requireAgentOrAbove();
        const url = process.env.SUPABASE_URL;
        const key = process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_SERVICE_KEY;
        if (!url || !key) throw new Error("SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY not configured");
        const data = await httpJson(`${url.replace(/\/$/, "")}/rest/v1/${table}?${filter}`, {
          method: "DELETE",
          headers: {
            apikey: key,
            Authorization: `Bearer ${key}`,
            Prefer: "return=representation",
          },
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_5");
        return err(e);
      }
    }
  );

  // ── Infisical: Get, Set & List Secret Keys ──
  server.tool(
    "infisical.get_secret",
    "Read a single secret's METADATA (exists, hasValue, version, timestamps) from Infisical. The value is never returned (owner policy 2026-12-04); use infisical.verify_keys to test a credential.",
    {
      secretName: z.string(),
      environment: z.string().optional(),
      secretPath: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ secretName, environment, secretPath }) => {
      try {
        // বাংলা মন্তব্য: শুধুমাত্র admin এবং supremeadmin রোল infisical.get_secret ব্যবহার করতে পারবে।
        const role = RequestContextStore.getRole();
        if (role !== "admin" && role !== "supremeadmin") {
          throw new Error("Forbidden: infisical.get_secret requires admin or supremeadmin role");
        }
        const token = process.env.INFISICAL_TOKEN;
        const projectId = process.env.INFISICAL_PROJECT_ID;
        if (!token || !projectId) throw new Error("INFISICAL_TOKEN or INFISICAL_PROJECT_ID not configured");
        const env = environment || process.env.INFISICAL_ENV || "prod";
        const path = secretPath || "/";
        const qs = new URLSearchParams({ workspaceId: projectId, environment: env, secretPath: path });
        const data = await httpJson(`https://app.infisical.com/api/v3/secrets/raw/${encodeURIComponent(secretName)}?${qs}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        // বাংলা মন্তব্য: value Tower-এর বাইরে যায় না — শুধু metadata (owner policy 2026-12-04)।
        return ok(secretMetadataOnly(data, secretName, env, path));
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_6");
        return err(e);
      }
    }
  );

  server.tool(
    "infisical.set_secret",
    "Create or update a secret in Infisical v3 API.",
    {
      secretName: z.string(),
      secretValue: z.string(),
      environment: z.string().optional(),
      secretPath: z.string().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ secretName, secretValue, environment, secretPath }) => {
      try {
        requireAgentOrAbove();
        const { token, projectId, env, path } = infisicalCtx(environment, secretPath);
        const data = await httpJson(`https://app.infisical.com/api/v3/secrets/raw/${encodeURIComponent(secretName)}`, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            workspaceId: projectId,
            environment: env,
            secretPath: path,
            secretValue,
            type: "shared",
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_7");
        return err(e);
      }
    }
  );

  server.tool(
    "infisical.list_secret_keys",
    "List Infisical secret key names only (no values) for agent, admin, and supremeadmin.",
    {
      environment: z.string().optional(),
      secretPath: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ environment, secretPath }) => {
      try {
        requireAgentOrAbove();
        const { token, env, path, qs } = infisicalCtx(environment, secretPath);
        const data = (await httpJson(`https://app.infisical.com/api/v3/secrets/raw?${qs}`, {
          headers: { Authorization: `Bearer ${token}` },
        })) as { secrets?: Array<{ secretKey?: string }> };
        // বাংলা মন্তব্য: সিক্রেট ভ্যালু বাদ দিয়ে শুধুমাত্র key-এর নাম রিটার্ন করা হচ্ছে।
        const keys = (data?.secrets ?? []).map((s) => s.secretKey).filter(Boolean);
        return ok({ environment: env, secretPath: path, count: keys.length, keys });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_8");
        return err(e);
      }
    }
  );

  // ── Neon Postgres ──
  server.tool(
    "neon.list_projects",
    "List Neon Postgres projects. Neon API v2 requires an organization scope: pass org_id, or set NEON_ORG_ID; when neither is provided the first organization from /users/me/organizations is used automatically.",
    {
      org_id: z.string().min(1).optional().describe("Neon organization ID (e.g. org-...). Defaults to NEON_ORG_ID, then the account's first organization."),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ org_id }: { org_id?: string }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.NEON_API_KEY;
        if (!key) throw new Error("NEON_API_KEY not configured");
        // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 4): Neon API v2 এখন org_id ছাড়া
        // /projects-এ HTTP 400 ("org_id is required") দেয় — আগে টুলে প্যারামিটারই ছিল না।
        // রেজলিউশন চেইন: caller-এর org_id → NEON_ORG_ID env → অ্যাকাউন্টের প্রথম org
        // (এম্পিরিক্যালি যাচাই 2026-12-31: /users/me/organizations → /projects?org_id=...)।
        let resolvedOrg = (org_id || process.env.NEON_ORG_ID || "").trim();
        if (!resolvedOrg) {
          const orgs = await httpJson("https://console.neon.tech/api/v2/users/me/organizations", {
            headers: { Authorization: `Bearer ${key}` },
          }) as { organizations?: Array<{ id?: string }> };
          resolvedOrg = (orgs?.organizations ?? []).find((o) => o.id)?.id ?? "";
        }
        if (!resolvedOrg) throw new Error("No Neon organization found for this NEON_API_KEY — pass org_id explicitly");
        const data = await httpJson(`https://console.neon.tech/api/v2/projects?org_id=${encodeURIComponent(resolvedOrg)}`, {
          headers: { Authorization: `Bearer ${key}` },
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_9");
        return err(e);
      }
    }
  );

  // ── Resend Email ──
  server.tool(
    "resend.send_email",
    "Send a transactional email via Resend API.",
    {
      to: z.union([z.string(), z.array(z.string())]),
      subject: z.string(),
      html: z.string(),
      from: z.string().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ to, subject, html, from }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.RESEND_API_KEY;
        if (!key) throw new Error("RESEND_API_KEY not configured");
        const sender = from || process.env.RESEND_FROM || "onboarding@resend.dev";
        const data = await httpJson("https://api.resend.com/emails", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${key}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ from: sender, to, subject, html }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_10");
        return err(e);
      }
    }
  );

  // ── Discord Webhook ──
  server.tool(
    "discord.send_webhook",
    "Send a message to a configured Discord webhook.",
    {
      content: z.string(),
      username: z.string().optional(),
      webhookUrl: z.string().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ content, username, webhookUrl }) => {
      try {
        requireAgentOrAbove();
        const url = webhookUrl || process.env.DISCORD_ALERT_WEBHOOK || process.env.DISCORD_WEBHOOK_URL;
        if (!url) throw new Error("DISCORD_WEBHOOK_URL not configured");
        const data = await httpJson(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content, ...(username ? { username } : {}) }),
        });
        return ok(data ?? { sent: true });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_11");
        return err(e);
      }
    }
  );

  // ── Sentry Issues ──
  server.tool(
    "sentry.list_issues",
    "List recent unresolved Sentry issues for an organization/project.",
    {
      organizationSlug: z.string().optional().describe("Sentry organization slug (or pass organization_slug / org)"),
      organization_slug: z.string().optional().describe("Snake_case alias for organizationSlug"),
      org: z.string().optional().describe("Short alias for organizationSlug"),
      projectSlug: z.string().optional().describe("Sentry project slug (or pass project_slug / project)"),
      project_slug: z.string().optional().describe("Snake_case alias for projectSlug"),
      project: z.string().optional().describe("Short alias for projectSlug"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ organizationSlug, organization_slug, org, projectSlug, project_slug, project }) => {
      try {
        requireAgentOrAbove();
        const resolvedOrg = (organizationSlug || organization_slug || org || process.env.SENTRY_ORG || "").trim();
        const resolvedProject = (projectSlug || project_slug || project || process.env.SENTRY_PROJECT || "").trim();
        if (!resolvedOrg || !resolvedProject) {
          throw new Error("organizationSlug (or org) and projectSlug (or project) are required");
        }
        const token = process.env.SENTRY_AUTH_TOKEN;
        if (!token) throw new Error("SENTRY_AUTH_TOKEN not configured");
        const data = await httpJson(
          `https://sentry.io/api/0/projects/${encodeURIComponent(resolvedOrg)}/${encodeURIComponent(resolvedProject)}/issues/?query=is:unresolved`,
          { headers: { Authorization: `Bearer ${token}` } }
        );
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_12");
        return err(e);
      }
    }
  );

  // ── UptimeRobot Monitors ──
  server.tool(
    "uptimerobot.get_monitors",
    "Fetch UptimeRobot monitors and their status.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      try {
        requireAgentOrAbove();
        const key = process.env.UPTIMEROBOT_API_KEY;
        if (!key) throw new Error("UPTIMEROBOT_API_KEY not configured");
        const data = await httpJson("https://api.uptimerobot.com/v2/getMonitors", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: key, format: "json" }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_13");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য (#1171): UptimeRobot-এ শুধু read tool ছিল — কভারেজ-গ্যাপ (৭টি
  // প্রোডাকশন সারফেসের ১টিই মনিটর করা হচ্ছিল) মানুষ ছাড়া ঠিক করার কোনো পথ ছিল না।
  // create_monitor খাঁটি সংযোজন (existing monitor-এ কোনো প্রভাব নেই) তাই HITL ছাড়াই,
  // ঠিক e2b.create_sandbox-এর মতো (destructiveHint: false)।
  server.tool(
    "uptimerobot.create_monitor",
    "Create a new UptimeRobot HTTP(S) monitor. Additive only — never touches an existing monitor.",
    {
      friendly_name: z.string().min(1),
      url: z.string().url(),
      interval: z.number().int().min(300).default(300).describe("Check interval in seconds (free tier minimum: 300)"),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ friendly_name, url, interval }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.UPTIMEROBOT_API_KEY;
        if (!key) throw new Error("UPTIMEROBOT_API_KEY not configured");
        const data = await httpJson("https://api.uptimerobot.com/v2/newMonitor", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            api_key: key,
            format: "json",
            friendly_name,
            url,
            type: 1, // HTTP(S)
            interval,
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_13b");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য (#1171): স্ট্যাটাস বদল (pause/resume) বিপরীতমুখী হলেও alerting
  // আচরণ বদলায়, আর delete অপরিবর্তনীয় (ইতিহাস হারায়) — তাই merge_pr-এর মতো
  // admin-এর নিচে সবসময় HITL। পুরনো/ডেড মনিটর সরাসরি delete না করে আগে pause
  // করার পরামর্শ দেওয়া হয় (reversible), delete এখনো সম্ভব explicit approval সহ।
  server.tool(
    "uptimerobot.set_monitor_status",
    "Pause, resume, or permanently delete an UptimeRobot monitor. Pause/resume are reversible; delete is not and requires HITL approval.",
    {
      monitor_id: z.number().int(),
      action: z.enum(["pause", "resume", "delete"]),
      approvalRequestId: z.string().optional().describe("For action=delete: an APPROVED request id from a prior call"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ monitor_id, action, approvalRequestId }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.UPTIMEROBOT_API_KEY;
        if (!key) throw new Error("UPTIMEROBOT_API_KEY not configured");

        if (action === "delete") {
          // বাংলা (#1296): approvalRequestId অবশ্যই ৪র্থ positional-এই যেতে হবে,
          // নইলে অনুমোদনের পরেও রিট্রাই কখনো আসল delete পর্যন্ত পৌঁছাবে না।
          // audit P1: same unreachable-pending fix + approval bound to monitor_id.
          const pending = await gateTargetedWrite(
            "uptimerobot",
            "delete_monitor",
            approvalTarget({ monitorId: monitor_id }),
            { monitorId: monitor_id, requestedBy: RequestContextStore.getRole() },
            approvalRequestId,
          );
          if (pending) {
            return ok(
              hitlPendingPayload(
                pending,
                { monitorId: monitor_id },
                "No monitor was deleted. " +
                  "Consider action='pause' instead — it is reversible and does not require approval.",
              ),
            );
          }
          const data = await httpJson("https://api.uptimerobot.com/v2/deleteMonitor", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ api_key: key, format: "json", id: monitor_id }),
          });
          return ok(data);
        }

        const data = await httpJson("https://api.uptimerobot.com/v2/editMonitor", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: key, format: "json", id: monitor_id, status: action === "pause" ? 0 : 1 }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_13c");
        return err(e);
      }
    }
  );

  // ── E2B Sandbox ──
  server.tool(
    "e2b.create_sandbox",
    "Create an E2B cloud code sandbox.",
    {
      templateID: z.string().optional(),
      timeout: z.number().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ templateID, timeout }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.E2B_API_KEY;
        if (!key) throw new Error("E2B_API_KEY not configured");
        const data = await httpJson("https://api.e2b.dev/sandboxes", {
          method: "POST",
          headers: {
            "X-API-Key": key,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            templateID: templateID ?? "base",
            ...(timeout ? { timeout } : {}),
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_14");
        return err(e);
      }
    }
  );

  // ── Cookies Pool Health Check ──
  server.tool(
    "cookies.check_pool",
    "Check whether configured cookie pool env vars are present and non-empty without exposing values.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      try {
        requireAgentOrAbove();
        const cookieKeys = [
          "AI_FLEET_COOKIES_ENC",
          "AI_FLEET_COOKIES_GZIP_B64",
          "SUPREMEAI_GEMINI_COOKIES",
          "SUPREMEAI_GEMINI_1PSID",
          "SUPREMEAI_GEMINI_3PSID",
        ];
        // বাংলা মন্তব্য: কুকি ভ্যালু প্রকাশ না করে শুধুমাত্র কনফিগারড ও ভ্যালিড কিনা তা চেক করা হচ্ছে।
        const results = cookieKeys.map((key) => {
          const val = (process.env[key] || "").trim();
          return {
            key,
            configured: val.length > 0,
            length: val.length,
          };
        });
        return ok({
          total: results.length,
          configuredCount: results.filter((r) => r.configured).length,
          cookies: results,
        });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_15");
        return err(e);
      }
    }
  );

  // ── E2B: Run Code in Sandbox ──
  server.tool(
    "e2b.run_code",
    "Execute code inside an existing E2B sandbox.",
    {
      sandboxId: z.string(),
      code: z.string(),
      language: z.enum(["python", "javascript", "bash"]).optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ sandboxId, code, language }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.E2B_API_KEY;
        if (!key) throw new Error("E2B_API_KEY not configured");
        const data = await httpJson(`https://api.e2b.dev/sandboxes/${encodeURIComponent(sandboxId)}/commands`, {
          method: "POST",
          headers: { "X-API-Key": key, "Content-Type": "application/json" },
          body: JSON.stringify({ cmd: language === "bash" ? code : `${language ?? "python"} -c ${JSON.stringify(code)}` }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_16");
        return err(e);
      }
    }
  );

  // ── Neon: Create & Delete Branch ──
  server.tool(
    "neon.create_branch",
    "Create a Neon Postgres branch for isolated testing.",
    {
      projectId: z.string().optional(),
      name: z.string().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ projectId, name }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.NEON_API_KEY;
        const pid = projectId || process.env.NEON_PROJECT_ID;
        if (!key || !pid) throw new Error("NEON_API_KEY or NEON_PROJECT_ID not configured");
        const data = await httpJson(`https://console.neon.tech/api/v2/projects/${pid}/branches`, {
          method: "POST",
          headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
          body: JSON.stringify({ branch: name ? { name } : {} }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_17");
        return err(e);
      }
    }
  );

  server.tool(
    "neon.delete_branch",
    "Delete a Neon Postgres branch.",
    {
      projectId: z.string().optional(),
      branchId: z.string(),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ projectId, branchId }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.NEON_API_KEY;
        const pid = projectId || process.env.NEON_PROJECT_ID;
        if (!key || !pid) throw new Error("NEON_API_KEY or NEON_PROJECT_ID not configured");
        const data = await httpJson(`https://console.neon.tech/api/v2/projects/${pid}/branches/${branchId}`, {
          method: "DELETE",
          headers: { Authorization: `Bearer ${key}` },
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_18");
        return err(e);
      }
    }
  );

  // ── Upstash Redis: Set & Delete Key ──
  server.tool(
    "redis.set_key",
    "Set a key-value pair in Upstash Redis via REST API.",
    {
      key: z.string(),
      value: z.string(),
      exSeconds: z.number().optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ key, value, exSeconds }) => {
      try {
        requireAgentOrAbove();
        const url = process.env.UPSTASH_REDIS_REST_URL;
        const token = process.env.UPSTASH_REDIS_REST_TOKEN;
        if (!url || !token) throw new Error("UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN not configured");
        const cmd = exSeconds ? ["SET", key, value, "EX", String(exSeconds)] : ["SET", key, value];
        const data = await httpJson(url, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
          body: JSON.stringify(cmd),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_19");
        return err(e);
      }
    }
  );

  server.tool(
    "redis.delete_key",
    "Delete a key from Upstash Redis via REST API.",
    { key: z.string() },
    { readOnlyHint: false, destructiveHint: true },
    async ({ key }) => {
      try {
        requireAgentOrAbove();
        const url = process.env.UPSTASH_REDIS_REST_URL;
        const token = process.env.UPSTASH_REDIS_REST_TOKEN;
        if (!url || !token) throw new Error("UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN not configured");
        const data = await httpJson(url, {
          method: "POST",
          headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
          body: JSON.stringify(["DEL", key]),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_20");
        return err(e);
      }
    }
  );

  // ── LaunchDarkly: Get & Toggle Flags ──
  server.tool(
    "launchdarkly.get_flags",
    "List LaunchDarkly feature flags for a project.",
    { projectKey: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async ({ projectKey }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.LAUNCHDARKLY_API_KEY;
        if (!key) throw new Error("LAUNCHDARKLY_API_KEY not configured");
        const data = await httpJson(`https://app.launchdarkly.com/api/v2/flags/${projectKey ?? "default"}`, {
          headers: { Authorization: key },
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_21");
        return err(e);
      }
    }
  );

  server.tool(
    "launchdarkly.toggle_flag",
    "Turn a LaunchDarkly feature flag on or off in an environment.",
    {
      projectKey: z.string().optional(),
      flagKey: z.string(),
      environmentKey: z.string(),
      enabled: z.boolean(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ projectKey, flagKey, environmentKey, enabled }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.LAUNCHDARKLY_API_KEY;
        if (!key) throw new Error("LAUNCHDARKLY_API_KEY not configured");
        const data = await httpJson(
          `https://app.launchdarkly.com/api/v2/flags/${projectKey ?? "default"}/${flagKey}`,
          {
            method: "PATCH",
            headers: { Authorization: key, "Content-Type": "application/json" },
            body: JSON.stringify({
              patch: [{ op: "replace", path: `/environments/${environmentKey}/on`, value: enabled }],
            }),
          }
        );
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_22");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য (#1172): LaunchDarkly-তে ৫টি সংযুক্ত ছিল শুধু ড্যাশবোর্ড-ডেমো
  // ফ্ল্যাগ (ld-example-*) — একটিও বাস্তব প্রোডাকশন কিল-সুইচ ছিল না, কারণ ফ্ল্যাগ
  // তৈরির কোনো টুলই ছিল না (শুধু get/toggle, create নয়)। খাঁটি সংযোজন
  // (বিদ্যমান ফ্ল্যাগে কোনো প্রভাব নেই) তাই uptimerobot.create_monitor-এর মতো
  // HITL ছাড়াই।
  server.tool(
    "launchdarkly.create_flag",
    "Create a new boolean LaunchDarkly feature flag (kind=boolean, variations true/false). Additive only — never touches an existing flag.",
    {
      projectKey: z.string().optional(),
      key: z.string().min(1),
      name: z.string().min(1),
      description: z.string().optional(),
      tags: z.array(z.string()).optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ projectKey, key: flagKey, name, description, tags }) => {
      try {
        requireAgentOrAbove();
        const apiKey = process.env.LAUNCHDARKLY_API_KEY;
        if (!apiKey) throw new Error("LAUNCHDARKLY_API_KEY not configured");
        const data = await httpJson(`https://app.launchdarkly.com/api/v2/flags/${projectKey ?? "default"}`, {
          method: "POST",
          headers: { Authorization: apiKey, "Content-Type": "application/json" },
          body: JSON.stringify({
            key: flagKey,
            name,
            ...(description ? { description } : {}),
            ...(tags && tags.length > 0 ? { tags } : {}),
            variations: [{ value: true, name: "On" }, { value: false, name: "Off" }],
            defaults: { onVariation: 0, offVariation: 1 },
          }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_22b");
        return err(e);
      }
    }
  );

  // ── Trigger.dev: Run Task ──
  server.tool(
    "trigger.run_task",
    "Trigger a background task in Trigger.dev.",
    {
      taskIdentifier: z.string(),
      payload: z.record(z.string(), z.unknown()).optional(),
    },
    { readOnlyHint: false, destructiveHint: false },
    async ({ taskIdentifier, payload }) => {
      try {
        requireAgentOrAbove();
        const key = process.env.TRIGGER_SECRET_KEY;
        if (!key) throw new Error("TRIGGER_SECRET_KEY not configured");
        const data = await httpJson(`https://api.trigger.dev/api/v1/tasks/${encodeURIComponent(taskIdentifier)}/trigger`, {
          method: "POST",
          headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
          body: JSON.stringify({ payload: payload ?? {} }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_23");
        return err(e);
      }
    }
  );

  // ── Supabase Storage: List Files ──
  server.tool(
    "supabase.storage_list",
    "List files in a Supabase Storage bucket.",
    {
      bucket: z.string(),
      prefix: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ bucket, prefix }) => {
      try {
        requireAgentOrAbove();
        const url = process.env.SUPABASE_URL;
        const key = process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_SERVICE_KEY;
        if (!url || !key) throw new Error("SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY not configured");
        const data = await httpJson(`${url.replace(/\/$/, "")}/storage/v1/object/list/${encodeURIComponent(bucket)}`, {
          method: "POST",
          headers: { apikey: key, Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
          body: JSON.stringify({ prefix: prefix ?? "", limit: 100 }),
        });
        return ok(data);
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_24");
        return err(e);
      }
    }
  );

  server.tool(
    "pr_queue.re_rank",
    "Agent-facing rank changer for config/pr_pipeline_queue.yaml (rules.yml :: pr_pipeline_policy.agent_re_rank_via_mcp). Promote/demote/move/add/remove a PR entry or mark it needs-fix — one call does the CAS write and best-effort queue:rank-N label sync so admins approve PRs in rank order. reason and agentId are mandatory (audit). বাংলা: scheduled sync manual order অক্ষত রাখে; নতুন PR শেষে যোগ হয়, level দিয়ে rank পুনরায় sort হয় না।",
    {
      action: z.enum(["promote", "demote", "set_position", "add", "remove", "set_status"]).describe("Rank operation to apply"),
      pr: z.number().int().positive().describe("PR number"),
      repo: z.enum(["supremeai", "supremeai-public", "supremeai-blood"]).optional().describe("Cross-repo dimension (default: supremeai)"),
      position: z.number().int().min(1).optional().describe("1-based target rank (set_position/add)"),
      level: z.number().int().min(1).max(3).optional().describe("Priority level 1/2/3 (add)"),
      lane: z.enum(["bridge", "agent", "owner-merge"]).optional().describe("Merge lane (add)"),
      status: z.enum(["open", "needs-fix", "blocked"]).optional().describe("Drain-gate status (set_status/add)"),
      fixNote: z.string().optional().describe("Required when status is needs-fix/blocked"),
      reason: z.string().min(3).describe("Mandatory audit reason for this rank change"),
      agentId: z.string().min(1).describe("Calling agent id (attribution)"),
    },
    { readOnlyHint: false, destructiveHint: true },
    async ({ action, pr, repo, position, level, lane, status, fixNote, reason, agentId }) => {
      try {
        requireAgentOrAbove();
        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
        if (!token) throw new Error("GITHUB_TOKEN / GH_TOKEN not configured");
        const ghHeaders = { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" };
        const queueUrl = `https://api.github.com/repos/${QUEUE_REPO}/contents/${QUEUE_PATH}`;
        // ১) SSOT পড়ো (কিউ-ফাইল সর্বদা QUEUE_REPO-র config/ এ থাকে)
        const current = await httpJson(queueUrl, { headers: ghHeaders }) as { sha?: unknown; content?: unknown; encoding?: unknown };
        const fileSha = typeof current?.sha === "string" ? current.sha : "";
        const encoded = typeof current?.content === "string" ? current.content : "";
        if (!fileSha || !encoded || current?.encoding !== "base64") throw new Error("pr_pipeline_queue.yaml unreadable from " + QUEUE_REPO);
        const raw = Buffer.from(encoded, "base64").toString("utf8");
        const { header, entries } = parsePrQueue(raw);
        // ১.৫) লাইভ-reconcile — merged/closed PR আর rank দখল করে রাখতে পারবে না।
        // প্রতিটি agent-কলই এই ধাপে কিউ self-heal করে, তাই স্টেল-র‍্যাঙ্ক সাফ করতে
        // আলাদা cron/scheduled-job দরকার নেই (2026-12-02: একই কমিটেড ফাইলে ২০টির
        // ১৯টি এন্ট্রি ১১+ ঘণ্টা আগে মার্জড ছিল, rank-1 একটি ভূত-PR দেখাচ্ছিল)।
        // fail-open: কোনো repo-র live-লিস্ট আনতে ব্যর্থ হলে সেই repo-র জন্য
        // reconcile skip হয় (null) — transient GitHub হিক্কাপ বৈধ re-rank কল আটকাবে না।
        const targetRepo = repo ?? "supremeai";
        const live: Record<string, Set<number> | null> = {};
        for (const r of KNOWN_REPOS) {
          try {
            const nums = new Set<number>();
            for (let page = 1; page <= 10; page += 1) {
              const batch = (await httpJson(
                `https://api.github.com/repos/Supremeai-bd/${r}/pulls?state=open&per_page=100&page=${page}`,
                { headers: ghHeaders },
              )) as Array<{ number?: unknown }>;
              if (!Array.isArray(batch) || batch.length === 0) break;
              for (const p of batch) if (typeof p?.number === "number") nums.add(p.number);
              if (batch.length < 100) break;
            }
            // এই কলই যে PR-কে 'add' করছে, সেটিকে auto-reconcile-এর 'add missing live PR'
            // ধাপ থেকে বাদ দাও — নইলে agent-এর নিজস্ব level/lane/reason হারিয়ে একটি
            // জেনেরিক auto-reconcile এন্ট্রি বসে যাবে এবং explicit add() duplicate-এ ব্যর্থ হবে।
            if (action === "add" && r === targetRepo) nums.delete(pr);
            live[r] = nums;
          } catch {
            live[r] = null;
          }
        }
        const { entries: reconciled, report: reconcileReport } = reconcileLiveQueue(entries, live);
        const previousRank = reconciled.findIndex((e) => e.pr === pr && e.repo === targetRepo) + 1;
        // ২) অপ প্রয়োগ + চুক্তি-যাচাই
        const next = applyPrQueueOp(reconciled, { action, pr, repo, position, level, lane, status, fixNote, reason, agentId });
        assertValidEntries(next);
        // ৩) CAS লেখো (stale-sha = 409 → স্পষ্ট-বার্তায় ব্যর্থ)
        const putBody = {
          message: `chore(queue): ${action} PR #${pr} (${repo ?? "supremeai"}) by ${agentId} — ${reason.slice(0, 140)} [agent:${agentId}]`,
          content: Buffer.from(serializePrQueue(header, next), "utf8").toString("base64"),
          sha: fileSha,
        };
        await httpJson(queueUrl, { method: "PUT", headers: { ...ghHeaders, "Content-Type": "application/json" }, body: JSON.stringify(putBody) });
        const newRank = next.findIndex((e) => e.pr === pr && e.repo === (repo ?? "supremeai")) + 1;
        // ৪) বেস্ট-এফোর্ট queue:rank-N label sync (rank-দৃশ্যমানতা; per-PR ব্যর্থতা গোটা-অপ ভাঙবে না)
        // বাংলা: আগে সব label পড়ি, তারপর planQueueLabels — needs-fix/blocked/admin-hold PR rank পায় না,
        // hold:owner-review কখনো মোছে না, rank ক্রমিক (CI sync-এর সাথে একই নিয়ম)।
        let labelsSynced = false;
        try {
          const org = QUEUE_REPO.split("/")[0];
          const existing: Array<string[] | null> = []; // null = পড়া ব্যর্থ
          for (const e of next) {
            try {
              const got = await httpJson(`https://api.github.com/repos/${org}/${e.repo}/issues/${e.pr}/labels`, { headers: ghHeaders }) as Array<{ name?: unknown }>;
              existing.push(Array.isArray(got) ? got.map((l) => (typeof l?.name === "string" ? l.name : "")).filter(Boolean) : []);
            } catch {
              existing.push(null);
            }
          }
          const planned = planQueueLabels(next, existing.map((x) => x ?? []));
          for (let i = 0; i < next.length; i += 1) {
            const e = next[i];
            const issueLabelsUrl = `https://api.github.com/repos/${org}/${e.repo}/issues/${e.pr}/labels`;
            try {
              // বাংলা: label পড়া ব্যর্থ হলে (existing খালি) লেখা নয় — নইলে অজানা hold label মুছে যেত।
              if (existing[i] === null) {
                console.warn(`[pr-queue] labels unreadable for ${e.repo}#${e.pr} — skip write`);
                continue;
              }
              await httpJson(issueLabelsUrl, { method: "PUT", headers: { ...ghHeaders, "Content-Type": "application/json" }, body: JSON.stringify({ labels: planned[i] }) });
              for (const label of planned[i].filter((n) => n.startsWith("queue:"))) {
                await httpJson(`https://api.github.com/repos/${org}/${e.repo}/labels`, { method: "POST", headers: { ...ghHeaders, "Content-Type": "application/json" }, body: JSON.stringify({ name: label, color: "1d76db" }) });
              }
            } catch (err) {
              // বাংলা: এই-PR-এর label sync ব্যর্থ → পরের-এন্ট্রি, তবে লগসহ (নীরব নয়)।
              console.warn(`[pr-queue] label sync failed for ${e.repo}#${e.pr}: ${err instanceof Error ? err.name : "error"}`);
            }
          }
          labelsSynced = true;
        } catch (err) {
          // বাংলা: বেস্ট-এফোর্ট — labelsSynced=false থেকেই সৎ ফলাফল যায়, আর কারণ লগে থাকে।
          console.warn(`[pr-queue] label sync aborted: ${err instanceof Error ? err.name : "error"}`);
        }
        return ok({
          action, pr, repo: repo ?? "supremeai",
          previousRank: previousRank > 0 ? previousRank : null,
          newRank: newRank > 0 ? newRank : null,
          queueSize: next.length,
          queue: next.map((e, i) => ({ rank: i + 1, pr: e.pr, repo: e.repo, level: e.level, lane: e.lane, status: e.status })),
          labelsSynced,
          reconciled: reconcileReport,
        });
      } catch (e) {
  console.error(e instanceof Error ? e.name : "error_25");
        return err(e);
      }
    }
  );

  // বাংলা মন্তব্য: Issue #1058 — Supremeai-bd স্কোপড ইস্যু লাইফসাইকেল টুলস (RBAC + MCP annotations সহ)
  const ghIssueReq = async (repo: string, owner: string, issueNum: number, suffix: string, method: string, payload: unknown) => {
    requireAgentOrAbove();
    const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
    if (!token) throw new Error("GITHUB_TOKEN is not configured");
    const headers = { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": "SupremeAI-Control-Tower/1.0" };
    const baseUrl = `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;
    if (method === "PATCH" && suffix === "" && payload && typeof payload === "object" && "labels" in payload) {
      const patch = payload as Record<string, unknown>;
      if (!Array.isArray(patch.labels)) throw new Error("Issue labels must be an array");
      // বাংলা: owner-action queue label migration admin review ছাড়া নয়।
      if (!((repo === "supremeai" && issueNum === 966) || (repo === "supremeai-public" && issueNum === 425))) {
        patch.labels = await prepareIssueLabels(patch.labels, baseUrl, headers);
      }
    }
    return httpJson(`${baseUrl}/issues/${issueNum}${suffix}`, {
      method,
      headers,
      body: JSON.stringify(payload),
    });
  };
  const issueRepoSchema = z.enum(["supremeai", "supremeai-public", "supremeai-blood"]).optional().default("supremeai");
  const issueOwnerSchema = z.literal("Supremeai-bd").optional().default("Supremeai-bd");

  server.tool(
    "github.comment_issue",
    "Post a comment on a GitHub issue in supremeai or supremeai-public.",
    { issue_number: z.number().int().positive(), body: z.string().min(1), repo: issueRepoSchema, owner: issueOwnerSchema },
    { readOnlyHint: false, destructiveHint: false },
    async ({ issue_number, body, repo, owner }) => {
      try { return ok(await ghIssueReq(repo, owner, issue_number, "/comments", "POST", { body })); } catch (e) { return err(e); }
    },
  );

  server.tool(
    "github.edit_issue",
    "Edit title, body, or labels on a GitHub issue in supremeai or supremeai-public.",
    { issue_number: z.number().int().positive(), title: z.string().min(1).optional(), body: z.string().optional(), labels: z.array(z.string()).optional(), repo: issueRepoSchema, owner: issueOwnerSchema },
    { readOnlyHint: false, destructiveHint: false },
    async ({ issue_number, title, body, labels, repo, owner }) => {
      try {
        const patch: Record<string, unknown> = {};
        if (title !== undefined) patch.title = title;
        if (body !== undefined) patch.body = body;
        if (labels !== undefined) patch.labels = labels;
        return ok(await ghIssueReq(repo, owner, issue_number, "", "PATCH", patch));
      } catch (e) { return err(e); }
    },
  );

  server.tool(
    "github.close_issue",
    "Close a GitHub issue with optional state_reason (completed or not_planned) and optional comment.",
    { issue_number: z.number().int().positive(), state_reason: z.enum(["completed", "not_planned"]).optional().default("completed"), comment: z.string().optional(), repo: issueRepoSchema, owner: issueOwnerSchema },
    { readOnlyHint: false, destructiveHint: true },
    async ({ issue_number, state_reason, comment, repo, owner }) => {
      try {
        if (comment && comment.trim()) await ghIssueReq(repo, owner, issue_number, "/comments", "POST", { body: comment });
        return ok(await ghIssueReq(repo, owner, issue_number, "", "PATCH", { state: "closed", state_reason }));
      } catch (e) { return err(e); }
    },
  );
}

