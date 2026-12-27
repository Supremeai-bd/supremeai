import type { IncomingMessage } from "node:http";
import {
  approveClient,
  clientCredentialId,
  clientMatchesToken,
  defaultClientScopes,
  effectiveClientScopes,
  getClient,
  isRegistryNetworkBacked,
  lastStoreVerificationAt,
  refreshRegistryFromStore,
  registerClient,
  reinstateClient,
  resolveClientByName,
  revokeClient,
  rotateClient,
  suspendClient,
  SLOT_ID_PREFIX,
  type ClientProtocol,
  type ExternalClient,
} from "./client-registry.js";
import type { UserRole } from "./auth.context.js";
import { roleRank } from "./auth.context.js";
import { autoRegisterGuestClient, isValidClientName, namedClientFromUrl } from "./auto-register.js";
import { decideNameOnlyAuth, isSimpleNameAuthEnabled } from "../lib/simple_name_auth.js";
import { loginRoleSatisfiesRow, verifyUserLoginCredential } from "./user_login_auth.js";
import { recordSlotAudit } from "./slot-audit.js";
import { verifyTotpWithReplayProtection } from "./totp.js";
import { getAdminTotpSecret } from "./step_up.js";

/**
 * Verified Slot Architecture (issue #48).
 *
 * Core tenet: **Stable Identity + Verified Authentication + Live Authorization
 * + Immediate-Next-Check Revocation.**
 *
 *   • Slot      — pre-provisioned, persistent, unique identity in the database
 *                 (`slot_<name>` registry records). No auto-promotion: a slot
 *                 starts `pending` and an administrator must approve it.
 *   • Credential— server-issued secret bound to the slot. The URL alone is
 *                 NEVER authentication: an anonymous caller presenting a slot
 *                 URL gets the strict `viewer` fallback, not the slot's role.
 *   • Live AuthZ— every privileged re-check reads the operational registry
 *                 (role, status, scopes) and verifies the store is reachable.
 *   • Revocation— `suspended` / demotion terminates access on the immediate-
 *                 next authorization check — no client reconnect required.
 *   • Fail-     — if the operational store cannot be verified during a
 *     Closed       privileged operation, execution is strictly DENIED.
 */

/** URL path that carries the slot name (`/agents/<slot>/sse|mcp`). */
const AGENTS_PATH_RE = /^\/agents\/([^/]+)\/(sse|mcp)$/;
const NAMED_MCP_PATH_RE = /^\/mcp\/([^/]+)$/;

export type SlotStatus = ExternalClient["status"];

export type SlotDenialReason =
  | "slot-unknown"
  | "slot-not-approved"
  | "slot-suspended"
  | "slot-revoked"
  | "slot-expired"
  | "slot-credential-missing"
  | "slot-credential-mismatch"
  | "slot-credential-rotated"
  | "slot-store-unreachable";

export interface SlotAuthorizationResult {
  allowed: boolean;
  reason?: SlotDenialReason;
  role?: UserRole;
  scopes?: string[];
  slot?: ExternalClient;
  /** "local" = file/memory store is authoritative; "store" = fresh store read. */
  source?: "local" | "store";
}

export interface SlotSession {
  /** Observability record (guest) or the verified slot record. */
  client?: ExternalClient;
  role: UserRole;
  authenticated: boolean;
  scopes: string[];
  /** Set when a slot identity is in play (verified OR attempted). */
  slotId?: string;
  /** True ONLY when the slot credential verified against the live registry. */
  slotVerified: boolean;
  /** Audit-safe fingerprint of the presented credential (never the raw one). */
  credentialId?: string;
  /** Why an unauthenticated fallback was applied (audit context). */
  fallbackReason?: SlotDenialReason | "anonymous";
  /**
   * Simple name-only auth (owner directive 2026-12-11): a name that verified
   * against the registry DB but whose record was not usable (unknown name,
   * pending/suspended, privileged-without-credential). The HTTP layer turns
   * this into a 401/403 + `simple_auth_denied` before any MCP session exists.
   */
  authDenial?: { code: "unknown_name" | "inactive_name" | "ambiguous_name" | "credential_required" | "no_client_name"; status?: string; role?: UserRole };
  tenantId: string;
}

/** Canonical slot id for a name: `slot_<name>`. */
export function slotIdFor(name: string): string {
  return `${SLOT_ID_PREFIX}${name}`;
}

