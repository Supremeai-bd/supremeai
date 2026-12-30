import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { auditSecrets, getSyncStatus } from "../adapters/infisical/index.js";
import { MAX_KEYS_PER_CALL, verifyKeys } from "../lib/key_probe.js";
import { RequestContextStore, roleRank } from "../policy/auth.context.js";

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
}
