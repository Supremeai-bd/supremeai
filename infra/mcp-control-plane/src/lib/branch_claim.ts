/**
 * #1099 (multi-agent hardening) — Branch Ownership Lock (branch-claim registry).
 *
 * বাংলা মন্তব্য: লাইভ-প্রমাণিত বাগ-ক্লাস — দুই এজেন্ট একই ব্রাঞ্চে পুশ করতে গিয়ে
 * HTTP 409 (CAS-conflict) খায়; কারণ Tower-এ ব্রাঞ্চ-মালিকানার কোনো ধারণাই ছিল না।
 * এই রেজিস্ট্রি Tower-ইনস্ট্যান্স-মেমরিতে (branch → agentId, TTL) লক রাখে:
 *   - `github.create_branch` সফল হলে কলার-এজেন্টের নামে ক্লেইম বসে;
 *   - `github.push_file` অন্য জীবিত ক্লেইম পেলে স্পষ্ট বার্তায় বাধা দেয়
 *     (regression রোধ — এজেন্টরা এখনো স্বাধীনে কাজ করতে পারে: agentId না দিলে
 *     বা নিজের ক্লেইম হলে বা মেয়াদোত্তীর্ণ হলে সবসময় অনুমোদিত);
 *   - একই এজেন্টের প্রতি-পুশ ক্লেইম-রিনিউ (lease-কিপিং রাইট)।
 * ইন-মেমরি সীমাবদ্ধতা সচেতন (deploy-এ রিসেট — #1063-ক্লাস): ভুল-ব্লক কখনোই নয়,
 * শুধু রেস-প্রতিরোধ; মাল্টি-ইনস্ট্যান্স সিঙ্ক পরবর্তী ধাপে Redis-এ।
 */

const DEFAULT_TTL_MS = 120 * 60 * 1000; // ২ ঘণ্টা — ক্লেইম-লিজ (৩০-মিনিট ইস্যু-লিজের চেয়ে বড় ইচ্ছাকৃত)

interface BranchClaim {
  agentId: string;
  claimedAt: number;
  expiresAt: number;
}

const claimsByBranch = new Map<string, BranchClaim>();

function normalizeBranch(branch: string): string {
  return branch.replace(/^refs\/heads\//, "").trim();
}

export function claimBranch(branch: string, agentId: string, ttlMs: number = DEFAULT_TTL_MS): BranchClaim {
  const key = normalizeBranch(branch);
  const who = String(agentId || "").trim();
  if (!key) throw new Error("branch name is required for a branch claim");
  if (!who) throw new Error("agentId is required for a branch claim");
  const now = Date.now();
  const claim: BranchClaim = { agentId: who, claimedAt: now, expiresAt: now + Math.max(60_000, ttlMs) };
  claimsByBranch.set(key, claim);
  return { ...claim };
}

export function getBranchClaim(branch: string): BranchClaim | undefined {
  const claim = claimsByBranch.get(normalizeBranch(branch));
  if (claim && claim.expiresAt <= Date.now()) {
    // বাংলা মন্তব্য: মেয়াদোত্তীর্ণ ক্লেইম স্বয়ংক্রিয়-মুক্ত — বাধা কখনো স্থায়ী নয়
    claimsByBranch.delete(normalizeBranch(branch));
    return undefined;
  }
  return claim ? { ...claim } : undefined;
}

export function releaseBranch(branch: string, agentId?: string): boolean {
  const key = normalizeBranch(branch);
  const claim = claimsByBranch.get(key);
  if (!claim) return false;
  if (agentId && claim.agentId !== String(agentId).trim()) return false;
  claimsByBranch.delete(key);
  return true;
}

export function assertBranchWriteAllowed(branch: string, agentId?: string, ttlMs: number = DEFAULT_TTL_MS): {
  allowed: true;
  renewed: boolean;
  claim?: BranchClaim;
} {
  const key = normalizeBranch(branch);
  const existing = getBranchClaim(key);
  const who = String(agentId || "").trim();
  if (!existing) return { allowed: true, renewed: false };
  if (!who) return { allowed: true, renewed: false }; // বাংলা: পরিচয়হীন লিগ্যাসি-কলার কখনো ব্লক নয়
  if (existing.agentId === who) {
    // বাংলা: নিজের ক্লেইম — প্রতি-পুশে রিনিউ (lease-কিপিং রাইট)
    const claim = claimBranch(key, who, ttlMs);
    return { allowed: true, renewed: true, claim };
  }
  throw new Error(
    `Branch ownership conflict: '${key}' is claimed by agent '${existing.agentId}' until ` +
      `${new Date(existing.expiresAt).toISOString()} (multi-agent guard, issue #1099). ` +
      `Create your own branch via github.create_branch (e.g. 'agent/${who}-<slug>') — never write to another agent's branch.`,
  );
}

/**
 * বাংলা (২০২৬-১২-৩০, plan P2-11): লাইভ claim-এর তালিকা (read-only visibility) —
 * এজেন্ট নিজে/অন্যের claim দেখে conflict এড়াতে পারে আগেই। মেয়াদোত্তীর্ণগুলো
 * এখানেও prune হয় (getBranchClaim-এর একই নিয়ম)।
 */
export function listBranchClaims(): Array<{
  branch: string;
  agentId: string;
  claimedAt: string;
  expiresAt: string;
}> {
  const now = Date.now();
  const out: Array<{ branch: string; agentId: string; claimedAt: string; expiresAt: string }> = [];
  for (const [branch, claim] of claimsByBranch.entries()) {
    if (claim.expiresAt <= now) {
      claimsByBranch.delete(branch);
      continue;
    }
    out.push({
      branch,
      agentId: claim.agentId,
      claimedAt: new Date(claim.claimedAt).toISOString(),
      expiresAt: new Date(claim.expiresAt).toISOString(),
    });
  }
  return out.sort((a, b) => a.branch.localeCompare(b.branch));
}

/** টেস্ট-হুক: পুরো রেজিস্ট্রি খালি (প্রতি-টেস্ট আইসোলেশন)। */
export function resetBranchClaims(): void {
  claimsByBranch.clear();
}