export function isSlotId(id: string): boolean {
  return id.startsWith(SLOT_ID_PREFIX);
}

/**
 * Extract the slot name from the request URL — `?client=<name>` (the #110
 * named-client surface) or the `/agents/<name>/sse|mcp` path form. The value
 * is sanitized exactly like `?client=` so it can never smuggle path
 * separators or registry-key collisions.
 */
export function slotNameFromRequest(rawUrl: string | undefined | null): string | null {
  if (!rawUrl) return null;
  const path = rawUrl.split("?")[0] ?? "";
  const agentsMatch = AGENTS_PATH_RE.exec(path);
  if (agentsMatch && isValidClientName(agentsMatch[1] ?? "")) {
    return agentsMatch[1] as string;
  }
  const namedMcpMatch = NAMED_MCP_PATH_RE.exec(path);
  if (namedMcpMatch && isValidClientName(namedMcpMatch[1] ?? "")) {
    return namedMcpMatch[1] as string;
  }
  const named = namedClientFromUrl(rawUrl);
  return named ? named.name : null;
}

/**
 * Resolve the registry id for a presented slot name: the credential-bound
 * `slot_<name>` record wins; otherwise the legacy `named_<name>` observability
 * record (kept for the dashboard — never grants privilege by itself).
 */
export function slotIdFromName(name: string): string {
  const slotId = slotIdFor(name);
  return getClient(slotId) ? slotId : `named_${name}`;
}

/**
 * Provision a pre-registered, credential-bound slot (#48 Invariant 1).
 * The slot is created `pending` — an administrator must explicitly approve
 * it before any credential can authenticate (no auto-elevation, guardrail 1).
 */
export function provisionSlot(input: {
  name: string;
  role: UserRole;
  tenantId?: string;
  scopes?: string[];
  provider?: string;
  protocol?: ClientProtocol;
}): { slot: ExternalClient; credential: string } {
  if (!isValidClientName(input.name)) {
    throw new Error("slot name must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$");
  }
  const result = registerClient(
    input.name,
    input.role,
    input.scopes ?? defaultClientScopes(input.role),
    undefined,
    input.provider ?? "slot",
    input.protocol ?? "streamable-http",
    input.tenantId ?? "tenant_default",
    slotIdFor(input.name),
    undefined,
    "slot_",
  );
  return { slot: result.client, credential: result.token };
}

/** Approve a pending slot (administrator action — no auto-elevation). */
export function approveSlot(id: string, tenantId?: string): ExternalClient | undefined {
  return approveClient(id, tenantId);
}

/** Suspend a slot — fails closed on the immediate-next authorization check. */
export function suspendSlot(id: string, reason?: string, tenantId?: string): ExternalClient | undefined {
  return suspendClient(id, reason, tenantId);
}

/** Reinstate a suspended slot. */
export function reinstateSlot(id: string, tenantId?: string): ExternalClient | undefined {
  return reinstateClient(id, tenantId);
}

/** Revoke a slot permanently (terminal state). */
export function revokeSlot(id: string, tenantId?: string): boolean {
  return revokeClient(id, tenantId);
}

/**
 * Rotate a slot credential — the old credential is invalidated IMMEDIATELY
 * (hash replaced in-place), the new one is returned exactly once.
 */
export function rotateSlotCredential(id: string, tenantId?: string): { slot: ExternalClient; credential: string } | undefined {
  const result = rotateClient(id, tenantId);
  return result ? { slot: result.client, credential: result.token } : undefined;
}

/** Live slot record (sanitized — never carries the credential or its hash). */
export function getSlot(id: string): ExternalClient | undefined {
  return getClient(id);
}

/** Rank helper for status surfaces. Returns -1 for unknown slots (fail-closed). */
export function slotRank(id: string): number {
  const slot = getClient(id);
  return slot ? roleRank(slot.role) : -1;
}

function deny(reason: SlotDenialReason, slot?: ExternalClient): SlotAuthorizationResult {
  return { allowed: false, reason, slot };
}

/**
 * Freshness window for network-backed store re-verification (#48 Invariants
 * 3/5). A privileged check trusts the in-process registry only while the last
 * successful operational-store read is younger than this window; otherwise it
 * re-reads the store and fails CLOSED when the read fails.
 */
