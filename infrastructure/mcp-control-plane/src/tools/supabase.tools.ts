import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { getHealth, getAuthUsers, readTable, getDatabaseSchema } from "../adapters/supabase/index.js";
import { assertSupabaseToolAccess } from "../adapters/supabase/security.js";


export async function registerSupabaseTools(server: McpServer): Promise<void> {
  // ── Unified Database Tool ──
  server.tool(
    "db.inspect",
    "Unified Database and Supabase operations (health, schema, read_table, auth_users). Enforces fail-closed RBAC, sensitive-table denylist, column redaction, and PostgREST filter validation.",
    {
      action: z.enum(["health", "schema", "read_table", "auth_users"]).describe("Database action to perform"),
      accountId: z.string().describe("The account ID (e.g. supabase-primary)"),
      table: z.string().optional().describe("Table name for schema or read_table"),
      select: z.string().optional().describe("Comma-separated columns to select (default: '*')"),
      limit: z.number().optional().describe("Maximum rows to fetch (default: 20, max: 100)"),
      filter: z.string().optional().describe("PostgREST filter string (e.g. 'status=eq.active')"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ action, accountId, table, select, limit, filter }) => {
      // বাংলা মন্তব্য (#1065): db.inspect-এ fail-closed RBAC — auth_users কেবল admin+, বাকি অ্যাকশন ন্যূনতম agent+।
      const minRole = action === "auth_users" ? "admin" : "agent";
      const denial = assertSupabaseToolAccess(`db.inspect:${action}`, minRole);
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }

      try {
        if (action === "health") {
          const health = await getHealth(accountId);
          return { content: [{ type: "text", text: JSON.stringify(health, null, 2) }] };
        }
        if (action === "auth_users") {
          const users = await getAuthUsers(accountId);
          return { content: [{ type: "text", text: JSON.stringify(users, null, 2) }] };
        }
        if (action === "schema") {
          const schema = await getDatabaseSchema(accountId, table);
          return { content: [{ type: "text", text: JSON.stringify(schema, null, 2) }] };
        }
        if (action === "read_table") {
          if (!table) {
            return { isError: true, content: [{ type: "text", text: "Error: 'table' is required for read_table" }] };
          }
          const data = await readTable(accountId, table, select ?? "*", limit ?? 20, filter);
          return { content: [{ type: "text", text: JSON.stringify(data, null, 2) }] };
        }
        return { isError: true, content: [{ type: "text", text: `Unknown action: ${action}` }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "supabase.health",
    "Ping the Supabase REST API to check connectivity and latency.",
    {
      accountId: z.string().optional().describe("The account ID (defaults to 'supabase-primary'; or pass account_id)"),
      account_id: z.string().optional().describe("Snake_case alias for accountId"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, account_id }) => {
      const denial = assertSupabaseToolAccess("supabase.health", "agent");
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }
      const resolvedAccount = (accountId || account_id || "supabase-primary").trim();
      try {
        const health = await getHealth(resolvedAccount);
        return {
          content: [{ type: "text", text: JSON.stringify(health, null, 2) }],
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
    "supabase.auth_users",
    "Get the total number of authenticated users in Supabase (Admin-Only).",
    {
      accountId: z.string().describe("The account ID (e.g. supabase-primary)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId }) => {
      const denial = assertSupabaseToolAccess("supabase.auth_users", "admin");
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }
      try {
        const users = await getAuthUsers(accountId);
        return {
          content: [{ type: "text", text: JSON.stringify(users, null, 2) }],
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
    "supabase.read_table",
    "Safely query/read rows from non-sensitive Supabase tables (Read-Only, RBAC-gated, column-redacted).",
    {
      accountId: z.string().describe("The account ID (e.g. supabase-primary)"),
      table: z.string().describe("The table name to query"),
      select: z.string().optional().describe("Comma-separated columns to select (default: '*')"),
      limit: z.number().optional().describe("Maximum rows to fetch (default: 20, max: 100)"),
      filter: z.string().optional().describe("PostgREST filter string (e.g. 'status=eq.active')"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ accountId, table, select, limit, filter }) => {
      const denial = assertSupabaseToolAccess("supabase.read_table", "agent");
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }
      try {
        const data = await readTable(accountId, table, select ?? "*", limit ?? 20, filter);
        return {
          content: [{ type: "text", text: JSON.stringify(data, null, 2) }],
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
  // supabase.schema_inspect (safe/public) - read-only schema discovery
  const registerSchemaInspect = (toolName: string) => {
    server.tool(
      toolName,
      "Inspect Supabase database schema (tables and columns) read-only.",
      {
        accountId: z.string().describe("The account ID (e.g. supabase-primary)"),
        table: z.string().optional().describe("Optional table name; omit to list all tables"),
      },
      { readOnlyHint: true, idempotentHint: true },
      async ({ accountId, table }) => {
        try {
          const data = await getDatabaseSchema(accountId, table);
          return {
            content: [{ type: "text", text: JSON.stringify(data, null, 2) }],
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
  };

  registerSchemaInspect("supabase.schema_inspect");
  registerSchemaInspect("db.schema_inspect");

  server.registerTool(
    "supabase.update_auth_config",
    {
      description: "Read or update non-destructive Supabase Auth config (e.g. password_min_length, security_update_password_require_current_password) via Management API (#1034 / #1419).",
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
      inputSchema: {
        project_ref: z.string().optional().describe("Supabase project ref (default: xtvkltzmberxekoamala)"),
        patch: z.record(z.string(), z.unknown()).optional().describe("Optional Auth config fields to PATCH; omit to read current config"),
      },
    },
    async ({ project_ref, patch }) => {
      const token = process.env.SUPABASE_ACCESS_TOKEN;
      if (!token) {
        return { isError: true, content: [{ type: "text" as const, text: "SUPABASE_ACCESS_TOKEN is not configured." }] };
      }
      const ref = project_ref || "xtvkltzmberxekoamala";
      const url = `https://api.supabase.com/v1/projects/${encodeURIComponent(ref)}/config/auth`;
      const res = await fetch(url, {
        method: patch ? "PATCH" : "GET",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/json",
          ...(patch ? { "Content-Type": "application/json" } : {}),
        },
        ...(patch ? { body: JSON.stringify(patch) } : {}),
      });
      if (!res.ok) {
        const body = await res.text().catch(() => "");
        return { isError: true, content: [{ type: "text" as const, text: `Supabase Auth API ${res.status}: ${body.slice(0, 300)}` }] };
      }
      const data = await res.json();
      return { content: [{ type: "text" as const, text: JSON.stringify(data, null, 2) }] };
    },
  );
}