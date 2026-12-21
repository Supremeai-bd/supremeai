/**
 * Test: Capability Lanes SSOT mapping (Rule 12 / Step 1).
 * Verifies the RBAC role → capability lanes SSOT, separation-of-duties,
 * and fail-closed behavior.
 */
import {
  CAPABILITY_LANES,
  ROLE_LANES_DEFAULT,
  canAccessLane,
  lanesForRole,
  separationOfDutiesViolation,
  laneMappingHealth,
  getRoleLanesSync,
} from "./src/policy/capability-lanes.js";

let passed = 0;
let failed = 0;
function assert(cond: boolean, msg: string) {
  if (cond) { passed++; }
  else { failed++; console.error(`❌ FAIL: ${msg}`); }
}

// ── 5 capability lanes preserved ─────────────────────────────────────────
assert(CAPABILITY_LANES.length === 5, "5 capability lanes defined");
assert(CAPABILITY_LANES.includes("diagnostician"), "diagnostician lane present");
assert(CAPABILITY_LANES.includes("planner"), "planner lane present");
assert(CAPABILITY_LANES.includes("learner"), "learner lane present");
assert(CAPABILITY_LANES.includes("remediator"), "remediator lane present");
assert(CAPABILITY_LANES.includes("verifier"), "verifier lane present");

// ── SSOT mapping: role → lanes ───────────────────────────────────────────
// viewer: read-only diagnosis only
assert(lanesForRole("viewer").includes("diagnostician"), "viewer → diagnostician");
assert(!lanesForRole("viewer").includes("remediator"), "viewer cannot remediate");
assert(!lanesForRole("viewer").includes("verifier"), "viewer cannot verify");

// agent: can remediate but NOT verify (separation-of-duties)
assert(lanesForRole("agent").includes("remediator"), "agent → remediator");
assert(lanesForRole("agent").includes("planner"), "agent → planner");
assert(lanesForRole("agent").includes("learner"), "agent → learner");
assert(!lanesForRole("agent").includes("verifier"), "agent CANNOT verify (SoD)");

// admin + supremeadmin: all 5 lanes
assert(lanesForRole("admin").length === 5, "admin → all 5 lanes");
assert(lanesForRole("supremeadmin").length === 5, "supremeadmin → all 5 lanes");

// ── canAccessLane ────────────────────────────────────────────────────────
assert(canAccessLane("agent", "remediator"), "agent can access remediator lane");
assert(!canAccessLane("agent", "verifier"), "agent cannot access verifier lane");
assert(canAccessLane("admin", "verifier"), "admin can access verifier lane");
assert(canAccessLane("viewer", "diagnostician"), "viewer can access diagnostician lane");

// ── separation-of-duties guard ──────────────────────────────────────────
const agentSod = separationOfDutiesViolation("agent");
assert(agentSod.remediates === true, "agent remediates");
assert(agentSod.verifies === false, "agent does not verify");
assert(agentSod.violation === false, "agent SoD OK (no violation)");

const adminSod = separationOfDutiesViolation("admin");
assert(adminSod.remediates === true, "admin remediates");
assert(adminSod.verifies === true, "admin verifies");
assert(adminSod.violation === true, "admin SoD violation (intentional — admin is omni)");

// ── fail-closed: unknown role → empty (deny all lanes) ───────────────────
assert(lanesForRole("unknown_role").length === 0, "unknown role → empty (fail-closed)");
assert(!canAccessLane("unknown_role", "diagnostician"), "unknown role denied");

// ── health ──────────────────────────────────────────────────────────────
const health = laneMappingHealth();
assert(Object.keys(health).length >= 6, "health covers all roles");
assert(health["agent"] !== undefined, "health has agent entry");

// ── default mapping integrity ────────────────────────────────────────────
for (const role of Object.keys(ROLE_LANES_DEFAULT) as (keyof typeof ROLE_LANES_DEFAULT)[]) {
  const lanes = getRoleLanesSync(role);
  for (const lane of lanes) {
    assert(CAPABILITY_LANES.includes(lane as never), `${role} lane "${lane}" is valid`);
  }
}

console.log(`\n${failed === 0 ? "✅" : "❌"} Capability Lanes SSOT: ${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