export function slotStoreMaxStalenessMs(): number {
  const raw = Number(process.env.MCP_SLOT_STORE_MAX_STALENESS_MS ?? "");
  return Number.isFinite(raw) && raw > 0 ? raw : 15_000;
}

/**
 * LIVE authorization check for a slot (#48 Invariants 3, 4, 5).
 *
 * Called on every privileged re-check (tool-call gate, /messages and session
 * refresh). Never throws: store outages surface as `slot-store-unreachable`
 * denials (fail-closed) and every decision is written to the immutable audit
 * trail (#48 Invariant 6).
 */
export async function assertSlotAuthorization(
  slotId: string,
  presentedCredentialId?: string,
  context?: { tool?: string; operation?: "tool-call" | "message" | "connect"; clientIp?: string; tenantId?: string },
): Promise<SlotAuthorizationResult> {
  const operation = context?.operation ?? "tool-call";
  let slot = getClient(slotId);
  if (!slot) {
    recordSlotAudit({ slotId, credentialId: presentedCredentialId, operation, tool: context?.tool, outcome: "denied", reason: "slot-unknown", clientIp: context?.clientIp, tenantId: context?.tenantId });
    return deny("slot-unknown");
  }

  // Invariant 5 — the operational store must be verifiable for privileged
  // checks. Network-backed registries enforce a freshness window; local
  // (file/memory) stores are authoritative by construction.
  let source: "local" | "store" = "local";
  if (isSlotId(slotId) && isRegistryNetworkBacked()) {
    source = "store";
    if (Date.now() - lastStoreVerificationAt() > slotStoreMaxStalenessMs()) {
      const refresh = await refreshRegistryFromStore();
      if (!refresh.ok) {
        recordSlotAudit({ slotId, credentialId: presentedCredentialId, role: slot.role, operation, tool: context?.tool, outcome: "denied", reason: "slot-store-unreachable", clientIp: context?.clientIp, tenantId: slot.tenantId });
        return deny("slot-store-unreachable", slot);
      }
      // refreshRegistryFromStore merges by updatedAt — re-read the possibly
      // remote-updated record before evaluating status.
      slot = getClient(slotId) ?? slot;
      if (!slot) {
        recordSlotAudit({ slotId, credentialId: presentedCredentialId, operation, tool: context?.tool, outcome: "denied", reason: "slot-unknown", clientIp: context?.clientIp, tenantId: context?.tenantId });
        return deny("slot-unknown");
      }
    }
  }

  // Invariant 4 — suspension/demotion terminates on the immediate-next check.
  const statusReason: SlotDenialReason | null =
    slot.status === "suspended" ? "slot-suspended"
    : slot.status === "revoked" ? "slot-revoked"
    : slot.status === "pending" ? "slot-not-approved"
    : slot.status === "expired" ? "slot-expired"
    : null;
  const expired = Boolean(slot.expiresAt && Date.parse(slot.expiresAt) <= Date.now());
  const denialReason = statusReason ?? (expired ? "slot-expired" : null);
  if (denialReason) {
    recordSlotAudit({ slotId, credentialId: presentedCredentialId, role: slot.role, operation, tool: context?.tool, outcome: "denied", reason: denialReason, clientIp: context?.clientIp, tenantId: slot.tenantId });
    return deny(denialReason, slot);
  }

  // Invariant 2 — the presented credential must still be the slot's CURRENT
  // credential. Rotation replaces the hash, so a rotated-away credential is
  // rejected on the very next check (no reconnect needed).
  if (presentedCredentialId) {
    const liveCredentialId = clientCredentialId(slotId);
    if (liveCredentialId !== presentedCredentialId) {
      recordSlotAudit({ slotId, credentialId: presentedCredentialId, role: slot.role, operation, tool: context?.tool, outcome: "denied", reason: "slot-credential-rotated", clientIp: context?.clientIp, tenantId: slot.tenantId });
      return deny("slot-credential-rotated", slot);
    }
  }

  recordSlotAudit({ slotId, credentialId: clientCredentialId(slotId), role: slot.role, operation, tool: context?.tool, outcome: "allowed", clientIp: context?.clientIp, tenantId: slot.tenantId });
  // Effective (never empty) scopes: a DB row carrying only `name` + `role`
  // yields the role's canonical set, so the live tool gate judges the ROLE —
  // exactly the owner's "name + role is enough" contract.
  return { allowed: true, role: slot.role, scopes: effectiveClientScopes(slot), slot, source };
}

