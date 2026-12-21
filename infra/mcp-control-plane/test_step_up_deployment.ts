/**
 * #1135 ফেজ ২ + audit fix 2026-12-07 — ২য় স্তরের authentication-এর deployment-সত্য।
 *
 * যে দুটো bug এই টেস্ট পিন করে (দুটোই লাইভ কোডে ছিল):
 *   ১. `step_up.ts` শুধু `MCP_ADMIN_TOTP_SECRET` পড়ত, কিন্তু render.yaml/.env.example-এ
 *      deployment-নাম `SUPREMEAI_ADMIN_TOTP_SECRET` — ফলে production-এ gate নীরবে OFF।
 *   ২. role ladder পাঁচ জায়গায় আলাদা ছিল; admin/supremeadmin mint-ই করা যেত না।
 *
 * চুক্তি:
 *   • তিনটে env-নামের যেকোনো একটা হলেই enforcement ON (canonical আগে)।
 *   • কোনো secret নেই / REQUIRED=false → সৎভাবে OFF (নীরব নয় — boot report দেখায়)।
 *   • মিন্টেবল ল্যাডার হুবহু viewer/agent/admin/supremeadmin; alias ⇒ viewer।
 *   • admin/supremeadmin = privileged ⇒ ২য় স্তর লাগবে; agent/viewer লাগবে না।
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { createChecker } from "./test-assert.js";

const SECRET = "JBSWY3DPEHPK3PXP";
const T0 = 1_700_000_000_000;

const checker = createChecker();
const check = checker.check.bind(checker);

const { generateTotpCode } = await import("./src/policy/totp.js");
const { hasActiveStepUp, isStepUpEnforced, resetStepUpStateForTests, stepUpBootReport, verifyStepUpCode } =
  await import("./src/policy/step_up.js");
const roles = await import("./src/policy/roles.js");

const stepOf = (ms: number) => Math.floor(ms / 1000 / 30);
const codeAt = (ms: number) => generateTotpCode(SECRET, stepOf(ms));

// ── অংশ ১: env নামের SSOT ────────────────────────────────────────────────────
console.log("\n── A. secret env resolution ──");
for (const name of ["MCP_ADMIN_TOTP_SECRET", "SUPREMEAI_ADMIN_TOTP_SECRET", "ADMIN_TOTP_SECRET"]) {
  for (const other of ["MCP_ADMIN_TOTP_SECRET", "SUPREMEAI_ADMIN_TOTP_SECRET", "ADMIN_TOTP_SECRET"]) {
    delete process.env[other];
  }
  delete process.env.MCP_ADMIN_TOTP_REQUIRED;
  process.env[name] = SECRET;
  check(`${name} একা থাকলেই enforcement ON`, isStepUpEnforced() === true);
  resetStepUpStateForTests();
  const verified = verifyStepUpCode("env-check", codeAt(T0), T0);
  check(`${name} দিয়ে বৈধ কোড যাচাই হয়`, verified.ok === true, verified);
}

// canonical নাম আগে (deployment-এ যা সেট করা) — Tower-নাম থাকলেও এটাই ব্যবহৃত
delete process.env.MCP_ADMIN_TOTP_SECRET;
delete process.env.ADMIN_TOTP_SECRET;
process.env.SUPREMEAI_ADMIN_TOTP_SECRET = SECRET;
const report = stepUpBootReport();
check("boot report canonical env দেখায়", report.secretFrom === "SUPREMEAI_ADMIN_TOTP_SECRET", report);
check("boot report enforced=true", report.enforced === true && report.breakGlass === false, report);

// কোনো secret নেই → সৎভাবে OFF (fail-closed, কিন্তু silent নয়)
delete process.env.SUPREMEAI_ADMIN_TOTP_SECRET;
const noSecret = stepUpBootReport();
check("secret নেই → enforced=false", noSecret.enforced === false && noSecret.secretFrom === null, noSecret);

// break-glass স্পষ্ট
process.env.SUPREMEAI_ADMIN_TOTP_SECRET = SECRET;
process.env.MCP_ADMIN_TOTP_REQUIRED = "false";
check("REQUIRED=false → break-glass স্পষ্ট বলা হয়", stepUpBootReport().breakGlass === true);
delete process.env.MCP_ADMIN_TOTP_REQUIRED;

// ── অংশ ২: ৪-স্তর role ladder ────────────────────────────────────────────────
console.log("\n── B. 4-tier role ladder ──");
check(
  "ল্যাডার হুবহু viewer/agent/admin/supremeadmin",
  roles.ROLE_LADDER.length === 4 &&
    roles.ROLE_LADDER[0] === "viewer" &&
    roles.ROLE_LADDER[1] === "agent" &&
    roles.ROLE_LADDER[2] === "admin" &&
    roles.ROLE_LADDER[3] === "supremeadmin",
  roles.ROLE_LADDER,
);
check("admin ও supremeadmin privileged", roles.isPrivilegedRole("admin") && roles.isPrivilegedRole("supremeadmin"));
check("viewer ও agent privileged নয়", !roles.isPrivilegedRole("viewer") && !roles.isPrivilegedRole("agent"));
check("legacy alias canonical হয় viewer-এ", roles.canonicalRole("repo_viewer") === "viewer" && roles.canonicalRole("restricted_viewer") === "viewer");
check("অজানা role → null (fail-closed)", roles.canonicalRole("godmode") === null && roles.canonicalRole(undefined) === null);

// mint-সক্ষমতা: আগে মিন্টেবল এনুমে supremeadmin ছিল না — সেটাই regression guard
const storeRoleSrc = readFileSync(join(import.meta.dirname ?? ".", "src/policy/client-registry.store.ts"), "utf8");
check("DB row role validation ল্যাডার SSOT দিয়ে", storeRoleSrc.includes("canonicalRole(row.role) !== row.role"));

// ── অংশ ৩: privileged gate-এ step-up-এর প্রভাব ──────────────────────────────
console.log("\n── C. privileged mutation needs step-up ──");
process.env.SUPREMEAI_ADMIN_TOTP_SECRET = SECRET;
delete process.env.MCP_ADMIN_TOTP_REQUIRED;
resetStepUpStateForTests();

check("privileged denial rule: grant ছাড়া admin ⇒ denied", roles.isPrivilegedRole("admin") && !hasActiveStepUp("cl_new"));
const okCode = verifyStepUpCode("cl_new", codeAt(T0), T0);
check("valid TOTP ⇒ grant জারি", okCode.ok === true && hasActiveStepUp("cl_new", T0 + 1000) === true, okCode);
check("grant থাকলে admin ⇒ allowed", roles.isPrivilegedRole("admin") && hasActiveStepUp("cl_new", T0 + 1000));
check("agent role-এ step-up দরকার নেই", !roles.isPrivilegedRole("agent"));

// ── অংশ ৪: HTTP surface-এ gate সত্যিই wired ────────────────────────────────
console.log("\n── D. wiring guards (no silent drift) ──");
// বাংলা মন্তব্য: /clients route এখন src/http/client_routes.ts-এ — wiring guard পুরো HTTP surface পড়ে।
const httpDir = join(import.meta.dirname ?? ".", "src/http");
const httpSrc = [join(import.meta.dirname ?? ".", "src/http_server.ts"), ...readdirSync(httpDir).filter((f) => f.endsWith(".ts")).map((f) => join(httpDir, f))]
  .map((f) => readFileSync(f, "utf8"))
  .join("\n");
check("admin-only route-এ step-up gate আছে", httpSrc.includes("step_up_required"));
check("HTTP /clients role validation ল্যাডার থেকে", httpSrc.includes("ROLE_LADDER as readonly string[]"));
check("purono ৩-role literal আর নেই", !/\["viewer", "agent", "admin"\]/.test(httpSrc));

const clientToolsSrc = readFileSync(join(import.meta.dirname ?? ".", "src/tools/client.tools.ts"), "utf8");
check("client.register privileged gate করে", /privilegedMutationDenial\("client\.register"\)/.test(clientToolsSrc));
check("client.set_role privileged gate করে", /privilegedMutationDenial\("client\.set_role"\)/.test(clientToolsSrc));
check("client.rotate_token privileged gate করে", /privilegedMutationDenial\("client\.rotate_token"\)/.test(clientToolsSrc));
check("mint/promote audit হয়", clientToolsSrc.includes('operation: "admin"'));

const storeSrc = readFileSync(join(import.meta.dirname ?? ".", "src/policy/client-registry.store.ts"), "utf8");
check("Supabase upsert token_prefix পাঠায় (NOT NULL drift)", storeSrc.includes("token_prefix: record.tokenHash.slice(0, 12)"));

console.log(`\n=== ২য় স্তরের auth + ৪-tier ladder: ${checker.passed} passed ===`);
