/**
 * User-login credential verification (owner directive 2026-12-15, চূড়ান্ত):
 *   "already user login er somoy email and password check kore normal user or
 *    admin decide kora hoy ... admin = (email + password)"
 *
 * বাংলা মন্তব্য: admin/supremeadmin-এর পরিচয়-যাচাই **user login-এর একই
 * credential** — `email` + `password`। যাচাইকারী একমাত্র store = Supabase Auth
 * (`POST /auth/v1/token?grant_type=password`), যেটাই core API-র
 * `POST /auth/login` (`core/api/routes/auth.py`) `sign_in_with_password`
 * কল করে। আলাদা কোনো password store/যাচাই নেই — সেটাই SSOT।
 *
 * normal/admin সিদ্ধান্তও login-এর নিয়মেই (core-এর AUDIT-SEC-1 সংশোধন অনুযায়ী):
 *   - server-writable `app_metadata.role` (`admin` / `master_admin`),
 *   - অথবা `ADMIN_EMAILS` allowlist,
 * user-writable `user_metadata` কখনো বিশ্বাস হয় না (privilege escalation বন্ধ)।
 */
import { env } from "../lib/env.js";

export type UserLoginRole = "admin" | "master_admin" | "user";

export type UserLoginVerdict =
  | { ok: true; email: string; loginRole: UserLoginRole }
  | { ok: false; reason: "not-configured" | "invalid-credentials" | "store-unreachable" };

function adminEmailAllowlist(): Set<string> {
  return new Set(
    (process.env.ADMIN_EMAILS ?? "")
      .split(",")
      .map((e) => e.trim().toLowerCase())
      .filter(Boolean),
  );
}

/**
 * email + password যাচাই (user-login-এর একই Supabase auth store)।
 * Fail-closed: env না থাকলে / store অপ্রাপ্ত হলে / credential ভুল হলে ok:false —
 * কখনো নীরব অনুমোদন নয়।
 */
export async function verifyUserLoginCredential(
  email: string,
  password: string,
): Promise<UserLoginVerdict> {
  const url = env.supabase.url.replace(/\/+$/, "");
  const key = env.supabase.serviceRoleKey || env.supabase.anonKey;
  const cleanEmail = email.trim().toLowerCase();
  if (!url || !key || !cleanEmail || !password) return { ok: false, reason: "not-configured" };

  try {
    const res = await fetch(`${url}/auth/v1/token?grant_type=password`, {
      method: "POST",
      headers: { apikey: key, "Content-Type": "application/json" },
      body: JSON.stringify({ email: cleanEmail, password }),
      signal: AbortSignal.timeout(10_000),
    });
    if (res.status === 400 || res.status === 401 || res.status === 403) {
      return { ok: false, reason: "invalid-credentials" };
    }
    if (!res.ok) return { ok: false, reason: "store-unreachable" };
    const body = (await res.json()) as {
      user?: { app_metadata?: Record<string, unknown>; email?: string };
    };
    if (!body.user) return { ok: false, reason: "invalid-credentials" };

    // core login-এর একই নিয়ম: শুধু app_metadata (server-writable) + ADMIN_EMAILS।
    const metaRole = body.user.app_metadata?.role;
    const isAdminMeta = metaRole === "admin" || metaRole === "master_admin";
    const inAllowlist = adminEmailAllowlist().has(cleanEmail);
    const loginRole: UserLoginRole =
      metaRole === "master_admin" || (isAdminMeta && metaRole === "master_admin")
        ? "master_admin"
        : isAdminMeta || inAllowlist
          ? "admin"
          : "user";
    return { ok: true, email: cleanEmail, loginRole };
  } catch {
    return { ok: false, reason: "store-unreachable" };
  }
}

/**
 * Registry row role ↔ login role সঙ্গতি (SSOT-overlap = hard cut):
 * `supremeadmin` row → login-এ `master_admin`; `admin` row → `admin`/`master_admin`।
 */
export function loginRoleSatisfiesRow(rowRole: string, loginRole: UserLoginRole): boolean {
  if (rowRole === "supremeadmin") return loginRole === "master_admin";
  return loginRole === "admin" || loginRole === "master_admin";
}