/** Anonymous request that DID present a name (`?client=` / `/mcp/<n>` / `/agents/<n>/…`). */
async function resolveAnonymousSession(
  req: IncomingMessage,
  base: { client?: ExternalClient; role: UserRole | null; tenantId: string; protocol?: ClientProtocol },
  clientIp: string,
  protocol: ClientProtocol,
): Promise<SlotSession> {
  const name = slotNameFromRequest(req.url) as string;
  const credential = slotCredentialFromRequest(req);
  // Simple name-only auth resolves the record by NAME (admin-created clients get
  // `client_<hex>` ids, so `slot_<name>`/`named_<name>` alone is not enough);
  // everything else keeps the historical id-based resolution.
  const nameAuth = isSimpleNameAuthEnabled();
  // বাংলা মন্তব্য (#2256 permanent sync): name-only door (`?client=`/`/mcp/<n>`/`/agents/<n>`)
  // এখন store-ও পড়ে — DB-তে insert করা row/role change boot-এর পরেও এই request-এই দেখা
  // যাবে (১৫-সেকেন্ড staleness window; local store = no-op)। Best-effort: store failure-এ
  // memory fallback (#610 guest pinned); privileged path আগের মতোই fail-closed (Invariant 5)।
  if (nameAuth && !credential) {
    await refreshRegistryFromStore();
  }
  const byName = nameAuth && !credential ? resolveClientByName(name) : {};
  const slotId = byName.record?.id ?? slotIdFromName(name);
  const slot = byName.record ?? getClient(slotId);

  if (slot && credential && clientMatchesToken(slotId, credential)) {
    // Credential matches — evaluate live status too (pending/suspended/
    // revoked/expired all deny; the URL alone never authenticates).
    const verdict = await assertSlotAuthorization(slotId, clientCredentialId(slotId), { operation: "connect", clientIp });
    if (verdict.allowed && verdict.slot) {
      return {
        client: verdict.slot,
        role: verdict.role ?? "viewer",
        authenticated: true,
        scopes: verdict.scopes ?? [],
        slotId,
        slotVerified: true,
        credentialId: clientCredentialId(slotId),
        tenantId: verdict.slot.tenantId,
      };
    }
    return viewerFallback(req, base.tenantId, protocol, verdict.reason ?? "slot-credential-mismatch", clientIp, slotId);
  }

  // No / invalid credential: simple name-only auth (owner directive
  // 2026-12-11, revised 2026-12-15 FINAL) — viewer/agent-এর জন্য ACTIVE DB
  // record-ই authentication (name যথেষ্ত, কোনো token নয়)। admin/supremeadmin
  // নাম-মাত্র দিয়ে কখনো অনুমোদিত হয় না — email+password (user-login-এর
  // একই credential, `policy/user_login_auth.ts`) যাচাই লাগে; admin-tier
  // কাজে তারপর task-wise ২য় যাচাই (`policy/task_step_up.ts`)।
  // name DB-তে না থাকলে 401 (নীরব viewer-fallback নয়)।
  if (!credential && nameAuth) {
    // Only DURABLE records decide (byName.record) — `slot` may be an
    // auto-created `named_*` observability row, which must never authenticate.
    const decision = byName.ambiguous ? ({ kind: "ambiguous" } as const) : decideNameOnlyAuth(byName.record);
    if (decision.kind === "grant") {
      recordSlotAudit({
        slotId,
        role: decision.role,
        operation: "connect",
        outcome: "allowed",
        reason: undefined,
        clientIp,
        tenantId: decision.client.tenantId,
      });
      return {
        // (registry record typed loosely in the pure policy module)
        client: decision.client as ExternalClient,
        role: decision.role,
        authenticated: true,
        // Owner directive "name + role is enough" (viewer/agent): a row
        // inserted straight into the DB may carry no scopes — then the role's
        // canonical scope set applies (never an empty set that would deny every
        // tool as if the role were too low).
        scopes: effectiveClientScopes(decision.client),
        slotId,
        slotVerified: true,
        // Python-hub rows can carry a NULL tenant_id. `?? "tenant_default"`
        // previously fell through to `undefined` (a real string field typed as
        // string), which made tenant-scoped tools list NOTHING for a perfectly
        // authenticated agent. Normalise once, here, like every other reader.
        tenantId: decision.client.tenantId ?? base.tenantId ?? "tenant_default",
      };
    }
    if (decision.kind === "credential-required") {
      // বাংলা (owner directive 2026-12-15 চূড়ান্ত): admin/supremeadmin = name +
      // email+password — user-login-এর একই Supabase auth store-এ যাচাই।
      const creds = userLoginCredentialsFromRequest(req);
      const verdict = creds ? await verifyUserLoginCredential(creds.email, creds.password) : { ok: false as const, reason: "not-configured" as const };
      if (verdict.ok && loginRoleSatisfiesRow(decision.role, verdict.loginRole)) {
        recordSlotAudit({
          slotId,
          role: decision.role,
          operation: "connect",
          outcome: "allowed",
          reason: undefined,
          clientIp,
          tenantId: decision.client.tenantId,
        });
        return {
          client: decision.client as ExternalClient,
          role: decision.role,
          authenticated: true,
          scopes: effectiveClientScopes(decision.client),
          slotId,
          slotVerified: true,
          tenantId: decision.client.tenantId ?? base.tenantId ?? "tenant_default",
        };
      }
      recordSlotAudit({
        slotId,
        role: decision.role,
        operation: "connect",
        outcome: "denied",
        reason: "credential-required",
        clientIp,
        tenantId: decision.client.tenantId,
      });
      return {
        ...viewerFallback(req, base.tenantId, protocol, "slot-credential-missing", clientIp, slotId, { createRow: false }),
        authDenial: { code: "credential_required", role: decision.role },
      };
    }
    if (decision.kind === "ambiguous") {
      // দুটো আলাদা আসল রেকর্ড একই নামে — কোনটা হবে অনুমান নয়, 401।
      return {
        ...viewerFallback(req, base.tenantId, protocol, "slot-unknown", clientIp, undefined, { createRow: false }),
        authDenial: { code: "ambiguous_name" },
      };
    }
    if (decision.kind === "deny") {
      recordSlotAudit({
        slotId,
        role: decision.client.role,
        operation: "connect",
        outcome: "denied",
        reason: `name-${decision.status}`,
        clientIp,
        tenantId: decision.client.tenantId,
      });
      return {
        ...viewerFallback(req, base.tenantId, protocol, "slot-credential-missing", clientIp, slotId, { createRow: false }),
        authDenial: { code: "inactive_name", status: decision.status, role: decision.client.role },
      };
    }
    // Unknown name — reject (owner decision) instead of downgrading silently.
    return {
      ...viewerFallback(req, base.tenantId, protocol, "slot-unknown", clientIp, slotId, { createRow: false }),
      authDenial: { code: "unknown_name" },
    };
  }

  const reason: SlotDenialReason = !credential ? "slot-credential-missing" : slot ? "slot-credential-mismatch" : "slot-unknown";
  return viewerFallback(req, base.tenantId, protocol, reason, clientIp, slotId);
}

