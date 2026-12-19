import assert from "node:assert/strict";

/**
 * Task-wise step-up + channel OTP + user-login credential contract suite
 * (owner directive 2026-12-15): admin-tier কাজে ২য় যাচাই (TOTP বা pre-set
 * WhatsApp/Telegram OTP); viewer/agent-অনুমোদিত কাজে কোনো যাচাই নেই;
 * admin/supremeadmin-এর পরিচয় = user-login credential (email+password)।
 */

process.env.SUPREMEAI_ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXP"; // enforced ON
delete process.env.MCP_ADMIN_TOTP_REQUIRED;
delete process.env.MCP_STEPUP_WHATSAPP_TOKEN;
delete process.env.MCP_STEPUP_WHATSAPP_TO;
delete process.env.MCP_STEPUP_WHATSAPP_PHONE_ID;
process.env.MCP_STEPUP_TELEGRAM_BOT_TOKEN = "test-token";
process.env.MCP_STEPUP_TELEGRAM_CHAT_ID = "42";

const { taskStepUpDenial, taskRequiresStepUp } = await import("./src/policy/task_step_up.js");
const {
  issueStepUpGrant,
  verifyStepUpAny,
  hasActiveStepUp,
  resetStepUpStateForTests,
  STEP_UP_FALLBACK_PRINCIPAL,
} = await import("./src/policy/step_up.js");
const { issueChannelOtp, verifyChannelOtp, resetOtpChannelsForTests } = await import(
  "./src/policy/otp_channels.js"
);
const { loginRoleSatisfiesRow, verifyUserLoginCredential } = await import("./src/policy/user_login_auth.js");
const { userLoginCredentialsFromRequest } = await import("./src/policy/slot-verification.js");

let passed = 0;
async function check(name: string, fn: () => void | Promise<void>): Promise<void> {
  try {
    await fn();
    passed += 1;
    console.log(`  ok - ${name}`);
  } catch (err) {
    console.error(`  NOT OK - ${name}`);
    console.error(err);
    process.exitCode = 1;
  }
}

resetStepUpStateForTests();
resetOtpChannelsForTests();

await check("taskRequiresStepUp: viewer/agent false, admin-tier true", () => {
  assert.equal(taskRequiresStepUp("viewer"), false);
  assert.equal(taskRequiresStepUp("agent"), false);
  assert.equal(taskRequiresStepUp("admin"), true);
  assert.equal(taskRequiresStepUp("supremeadmin"), true);
});

await check("taskStepUpDenial: viewer/agent minRole never demands step-up", () => {
  assert.equal(taskStepUpDenial({ toolName: "t", minRole: "viewer", role: "viewer", clientId: "p0" }), null);
  assert.equal(taskStepUpDenial({ toolName: "t", minRole: "agent", role: "admin", clientId: "p0" }), null);
});

await check("taskStepUpDenial: admin-tier without grant is denied with step_up_required", () => {
  const denial = taskStepUpDenial({ toolName: "deploy", minRole: "admin", role: "admin", clientId: "p1" });
  assert.ok(denial && denial.includes("step_up_required"));
});

await check("taskStepUpDenial: an active grant unblocks the admin-tier task", () => {
  issueStepUpGrant("p1");
  assert.equal(taskStepUpDenial({ toolName: "deploy", minRole: "admin", role: "admin", clientId: "p1" }), null);
  assert.equal(hasActiveStepUp("p1"), true);
  // fallback principal (no clientId) works the same way
  issueStepUpGrant(STEP_UP_FALLBACK_PRINCIPAL);
  assert.equal(taskStepUpDenial({ toolName: "deploy", minRole: "admin", role: "supremeadmin" }), null);
});

await check("taskStepUpDenial: break-glass MCP_ADMIN_TOTP_REQUIRED=false is honest OFF", () => {
  process.env.MCP_ADMIN_TOTP_REQUIRED = "false";
  try {
    assert.equal(taskStepUpDenial({ toolName: "deploy", minRole: "admin", role: "admin", clientId: "p2" }), null);
  } finally {
    delete process.env.MCP_ADMIN_TOTP_REQUIRED;
  }
});

