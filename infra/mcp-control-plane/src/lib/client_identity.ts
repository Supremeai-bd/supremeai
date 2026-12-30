import type { IncomingMessage } from "node:http";

/**
 * Client identity helpers (single-rule consolidation 2026-12-30).
 *
 * The old auto-register module (guest creation for any connecting AI) is
 * REMOVED: a client enters the Tower only when its name matches an ACTIVE
 * registry (DB) record — no record, no access, no guest row. What remains
 * here is only name/IP extraction; authorization lives in
 * `policy/slot-verification.ts` (entry) + `dynamic/tool-access-policy.ts`
 * (role → tool set).
 */

const NAMED_CLIENT_RE = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/;

export function isValidClientName(name: string): boolean {
  return NAMED_CLIENT_RE.test(name);
}

/**
 * Extracts a validated named-client identity from a raw request URL.
 * Returns `null` when the URL is absent, has no `client` query param, or the
 * value fails sanitization.
 */
export function namedClientFromUrl(rawUrl: string | undefined | null): { name: string; id: string } | null {
  if (!rawUrl) return null;
  let parsed: URL;
  try {
    parsed = new URL(rawUrl, "https://tower.invalid");
  } catch (err) {
    console.error(err instanceof Error ? err.name : "error");
    return null;
  }
  const name = parsed.searchParams.get("client")?.trim() ?? "";
  if (!name || !isValidClientName(name)) return null;
  return { name, id: `named_${name}` };
}

/** Real client IP behind Render/Cloudflare proxies (one definition). */
export function clientIpFor(req: IncomingMessage): string {
  const forwarded = req.headers["x-forwarded-for"];
  if (typeof forwarded === "string" && forwarded.trim()) {
    return forwarded.split(",")[0].trim();
  }
  return req.socket.remoteAddress ?? "unknown";
}
