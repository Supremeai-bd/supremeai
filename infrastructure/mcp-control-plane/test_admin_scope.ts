import assert from "node:assert/strict";
import { requireAdminScope } from "./src/tools/admin-scope.js";

// #2295: requireAdminScope used to grant `tenant-admin` for ANY non-empty
// adminToken string — presence was the whole check. These cases pin the
// fixed contract: global admin (session) or a genuinely verified tenant token.

// 1. No token, no global-admin session → deny (unchanged).
let r = requireAdminScope();
assert.equal(r.ok, false, "no token must deny");

// 2. Garbage token, default verifier (tenant registry unconfigured in tests)
//    → deny. THE #2295 hole: this used to return ok:true.
r = requireAdminScope("totally-made-up-token");
assert.equal(r.ok, false, "presence alone must not grant admin (#2295)");

// 3. Injected verifier rejects → deny.
r = requireAdminScope("some-token", { verify: () => undefined });
assert.equal(r.ok, false, "verifier rejection must deny");

// 4. Injected verifier accepts → tenant-admin.
r = requireAdminScope("good-token", {
  verify: (tenantId, token) =>
    tenantId === "tenant_default" && token === "good-token" ? { id: tenantId } : undefined,
});
assert.equal(r.ok, true, "verified tenant token must allow");
assert.equal(r.actor, "tenant-admin");

// 5. tenantId is routed to the verifier (default = tenant_default).
r = requireAdminScope("tok", {
  tenantId: "tenant_other",
  verify: (tenantId) => (tenantId === "tenant_other" ? { id: tenantId } : undefined),
});
assert.equal(r.ok, true, "custom tenantId reaches the verifier");
r = requireAdminScope("tok", { tenantId: "tenant_other", verify: (tenantId) => (tenantId === "tenant_default" ? { id: tenantId } : undefined) });
assert.equal(r.ok, false, "token for another tenant must not match");

// 6. Verifier/store failure → fail-closed deny (never grants).
r = requireAdminScope("tok", {
  verify: () => {
    throw new Error("registry store down");
  },
});
assert.equal(r.ok, false, "verifier failure must fail closed");

console.log("Admin scope tests passed");