await check("otp channels: unknown/unconfigured channels fail closed", async () => {
  assert.deepEqual(await issueChannelOtp("p3", "sms", async () => true), { ok: false, reason: "unknown-channel" });
  assert.deepEqual(await issueChannelOtp("p3", "whatsapp", async () => true), {
    ok: false,
    reason: "not-configured",
  });
  assert.deepEqual(verifyChannelOtp("p3", "telegram", "123456"), { ok: false, reason: "no-otp" });
});

await check("otp channels: issue→verify is single-use, TTL-bound and attempt-bound", async () => {
  let sent = "";
  const sender = async (_channel: string, code: string) => {
    sent = code;
    return true;
  };
  const issue = await issueChannelOtp("p4", "telegram", sender);
  assert.deepEqual(issue, { ok: true });
  assert.match(sent, /^\d{6}$/);

  assert.deepEqual(verifyChannelOtp("p4", "telegram", "000000"), { ok: false, reason: "invalid-code" });
  assert.deepEqual(verifyChannelOtp("p4", "telegram", sent), { ok: true });
  // single-use: সফল হলেই কোড মুছে যায়
  assert.deepEqual(verifyChannelOtp("p4", "telegram", sent), { ok: false, reason: "no-otp" });
});

await check("otp channels: expiry and too-many-attempts", async () => {
  let sent = "";
  const sender = async (_c: string, code: string) => {
    sent = code;
    return true;
  };
  const t0 = 1_700_000_000_000;
  await issueChannelOtp("p5", "telegram", sender, t0);
  assert.deepEqual(verifyChannelOtp("p5", "telegram", sent, t0 + 400_000), { ok: false, reason: "expired" });

  await issueChannelOtp("p6", "telegram", sender, t0);
  for (let i = 0; i < 5; i += 1) verifyChannelOtp("p6", "telegram", "000000", t0);
  assert.deepEqual(verifyChannelOtp("p6", "telegram", sent, t0), { ok: false, reason: "too-many-attempts" });
});

await check("verifyStepUpAny: channel OTP success issues the step-up grant", async () => {
  resetStepUpStateForTests();
  resetOtpChannelsForTests();
  let sent = "";
  const sender = async (_c: string, code: string) => {
    sent = code;
    return true;
  };
  await issueChannelOtp("p7", "telegram", sender);
  const verdict = verifyStepUpAny("p7", sent, "telegram");
  assert.equal(verdict.ok, true);
  assert.equal(verdict.method, "telegram");
  assert.equal(hasActiveStepUp("p7"), true);
  assert.equal(taskStepUpDenial({ toolName: "deploy", minRole: "admin", role: "admin", clientId: "p7" }), null);
});

await check("verifyStepUpAny: TOTP path never grants on a wrong code", () => {
  resetStepUpStateForTests();
  const verdict = verifyStepUpAny("p8", "000000", "totp");
  assert.equal(verdict.ok, false);
  assert.equal(hasActiveStepUp("p8"), false);
});

await check("loginRoleSatisfiesRow: row/login role mapping is strict", () => {
  assert.equal(loginRoleSatisfiesRow("supremeadmin", "master_admin"), true);
  assert.equal(loginRoleSatisfiesRow("supremeadmin", "admin"), false);
  assert.equal(loginRoleSatisfiesRow("admin", "admin"), true);
  assert.equal(loginRoleSatisfiesRow("admin", "master_admin"), true);
  assert.equal(loginRoleSatisfiesRow("admin", "user"), false);
});

await check("userLoginCredentialsFromRequest: Basic and header paths", () => {
  const basic = Buffer.from("admin@x.io:s3cret:pw").toString("base64");
  assert.deepEqual(
    userLoginCredentialsFromRequest({ headers: { authorization: `Basic ${basic}` } } as never),
    { email: "admin@x.io", password: "s3cret:pw" },
  );
  assert.deepEqual(
    userLoginCredentialsFromRequest({
      headers: { "x-mcp-user-email": " a@b.io ", "x-mcp-user-password": "pw" },
    } as never),
    { email: "a@b.io", password: "pw" },
  );
  assert.equal(userLoginCredentialsFromRequest({ headers: {} } as never), undefined);
});

await check("verifyUserLoginCredential: fail-closed when the store is not configured", async () => {
  delete process.env.SUPABASE_URL;
  const verdict = await verifyUserLoginCredential("a@b.io", "pw");
  assert.equal(verdict.ok, false);
  if (!verdict.ok) assert.equal(verdict.reason, "not-configured");
});

console.log(`\ntest_step_up_channels: ${passed} checks passed`);
