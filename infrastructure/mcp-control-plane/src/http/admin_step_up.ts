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

export interface PresentedStepUp {
  /** `x-mcp-step-up` — a TOTP code presented as a step-up grant. */
  stepUp: string;
  /** `x-mcp-totp` — the same code presented for admin-only HTTP routes. */
  totp: string;
}

export function readPresentedStepUp(headers: Record<string, unknown>): PresentedStepUp {
  return {
    stepUp: String(headers["x-mcp-step-up"] ?? "").trim(),
    totp: String(headers["x-mcp-totp"] ?? "").trim(),
  };
}

/** `env-admin-key` is the principal for the env-key / TOTP-only operator lane. */
export const ENV_ADMIN_PRINCIPAL = "env-admin-key";

export function stepUpPrincipalFor(options: {
  clientId?: string;
  isGlobalAdmin: boolean;
  presented: PresentedStepUp;
  verify: (principal: string, code: string) => { ok: boolean };
}): string | undefined {
  const { clientId, isGlobalAdmin, presented, verify } = options;
  const existing = clientId ?? (isGlobalAdmin ? ENV_ADMIN_PRINCIPAL : undefined);
  if (existing || !presented.totp) return existing;
  return verify(ENV_ADMIN_PRINCIPAL, presented.totp).ok ? ENV_ADMIN_PRINCIPAL : undefined;
}

/** Does the presented material satisfy the production `MCP_API_KEY`-absent gate? */
export function presentedStepUpSatisfiesGate(presented: PresentedStepUp, enforced: boolean): boolean {
  return Boolean(presented.stepUp || presented.totp) && enforced;
}
