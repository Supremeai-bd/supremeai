/**
 * Task-wise step-up gate (owner directive 2026-12-15)।
 *
 * বাংলা মন্তব্য: authentication = DB-তে name+role (সব রোলের জন্য)। Authority
 * = রোল। কিন্তু admin/supremeadmin-এর **privileged কাজ**ে (যেগুলো viewer/agent
 * পারে না — minRole rank > 1) ২য় যাচাই বাধ্যতামূলক: TOTP বা pre-set WhatsApp/
 * Telegram OTP। viewer/agent-এর অনুমোদিত কাজে কোনো ২য় যাচাই নেই — admin সেগুলো
 * করলেও নয়।
 *
 * Enforcement চালু যখন step-up secret কনফিগার্ড (`isStepUpEnforced()`) —
 * break-glass (`MCP_ADMIN_TOTP_REQUIRED=false`) বা secret-অনুপস্থিতিতে গেট
 * নীরবে বন্ধ নয়: `stepUpBootReport` boot-এ সেটা স্পষ্ট বলে।
 */
import { roleRank, type UserRole } from "./auth.context.js";
import { hasActiveStepUp, isStepUpEnforced, STEP_UP_FALLBACK_PRINCIPAL } from "./step_up.js";

/** minRole rank > agent মানে কাজটি viewer/agent-এর পক্ষে বন্ধ — তাই step-up লাগবে। */
export function taskRequiresStepUp(minRole: UserRole): boolean {
  return roleRank(minRole) > 1;
}

export interface TaskStepUpOptions {
  /** কাজ/টুলের নাম — denial বার্তায় যায়। */
  toolName: string;
  /** কাজের ন্যূনতম রোল (গেট ইতিমধ্যে যেটা পরীক্ষা করে)। */
  minRole: UserRole;
  /** কলারের রোল। */
  role: UserRole;
  /** কলারের client/slot id — grant-এর principal key (না থাকলে env-operator lane)। */
  clientId?: string;
}

/**
 * Task-wise gate পরীক্ষা। ফল: `null` = অনুমোদিত, অন্যথায় denial বার্তা
 * (`step_up_required` code সহ — কলার জানবে কী করতে হবে)।
 *
 * ধারা: রোল-গেট আলাদা (সেটা আগে reject করে); এখানে শুধু ওই কাজ যা
 * admin-tier — তার ২য় যাচাই। viewer/agent-টাস্কে কখনো denial নয়।
 */
export function taskStepUpDenial(options: TaskStepUpOptions): string | null {
  const { toolName, minRole, role, clientId } = options;
  if (!taskRequiresStepUp(minRole)) return null;
  if (roleRank(role) < roleRank(minRole)) return null;
  if (!isStepUpEnforced()) return null;
  const principal = clientId ?? STEP_UP_FALLBACK_PRINCIPAL;
  if (hasActiveStepUp(principal)) return null;
  return (
    `step_up_required: '${toolName}' is an admin-tier task — 2nd verification needed. ` +
    `Present 'x-mcp-step-up' with a current TOTP code, or a WhatsApp/Telegram OTP (request via POST /step-up/otp, then send 'x-mcp-step-up-channel').`
  );
}
