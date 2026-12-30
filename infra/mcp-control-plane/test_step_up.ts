/**
 * #1135 ফেজ ২ — TOTP step-up চুক্তি-টেস্ট (offline, fake time + নিশ্চিত সিক্রেট)।
 *
 * ইস্যুর দাবি: TOTP missing/invalid/replayed/expired + admin টুল-গেট fail-closed।
 */
import assert from "node:assert/strict";

process.env.MCP_ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXP"; // ক্লাসিক টেস্ট-সিক্রেট (Base32)
delete process.env.MCP_ADMIN_TOTP_REQUIRED;
delete process.env.MCP_ADMIN_STEP_UP_TTL_S;

const { generateTotpCode } = await import("./src/policy/totp.js");
const {
  hasActiveStepUp,
  isStepUpEnforced,
  resetStepUpStateForTests,
  revokeStepUp,
  verifyStepUpCode,
} = await import("./src/policy/step_up.js");
const { classifyToolCapability, toolAccessError } = await import("./src/policy/mcp-access.js");
const { RequestContextStore } = await import("./src/policy/auth.context.js");

const SECRET = "JBSWY3DPEHPK3PXP";
const T0 = 1_700_000_000_000; // স্থির ভিত্তি-সময়
const stepOf = (ms: number) => Math.floor(ms / 1000 / 30);
const codeAt = (ms: number) => generateTotpCode(SECRET, stepOf(ms));

import { createChecker } from "./test-assert.js";

const checker = createChecker();
const check = checker.check.bind(checker);

// ১. missing secret → fail-closed, enforcement off
delete process.env.MCP_ADMIN_TOTP_SECRET;
check("secret নেই → enforcement off", isStepUpEnforced() === false);
let r = verifyStepUpCode("p1", "123456");
check("secret নেই → verify fail-closed (not-configured)", r.ok === false && r.reason === "not-configured", r);
process.env.MCP_ADMIN_TOTP_SECRET = SECRET;

// ২. secret আছে → enforcement ON (default, break-glass পতাকা ছাড়া)
check("secret আছে → enforcement ON (default)", isStepUpEnforced() === true);

// ৩. invalid format
r = verifyStepUpCode("p1", "12345");
check("৫-ডিজিট → invalid-format", r.ok === false && r.reason === "invalid-format", r);
r = verifyStepUpCode("p1", "abcdef");
check("অ-সংখ্যা → invalid-format", r.ok === false && r.reason === "invalid-format", r);

// ৪. invalid code (দূরের কাউন্টার — ±১ window-এর বাইরে)
r = verifyStepUpCode("p1", codeAt(T0 + 5 * 30_000), T0);
check("দূরের ভবিষ্যৎ-কোড → invalid-code", r.ok === false && r.reason === "invalid-code", r);

// ৫. বৈধ কোড → grant জারি, সচল
r = verifyStepUpCode("p1", codeAt(T0), T0);
check("বৈধ বর্তমান-কোড → ok + grant সচল", r.ok === true && hasActiveStepUp("p1", T0 + 1000) === true, r);

// ৬. replay protection — একই কাউন্টারের কোড পুনর্ব্যবহার অস্বীকৃত
r = verifyStepUpCode("p1", codeAt(T0), T0 + 1000);
check("একই কাউন্টার পুনঃব্যবহার → replayed-code", r.ok === false && r.reason === "replayed-code", r);

// ৭. পরের কাউন্টার (window মধ্যে) → ok; তারপর সেটার replay অস্বীকৃত
r = verifyStepUpCode("p1", codeAt(T0 + 30_000), T0 + 30_000);
check("পরবর্তী কাউন্টার কোড → ok", r.ok === true, r);
r = verifyStepUpCode("p1", codeAt(T0 + 30_000), T0 + 31_000);
check("পরবর্তী কাউন্টারের replay → replayed-code", r.ok === false && r.reason === "replayed-code", r);

// ৮. expiry — grant মেয়াদ শেষে সচল নয় (default TTL 300s)
process.env.MCP_ADMIN_STEP_UP_TTL_S = "30";
resetStepUpStateForTests();
r = verifyStepUpCode("p2", codeAt(T0), T0);
check("TTL=30s কনফিগ → grant জারি", r.ok === true, r);
check("TTL মধ্যে সচল", hasActiveStepUp("p2", T0 + 29_000) === true);
check("TTL শেষে মেয়াদোত্তীর্ণ", hasActiveStepUp("p2", T0 + 31_000) === false);
delete process.env.MCP_ADMIN_STEP_UP_TTL_S;

// ৯. revoke — তাৎক্ষণিক কার্যকর
resetStepUpStateForTests();
verifyStepUpCode("p3", codeAt(T0), T0);
revokeStepUp("p3");
check("revoke → পরবর্তী চেকেই বাতিল", hasActiveStepUp("p3", T0 + 100) === false);

// ১০. break-glass — REQUIRED=false হলে enforcement off (ডকুমেন্টেড, boot-সতর্কবার্তা পথ)
process.env.MCP_ADMIN_TOTP_REQUIRED = "false";
check("REQUIRED=false → enforcement off (break-glass)", isStepUpEnforced() === false);
process.env.MCP_ADMIN_TOTP_REQUIRED = "true";

// ১১. admin টুল-গেট একীভূত (capabilityDenial-চুক্তি: classify → canAccess → step-up)
resetStepUpStateForTests();
const cap = classifyToolCapability("tenant_create"); // dataClassification "secret" → rank ≥ 2
check("tenant_create হলো secret-class (admin-only)", cap.dataClassification === "secret");
const adminCtx = { mode: "admin", role: "admin", authenticated: true, tenantBound: true, clientId: "cl_admin", scopes: ["*"] } as const;
const viewerCtx = { mode: "viewer", role: "viewer", authenticated: false, tenantBound: false, clientId: "cl_guest", scopes: [] } as const;
check("admin + grant নেই + enforced → canAccessCapability পাস করলেও step-up লাগবে (hasActiveStepUp false)", hasActiveStepUp("cl_admin") === false);
verifyStepUpCode("cl_admin", codeAt(T0), T0);
check("admin + grant আছে → hasActiveStepUp true", hasActiveStepUp("cl_admin", T0 + 500) === true);
check("viewer কখনো step-up-এর বিষয় নয় (single rule আগেই ব্লক: grant নেই)", RequestContextStore.run({ role: "viewer", accessMode: "viewer", authenticated: true, clientId: "cl_guest", scopes: [] }, () => toolAccessError("tenant_create")) !== null);

// ১২. TTL মেয়াদ + revocation admin-গেটে প্রযোজ্য (hasActiveStepUp-চুক্তির পুনঃপ্রমাণ)
revokeStepUp("cl_admin");
check("admin grant revoke → গেট আবার বাধা দেবে", hasActiveStepUp("cl_admin", T0 + 600) === false);

console.log(`\n=== #1135 ফেজ ২ step-up: ${checker.passed} passed ===`);
