/**
 * `/mcp/<name>` named-agent path (owner directive 2026-12-11).
 *
 * Simple name-only auth means the URL name IS the identity: `/mcp/<name>` must be
 * exactly equivalent to `/mcp?client=<name>`. This module owns the one decision
 * that made the two doors disagree — whether the name is a real durable row — so
 * `http_server.ts` (a shrink-only monolith) stays a thin dispatcher.
 *
 * Contract:
 *   • a verbatim-invalid name is a 400;
 *   • an unknown name under simple auth is a clear 404 `simple_auth_unknown_name`
 *     (not a downstream transport error);
 *   • with a credential present the store-backed identity wins, exactly as before.
 */
import { getStableClientByName, refreshRegistryFromStore, resolveClientByName, type ExternalClient } from "../policy/client-registry.js";
import { isSimpleNameAuthEnabled } from "../lib/simple_name_auth.js";

/**
 * `/mcp/<name>` + no credential → the `?client=<name>` door, without inventing a
 * second identity rule. The resolver then decides unknown/inactive/privileged.
 */
export function withClientParam(rawUrl: string | undefined, name: string): string {
  const url = new URL(rawUrl ?? "/mcp", "http://localhost");
  if (!url.searchParams.get("client")) url.searchParams.set("client", name);
  return url.pathname + url.search;
}

export function hasPresentedCredential(req: { headers: Record<string, unknown> }): boolean {
  return Boolean(String(req.headers.authorization ?? "").trim());
}

export type NamedPathResolution =
  | { ok: true; identity: string; record: ExternalClient; nameOnly: boolean }
  | { ok: false; status: number; body: Record<string, unknown> };

export async function resolveNamedAgentPath(
  name: string,
  req: { headers: Record<string, unknown> },
): Promise<NamedPathResolution> {
  const nameOnly = isSimpleNameAuthEnabled() && !hasPresentedCredential(req);
  // বাংলা মন্তব্য (#2256 permanent sync): DB-তে নাম/role যোগ করলে boot-ছাড়াও কাজ করবে —
  // name-only door আগে store-backed refresh (১৫-সেকেন্ড staleness window; local store =
  // no-op) ডাকে, তারপর memory resolve করে। store অচল হলে memory fallback চলবে
  // (#610 guest-behaviour-এর সাথে সামঞ্জস্য); privileged checks আগের মতোই
  // fail-closed থাকে (Invariant 5)।
  if (nameOnly) {
    await refreshRegistryFromStore();
  }
  const durable = nameOnly ? resolveClientByName(name).record : undefined;
  if (nameOnly && !durable) {
    return {
      ok: false,
      status: 404,
      body: {
        error: `No client named '${name}' is registered — create it with POST /clients {name, role}`,
        code: "simple_auth_unknown_name",
      },
    };
  }
  const record = getStableClientByName(name) ?? durable;
  if (!record) return { ok: false, status: 404, body: { error: "Agent identity is not registered" } };
  return { ok: true, identity: name, record, nameOnly };
}