/**
 * Slot-bound session resolution for a transport request (#48 Invariants 1+2).
 *
 *  • A resolved Bearer credential (env key or registry client token) keeps
 *    full existing behavior — it IS a verified credential.
 *  • A named URL WITHOUT a verified credential: simple name-only auth (owner
 *    directive 2026-12-11) applies IFF the registry row for that exact name is
 *    `active` and its role is viewer/agent — then the row IS the credential.
 *    A privileged row, an inactive row, or an unknown name yields `authDenial`
 *    (HTTP 401/403 at the transport door), never a silent role.
 *  • Anonymous callers (no name at all) still get an observability record
 *    (dashboard visibility, #1767/#2588 behavior) — with `viewer` role only.
 */
export async function resolveSlotSession(
  req: IncomingMessage,
  base: { client?: ExternalClient; role: UserRole | null; tenantId: string; protocol?: ClientProtocol },
): Promise<SlotSession> {
  const clientIp = clientIpOf(req);
  const protocol = base.protocol ?? "sse";

  // Path A — a Bearer credential already resolved a principal (env key or
  // registry token). resolveClient already ran the timing-safe hash + live
  // status/expiry check, so this request is credential-verified.
  if (base.client || base.role !== null) {
    const credentialId = base.client ? clientCredentialId(base.client.id) : undefined;
    recordSlotAudit({
      slotId: base.client?.id,
      credentialId,
      role: base.role ?? "viewer",
      operation: "connect",
      outcome: "allowed",
      clientIp,
      tenantId: base.tenantId,
    });
    return {
      client: base.client,
      role: base.role ?? "viewer",
      authenticated: true,
      // Env-key callers (no registry record) get the role's default scopes —
      // registry clients carry their live scopes. A hand-inserted row stores `[]`
      // (not nullish!), so the credentialed door must use the SAME effective-scope
      // rule as the name-only door — else the two doors disagree on authority.
      scopes: base.client ? effectiveClientScopes(base.client) : defaultClientScopes(base.role ?? "viewer"),
      slotId: base.client?.id,
      slotVerified: Boolean(base.client),
      credentialId,
      tenantId: base.tenantId,
    };
  }

  // Path B — anonymous: a name in the URL may authorize by itself (simple
  // name-only auth, owner directive 2026-12-11) or fall back fail-closed.
  if (slotNameFromRequest(req.url)) {
    return resolveAnonymousSession(req, base, clientIp, protocol);
  }

  // Fully anonymous, no slot name — কোনো access নয় (owner rule 2026-12-27):
  // আগে এখানে observability guest viewer session মিলত (#1767) — শুধু URL দিয়ে
  // যেকোনো agent Tower চেক করতে পারত। এখন নাম-মাত্রও নেই মানে transport-তেই 401;
  // audit log-এ denied connect নথিভুক্ত থাকে, registry row তৈরি হয় না।
  return {
    ...viewerFallback(req, base.tenantId, protocol, "anonymous", clientIp, undefined, { createRow: false }),
    authDenial: { code: "no_client_name" },
  };
}

