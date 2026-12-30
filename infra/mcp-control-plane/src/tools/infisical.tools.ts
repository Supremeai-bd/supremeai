import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { randomUUID } from "node:crypto";
import { auditSecrets, getSyncStatus } from "../adapters/infisical/index.js";
import { MAX_KEYS_PER_CALL, verifyKeys } from "../lib/key_probe.js";
import { RequestContextStore, roleRank } from "../policy/auth.context.js";
import { globalApprovalManager } from "../policy/approvals/lifecycle.js";
import { globalHITLManager } from "../policy/approvals/hitl.js";
import { globalAuditLogger } from "../audit/audit.js";

export async function registerInfisicalTools(server: McpServer): Promise<void> {
  server.tool(
    "infisical.audit_secrets",
    "Audit Infisical vault inventory via the v3 RAW path (metadata/keys only, no values); the standard-API status is reported separately in `standardPath` (vendor defect #434).",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      try {
        // বাংলা (২০২৬-১২-৩০): explicit agent+ gate (verify_keys-এর ধাঁচ) — metadata/keys-only
        // হওয়ায় agent-খোলা, কিন্তু layer-বাইরেও defense-in-depth।
        if (roleRank(RequestContextStore.getRole()) < 1) {
          throw new Error("Forbidden: agent, admin, or supremeadmin role required");
        }
        const secrets = await auditSecrets();
        return {
          content: [{ type: "text", text: JSON.stringify(secrets, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "infisical.sync_status",
    "Get the status of Infisical secret integrations/syncs.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      try {
        if (roleRank(RequestContextStore.getRole()) < 1) {
          throw new Error("Forbidden: agent, admin, or supremeadmin role required");
        }
        const syncs = await getSyncStatus();
        return {
          content: [{ type: "text", text: JSON.stringify(syncs, null, 2) }],
        };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return {
          isError: true,
          content: [{ type: "text", text: `Error: ${(err as Error).message}` }],
        };
      }
    }
  );

  server.tool(
    "infisical.verify_keys",
    "Test vault credentials WITHOUT exposing them: the Tower reads each key from Infisical (env fallback), makes a non-billing metadata call and returns only valid/invalid/unknown/missing/unsupported with HTTP status and latency. No value, prefix, length, hash or provider body is ever returned. Omit `keys` to test every key with a known probe. Open to agent role and above (admins read values directly in the Infisical dashboard).",
    {
      keys: z.array(z.string().regex(/^[A-Za-z0-9_]{2,128}$/)).max(MAX_KEYS_PER_CALL).optional()
        .describe("Secret NAMES to test (names only, never values)"),
    },
    { readOnlyHint: true, idempotentHint: true, openWorldHint: true },
    async ({ keys }) => {
      try {
        if (roleRank(RequestContextStore.getRole()) < 1) {
          throw new Error("Forbidden: agent, admin, or supremeadmin role required");
        }
        const report = await verifyKeys(keys);
        return { content: [{ type: "text", text: JSON.stringify(report, null, 2) }] };
      } catch (err) {
        console.error(err instanceof Error ? err.name : "error");
        // Only our own fixed messages surface; never a provider/network error text.
        const own = err instanceof Error && /^(verify_keys|Forbidden)/.test(err.message);
        const message = own ? (err as Error).message : "verify_keys failed";
        return { isError: true, content: [{ type: "text", text: `Error: ${message}` }] };
      }
    }
  );

  // বাংলা (২০২৬-১২-৩০, plan P2-12): secret rotation *request* flow — agent
  // metadata (key name + createdAt age) দেখে rotation চাইতে পারে; মান কখনো
  // agent-এর হাতে নয়। প্রথম কল HITL request তৈরি করে (কিছুই বদলায় না),
  // admin policy.approve করলে retry-তে audit-সহ "rotation approved" ফলাফল —
  // আসল মান বদলানো admin-ই Infisical dashboard-এ করে (Tower-এ value-write পথ নেই)।
  server.tool(
    "infisical.request_rotation",
    "Request rotation for aging Infisical secret(s) by NAME (metadata only — values are never read or returned). Without `key`, lists secrets older than maxAgeDays (default 90, oldest first, max 20) and creates an admin HITL request; with `key`, requests that one secret. First call creates the approval request (nothing changes); after an admin approves via policy.approve, retry with approvalRequestId for the audited confirmation.",
    {
      key: z.string().min(1).max(256).optional().describe("Single secret NAME to rotate (omit to find aging candidates)"),
      maxAgeDays: z.number().int().min(1).max(3650).optional().describe("Age threshold in days for candidate scan (default 90; ignored when key is given)"),
      reason: z.string().max(500).optional().describe("Free-text reason recorded on the approval request (label only)"),
      approvalRequestId: z.string().optional().describe("HITL request ID from a prior call, already APPROVED by an admin"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false },
    async ({ key, maxAgeDays, reason, approvalRequestId }) => {
      const fail = (text: string) => ({ isError: true, content: [{ type: "text" as const, text }] });
      try {
        if (roleRank(RequestContextStore.getRole()) < 1) {
          return fail("Forbidden: agent, admin, or supremeadmin role required");
        }
        const role = RequestContextStore.getRole();

        interface SecretMeta { secretKey: string; version?: unknown; createdAt?: string }
        let inventory: SecretMeta[] | null = null;
        let inventoryNote: string | null = null;
        try {
          const audit = (await auditSecrets({ includeSecretList: true })) as {
            status?: string;
            secrets?: SecretMeta[];
          };
          if (audit && audit.status !== "down" && Array.isArray(audit.secrets)) {
            inventory = audit.secrets;
          } else {
            inventoryNote = "vault inventory unavailable (audit_secrets down)";
          }
        } catch {
          inventoryNote = "vault inventory unavailable";
        }

        const now = Date.now();
        const ageDaysOf = (s: SecretMeta): number | null => {
          if (!s.createdAt) return null;
          const t = Date.parse(s.createdAt);
          return Number.isFinite(t) ? Math.floor((now - t) / 86_400_000) : null;
        };
        const describe = (s: SecretMeta) => ({
          key: s.secretKey,
          version: typeof s.version === "number" ? s.version : null,
          createdAt: s.createdAt ?? null,
          ageDays: ageDaysOf(s),
        });

        if (!approvalRequestId) {
          if (!inventory) return fail(`Error: ${inventoryNote ?? "vault inventory unavailable"}`);
          let candidates: SecretMeta[];
          if (key) {
            const found = inventory.find((s) => s.secretKey === key);
            if (!found) return fail(`Error: secret key '${key}' not found in vault inventory (names-only check)`);
            candidates = [found];
          } else {
            const threshold = maxAgeDays ?? 90;
            candidates = inventory
              .filter((s) => {
                const age = ageDaysOf(s);
                return age !== null && age > threshold;
              })
              .sort((a, b) => (ageDaysOf(b) ?? 0) - (ageDaysOf(a) ?? 0))
              .slice(0, 20);
            if (candidates.length === 0) {
              return {
                content: [{
                  type: "text",
                  text: JSON.stringify({
                    status: "NO_CANDIDATES",
                    thresholdDays: threshold,
                    scanned: inventory.length,
                    note: "No secret older than the threshold. Pass an explicit key to request rotation anyway.",
                  }, null, 2),
                }],
              };
            }
          }
          const keys = candidates.map((s) => s.secretKey);
          const request = globalApprovalManager.createRequest(
            { provider: "infisical", action: "request_rotation" },
            { target: { keys, maxAgeDays: maxAgeDays ?? 90, requestedBy: role }, ...(reason ? { reason } : {}) },
          );
          await globalHITLManager.requestApproval(request, "R1");
          return {
            content: [{
              type: "text",
              text: JSON.stringify({
                status: "PENDING_APPROVAL",
                requestId: request.id,
                expiresInMs: request.expiresAtMs - Date.now(),
                candidates: candidates.map(describe),
                instruction:
                  "An admin must approve via 'policy.approve'. Then retry this call with approvalRequestId set. " +
                  "Rotation itself happens in the Infisical dashboard (admin sets new values) — Tower never touches values.",
              }, null, 2),
            }],
          };
        }

        // Retry path: only an APPROVED request for this action, keys born by the scan.
        const req = globalApprovalManager.getRequest(approvalRequestId);
        if (!req || req.context.provider !== "infisical" || req.context.action !== "request_rotation") {
          return fail("Forbidden: approval request not found for secret rotation.");
        }
        if (req.state !== "APPROVED") {
          return fail(`Forbidden: approval request is ${req.state}, not APPROVED.`);
        }
        const approvedKeys: string[] = Array.isArray((req.metadata?.target as { keys?: unknown })?.keys)
          ? ((req.metadata.target.keys as unknown[]).filter((k): k is string => typeof k === "string"))
          : [];
        if (approvedKeys.length === 0) {
          return fail("Forbidden: this approval carries no key list; request a fresh approval.");
        }
        if (key && !approvedKeys.includes(key)) {
          return fail("Forbidden: approval was not issued for this key. Request a fresh approval for this rotation.");
        }
        const rotationKeys = inventory
          ? approvedKeys.filter((k) => inventory!.some((s) => s.secretKey === k))
          : approvedKeys;
        const missing = approvedKeys.filter((k) => !rotationKeys.includes(k));
        globalAuditLogger.log({
          correlationId: `ROT-${randomUUID().substring(0, 8)}`,
          provider: "infisical",
          action: "request_rotation",
          status: "SUCCESS",
          details: { keys: rotationKeys, requestedBy: role, missingFromInventory: missing },
        });
        return {
          content: [{
            type: "text",
            text: JSON.stringify({
              status: "APPROVED",
              rotationKeys,
              ...(missing.length ? { missingFromInventory: missing } : {}),
              ...(inventoryNote ? { inventoryNote } : {}),
              actionRequired:
                "Admin: set NEW values for these keys in the Infisical dashboard. Tower never reads or writes secret values; " +
                "verify afterwards with infisical.audit_secrets (new version/createdAt) or infisical.verify_keys.",
            }, null, 2),
          }],
        };
      } catch (err) {
        console.error(err instanceof Error ? err.name : "error");
        return fail(`Error: ${(err as Error).message}`);
      }
    }
  );
}
