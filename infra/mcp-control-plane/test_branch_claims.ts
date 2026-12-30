// বাংলা মন্তব্য (২০২৬-১২-৩০, plan P2-11): branch-claim visibility — লাইভ claim
// তালিকা (read-only), agentId filter, মেয়াদোত্তীর্ণ prune, viewer-এ fail-closed।
import assert from "node:assert/strict";
import { registerIntegrationTools } from "./src/tools/integrations.tools.js";
import { captureTools } from "./test_integration_harness.js";
import { claimBranch, listBranchClaims, resetBranchClaims } from "./src/lib/branch_claim.js";
import { RequestContextStore, type RequestContext, type UserRole } from "./src/policy/auth.context.js";

const runAs = <T>(role: UserRole, fn: () => Promise<T>): Promise<T> =>
  RequestContextStore.run({ role, authenticated: true } as RequestContext, fn);

async function main(): Promise<void> {
  const handlers = await captureTools(registerIntegrationTools as Parameters<typeof captureTools>[0]);
  const branchClaims = handlers.get("github.branch_claims")!;
  assert.ok(branchClaims, "github.branch_claims must be registered");

  resetBranchClaims();
  try {
    // empty registry → honest empty list
    const empty = await runAs("agent", () => branchClaims({}));
    assert.equal(empty.isError, undefined, empty.content[0]?.text);
    assert.equal(JSON.parse(empty.content[0].text).count, 0);

    claimBranch("agent/alpha-fix", "agent-a");
    claimBranch("feature/beta-thing", "agent-b");
    claimBranch("refs/heads/agent/gamma", "agent-a");

    const all = listBranchClaims();
    assert.deepEqual(
      all.map((c) => c.branch),
      ["agent/alpha-fix", "agent/gamma", "feature/beta-thing"],
      "normalized + sorted live claims",
    );

    const res = await runAs("agent", () => branchClaims({}));
    const data = JSON.parse(res.content[0].text);
    assert.equal(data.count, 3);
    assert.ok(data.claims.every((c: { expiresAt: string }) => typeof c.expiresAt === "string"));

    const own = await runAs("agent", () => branchClaims({ agentId: "agent-a" }));
    const ownData = JSON.parse(own.content[0].text);
    assert.equal(ownData.count, 2, "agentId filter narrows to own claims");
    assert.ok(ownData.claims.every((c: { agentId: string }) => c.agentId === "agent-a"));

    // expired claims prune (time-travel) — 2h TTL পেরোলেই তালিকা থেকে বাদ
    const realNow = Date.now;
    try {
      Date.now = () => realNow() + 3 * 60 * 60 * 1000;
      assert.deepEqual(listBranchClaims(), [], "expired claims are pruned from the listing");
    } finally {
      Date.now = realNow;
    }

    // viewer fail-closed (requireAgentOrAbove)
    const viewer = await runAs("viewer", () => branchClaims({}));
    assert.equal(viewer.isError, true);
    assert.match(viewer.content[0].text, /Forbidden/);

    console.log("github.branch_claims visibility (offline handler) PASS");
  } finally {
    resetBranchClaims();
  }
}

main().then(
  () => process.exit(0),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