/**
 * The credential a slot presents at the transport layer. Query-string
 * credentials are deliberately NOT accepted (they leak into proxy logs,
 * browser history and Referer headers — see index.ts resolveRole). Header
 * only: `x-mcp-slot-token` or `Authorization: Bearer <slot credential>`.
 */
export function slotCredentialFromRequest(req: IncomingMessage): string | undefined {
  const header = req.headers["x-mcp-slot-token"] || req.headers["x-mcp-totp"];
  if (typeof header === "string" && header.trim()) return header.trim();
  const auth = req.headers.authorization ?? "";
  // বাংলা মন্তব্য (#2256, js/polynomial-redos): আগে পুরো header-এ `(.+)$` regex চালাত —
  // credential-সহ attacker-নিয়ন্ত্রিত input-এ দুই quantifierের backtracking ঝুঁকি। এখন
  // শুধু anchored literal-prefix (`^Bearer\s+` — একটাই quantifier, linear), বাকি
  // অংশ string-slice + trim। আগের semantics অক্ষত: না-হলে undefined, কেবল-whitespace
  // tail হলে "" (callers truthy-check করে, তাই ঵্যবহারে সমান)। Real HTTP header-এ
  // raw `\n` থাকে না (Node parser), তাই পুরো-string `$` anchor-এর পার্থক্য অপ্রাপ্য।
  const prefix = /^Bearer\s+/i.exec(auth);
  if (prefix) return auth.slice(prefix[0].length).trim();
  return undefined;
}

/**
 * বাংলা (owner directive 2026-12-15): admin/supremeadmin-এর user-login credential
 * (email + password) request থেকে তোলা। দুই পথ: `Authorization: Basic
 * base64(email:password)`, অথবা `x-mcp-user-email` + `x-mcp-user-password`
 * header। Password কখনো log/echo হয় না।
 */
export function userLoginCredentialsFromRequest(
  req: IncomingMessage,
): { email: string; password: string } | undefined {
  const auth = req.headers.authorization ?? "";
  const basic = /^Basic\s+/i.exec(auth);
  if (basic) {
    try {
      const decoded = Buffer.from(auth.slice(basic[0].length).trim(), "base64").toString("utf8");
      const colon = decoded.indexOf(":");
      if (colon > 0) {
        const email = decoded.slice(0, colon).trim();
        const password = decoded.slice(colon + 1);
        if (email && password) return { email, password };
      }
    } catch (err) {
      /* malformed base64 → fall through to header path */
      console.debug('[slot-verify] malformed basic-auth base64:', err);
    }
  }
  const email = req.headers["x-mcp-user-email"];
  const password = req.headers["x-mcp-user-password"];
  if (typeof email === "string" && email.trim() && typeof password === "string" && password) {
    return { email: email.trim(), password };
  }
  return undefined;
}

