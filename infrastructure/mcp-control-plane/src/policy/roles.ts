/**
 * Role ladder SSOT (4-tier, owner-approved 2026-12-07).
 *
 * বাংলা মন্তব্য: এই ফাইলটাই Tower-এর একমাত্র রোল-ল্যাডার সত্য। আগে role enum
 * পাঁচ জায়গায় আলাদা করে লেখা ছিল — tower tool (`client.tools.ts`), HTTP
 * `/clients`, পাইথন hub, DB CHECK — ফলে `admin`/`supremeadmin` mint-ই করা
 * যাচ্ছিল না (schema ডাকে ৪টা, API দেয় ৩টা)। এখন সবাই এখান থেকেই পড়বে।
 *
 *   ১. viewer       (rank 0) — শুধু public/safe read-only (health, status)
 *   ২. agent        (rank 1) — work-claim, bridge submit, repo read, tool execute
 *   ৩. admin        (rank 2) — infra, deploy, client/tenant management  → TOTP step-up
 *   ৪. supremeadmin (rank 3) — secret rotation, kill-switch, policy    → TOTP step-up
 *
 * `repo_viewer` / `restricted_viewer` শুধু ব্যাকওয়ার্ড-কম্প্যাট alias (rank 0),
 * নতুন কাউকে দেওয়ার জন্য নয় — তাই মিন্টেবল ল্যাডারে ওরা নেই।
 */

/** মিন্টেবল ৪-স্তর ল্যাডার (কোনো alias নেই) — API/UI/DB সবখানে এটাই বৈধ। */
export const ROLE_LADDER = ["viewer", "agent", "admin", "supremeadmin"] as const;
export type LadderRole = (typeof ROLE_LADDER)[number];

/** Legacy alias → canonical role। এরা rank 0-এর viewer। */
export const LEGACY_ROLE_ALIASES = ["repo_viewer", "restricted_viewer"] as const;

export const ROLE_LADDER_LABELS: Readonly<Record<LadderRole, string>> = {
  viewer: "Viewer — read-only public surface",
  agent: "Agent — autonomous work, repo read, tool execute",
  admin: "Admin — infrastructure & client management (TOTP step-up required)",
  supremeadmin: "Supreme admin — secrets, kill-switch, policy (TOTP step-up required)",
};

/** এই rank বা তার উপরে হলে privileged = ২য় স্তরের authentication বাধ্যতামূলক। */
export const PRIVILEGED_ROLE_RANK = 2;

export const PRIVILEGED_ROLES: readonly LadderRole[] = ["admin", "supremeadmin"];

export function isLadderRole(value: unknown): value is LadderRole {
  return typeof value === "string" && (ROLE_LADDER as readonly string[]).includes(value);
}

/** alias সহ যেকোনো বৈধ role → canonical ladder role; অজানা হলে null (fail-closed)। */
export function canonicalRole(value: unknown): LadderRole | null {
  if (isLadderRole(value)) return value;
  if (typeof value === "string" && (LEGACY_ROLE_ALIASES as readonly string[]).includes(value)) {
    return "viewer";
  }
  return null;
}

/** রোল কি privileged (admin বা supremeadmin)? — step-up দরকার কি না। */
export function isPrivilegedRole(value: unknown): boolean {
  return value === "admin" || value === "supremeadmin";
}
