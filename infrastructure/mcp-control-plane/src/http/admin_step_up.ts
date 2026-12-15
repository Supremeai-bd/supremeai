/**
 * Admin-endpoint step-up resolution (owner directive 2026-12-11, extracted from
 * `http_server.ts` to keep that shrink-only monolith from growing).
 *
 * The registry is the owner's provisioning surface: he holds the admin TOTP
 * secret but no `MCP_ADMIN_KEY` env var. So a valid `x-mcp-totp` code must open
 * `POST /clients` — otherwise "name + role in the DB is enough" has no door to
 * create the names through. Verification, replay guard and expiry are unchanged
 * (a bad/stale code grants nothing); this only decides WHICH decision is taken.
 */
import { verifyStepUpAny } from "../policy/step_up.js";

export interface PresentedStepUp {
  /** `x-mcp-step-up` — a TOTP/OTP code presented as a step-up grant. */
  stepUp: string;
  /** `x-mcp-totp` — the same code presented for admin-only HTTP routes. */
  totp: string;
  /** `x-mcp-step-up-channel` — "whatsapp" | "telegram" when the code came from a
   *  pre-set channel OTP (owner directive 2026-12-15); empty = TOTP (default). */
  channel: string;
}

export function readPresentedStepUp(headers: Record<string, unknown>): PresentedStepUp {
  return {
    stepUp: String(headers["x-mcp-step-up"] ?? "").trim(),
    totp: String(headers["x-mcp-totp"] ?? "").trim(),
    channel: String(headers["x-mcp-step-up-channel"] ?? "").trim().toLowerCase(),
  };
}

/** `env-admin-key` is the principal for the env-key / TOTP-only operator lane. */
export const ENV_ADMIN_PRINCIPAL = "env-admin-key";

export function stepUpPrincipalFor(options: {
  clientId?: string;
  isGlobalAdmin: boolean;
  presented: PresentedStepUp;
  verify: (principal: string, code: string, channel?: string) => { ok: boolean };
}): string | undefined {
  const { clientId, isGlobalAdmin, presented, verify } = options;
  const existing = clientId ?? (isGlobalAdmin ? ENV_ADMIN_PRINCIPAL : undefined);
  const code = presented.totp || presented.stepUp;
  if (existing || !code) return existing;
  return verify(ENV_ADMIN_PRINCIPAL, code, presented.channel || undefined).ok ? ENV_ADMIN_PRINCIPAL : undefined;
}

/**
 * বাংলা (owner directive 2026-12-15): রিকোয়েস্টের step-up প্রসঙ্গ এক জায়গায় —
 * TOTP বা pre-set WhatsApp/Telegram OTP (`x-mcp-step-up` + `x-mcp-step-up-channel`)।
 * পেশ করা কোড এখানেই যাচাই হয়ে স্বল্পমেয়াদি grant জারি করে (fire-and-forget)।
 */
export function resolveStepUpContext(options: {
  headers: Record<string, unknown>;
  clientId?: string;
  isGlobalAdmin: boolean;
}): {
  presented: PresentedStepUp;
  stepUpPrincipal: string | undefined;
  verifyWithChannel: (principal: string, code: string, channel?: string) => { ok: boolean };
} {
  const presented = readPresentedStepUp(options.headers);
  const verifyWithChannel = (principal: string, code: string, channel?: string): { ok: boolean } =>
    verifyStepUpAny(principal, code, (channel as "whatsapp" | "telegram" | undefined) ?? "totp");
  const stepUpPrincipal = stepUpPrincipalFor({
    clientId: options.clientId,
    isGlobalAdmin: options.isGlobalAdmin,
    presented,
    verify: verifyWithChannel,
  });
  if (stepUpPrincipal && presented.stepUp) {
    void verifyWithChannel(stepUpPrincipal, presented.stepUp, presented.channel || undefined);
  }
  return { presented, stepUpPrincipal, verifyWithChannel };
}

/** Does the presented material satisfy the production `MCP_API_KEY`-absent gate? */
export function presentedStepUpSatisfiesGate(presented: PresentedStepUp, enforced: boolean): boolean {
  return Boolean(presented.stepUp || presented.totp) && enforced;
}

/**
 * Admin-only route gate (#698 + owner directive 2026-12-11, extracted from the
 * shrink-only `http_server.ts`).
 *
 * Two rules, both fail-closed:
 *   1. production + admin route + no env key configured → 503, UNLESS the caller
 *      presented a current TOTP (a code is strictly stronger than a static key);
 *   2. the registry provisioning surface (`/clients`, `/agent-identities`) is
 *      reachable with a verified step-up even when no bearer key exists —
 *      otherwise "name + role in the DB" would have no door to create names.
 */
export function isAdminOnlyRoute(pathname: string): boolean {
  return (
    pathname.startsWith("/approve") ||
    pathname.startsWith("/approvals") ||
    pathname.startsWith("/clients") ||
    pathname.startsWith("/agent-identities") ||
    pathname.startsWith("/autonomy/kill") ||
    pathname.startsWith("/tenants")
  );
}

export function isAdminTierRoute(pathname: string): boolean {
  return pathname.startsWith("/clients") || pathname.startsWith("/agent-identities");
}

export function adminGateDenial(options: {
  nodeEnv: string | undefined;
  adminOnlyRoute: boolean;
  hasApiKey: boolean;
  hasAdminKey: boolean;
  stepUpSatisfiesGate: boolean;
}): { status: number; body: { error: string } } | null {
  const { nodeEnv, adminOnlyRoute, hasApiKey, hasAdminKey, stepUpSatisfiesGate } = options;
  if (nodeEnv === "production" && adminOnlyRoute && !hasApiKey && !hasAdminKey && !stepUpSatisfiesGate) {
    return {
      status: 503,
      body: { error: "MCP_API_KEY is required in production (or send a current admin TOTP in 'x-mcp-step-up')" },
    };
  }
  return null;
}
