/**
 * Task-wise step-up OTP request route (owner directive 2026-12-15)।
 *
 * বাংলা মন্তব্য: `POST /step-up/otp {"channel":"telegram"|"whatsapp"}` —
 * admin/supremeadmin নাম-authenticated কলারের pre-set চ্যানেলে ৬-অঙ্কের OTP
 * পাঠায় (`policy/otp_channels.ts`)। কোড কখনো echo হয় না; কলার তারপর সেই কোড
 * `x-mcp-step-up` + `x-mcp-step-up-channel` হেডারে পেশ করে privileged কাজ চালায়।
 *
 * গেট: রোল rank >= 2 (admin/supremeadmin)। OTP ইস্যু করাই হলো ২য়-ফ্যাক্টর
 * অর্জনের পথ — তাই এই রুটে step-up চাওয়া হয় না (তবে name-authenticated
 * admin হতে হবে; অজ্ঞাত নাম 401-ই থাকে)।
 */
import { roleRank } from "../policy/auth.context.js";
import { issueChannelOtp } from "../policy/otp_channels.js";
import { type RouteContext, readUtf8Body, readJsonObjectBody } from "./common.js";

export async function handleStepUpRoutes(ctx: RouteContext): Promise<boolean> {
  const { req, res, pathname, role } = ctx;
  if (pathname !== "/step-up/otp" || req.method !== "POST") return false;

  if (!role || roleRank(role) < 2) {
    res.writeHead(403, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    res.end(JSON.stringify({ error: "step_up_otp_admin_only — admin/supremeadmin role required" }));
    return true;
  }

  readUtf8Body(req, (body) => {
    void (async () => {
      const input = readJsonObjectBody(body);
      const channel = String(input.channel ?? "").trim().toLowerCase();
      const principal = ctx.client?.id ?? "env-admin-key";
      const result = await issueChannelOtp(principal, channel);
      res.writeHead(result.ok ? 200 : 400, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(
        JSON.stringify(
          result.ok
            ? { ok: true, channel, expiresInSec: Number(process.env.MCP_STEP_UP_OTP_TTL_S ?? 300) }
            : { ok: false, error: `step_up_otp_${result.reason ?? "failed"}` },
        ),
      );
    })();
  });
  return true;
}