function clientIpOf(req: IncomingMessage): string {
  const forwarded = req.headers["x-forwarded-for"];
  if (typeof forwarded === "string" && forwarded.trim()) return forwarded.split(",")[0].trim();
  return req.socket?.remoteAddress ?? "unknown";
}

/**
 * Zero-Trust URL connection resolution & Fallback Policy:
 * 1. If ?client=<name> is presented:
 *    - Check registry database for pre-registered slot/client.
 *    - If found:
 *      * If role is "agent", grant "agent" role directly (safe for bridge & autonomous coding).
 *      * If role is "admin" or "supremeadmin", enforce 2nd-step authentication (requires valid credential/token);
 *        unauthenticated admin attempts downgrade to viewer.
 *    - If NOT found in database:
 *      * Deny privileged access (default to zero-trust read-only "viewer").
 * 2. Anonymous connections get strictly "viewer" role.
 */
function viewerFallback(
  req: IncomingMessage,
  tenantId: string,
  protocol: ClientProtocol,
  reason: SlotDenialReason | "anonymous",
  clientIp: string,
  slotId?: string,
  opts?: { createRow?: boolean },
): SlotSession {
  // বাংলা (owner rule 2026-12-27): নাম-সহ deny পথে observability row বানানো হয় না —
  // DB-তে মিল না থাকা নামে phantom client তৈরি হলে registry দূষিত হয় (আগে ২২৮ row-এর
  // বেশিরভাগই এমন auto-created guest)। Audit log-ই যথেষ্ট প্রমাণ।
  const guest = opts?.createRow === false ? undefined : autoRegisterGuestClient(req, protocol, tenantId);
  recordSlotAudit({ slotId, operation: "connect", outcome: "denied", reason, clientIp, tenantId });

  // Zero-Trust Database Slot Check:
  let resolvedRole: UserRole = "viewer";
  let isAuthenticated = false;

  if (slotId) {
    const existingSlot = getClient(slotId);
    if (existingSlot && existingSlot.status === "active") {
      // Security hardening (audit 2026-11-11): the former "Case 2" branch granted
      // the agent role to any caller who knew a slot/named URL — no credential
      // required. The URL alone is NEVER authentication (module invariant, lines
      // 36-38); slot names are guessable and named_<name> records are auto-created
      // by anonymous visitors, so the old branch turned the URL into a permanent
      // unauthenticated bearer capability. Elevation now requires either a real
      // bearer token (handled in auth.context resolveRole) or admin TOTP below.
      if (existingSlot.role === "admin" || existingSlot.role === "supremeadmin") {
        // Case 3: Admin / Supremeadmin -> 2nd Step Auth required (Real-time TOTP token or valid slot token).
        // Audit fix 2026-12-07: secret resolution এখন step_up.ts-এর এক SSOT
        // (আগে এখানে আলাদা env-নাম-তালিকা ছিল — deployment-এ সেট নামটা মিস হয়ে
        // ২য় স্তর নীরবে বন্ধ থাকত, আর দুই ফাইলের নিয়মও আলাদা হয়ে যেত)।
        const totpSecret = getAdminTotpSecret();
        const presentedTotp = (req.headers["x-mcp-totp"] as string | undefined)?.trim();
        if (totpSecret && presentedTotp && verifyTotpWithReplayProtection(presentedTotp, totpSecret, existingSlot.id)) {
          // TOTP Verified -> grant Admin/SupremeAdmin role!
          resolvedRole = existingSlot.role;
          isAuthenticated = true;
        } else {
          // Unauthenticated or invalid TOTP -> fail-closed to viewer
          resolvedRole = "viewer";
          isAuthenticated = false;
        }
      }
      // Every other case (incl. registered agent slots): fail-closed viewer.
    }
  }

  return {
    client: guest,
    role: resolvedRole,
    authenticated: isAuthenticated,
    scopes: defaultClientScopes(resolvedRole),
    slotId,
    slotVerified: isAuthenticated,
    fallbackReason: reason,
    tenantId,
  };
}
