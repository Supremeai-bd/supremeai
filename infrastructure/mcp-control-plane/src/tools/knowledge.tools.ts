import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  qdrantEnsureCollection,
  qdrantListCollections,
  qdrantSearch,
  qdrantUpsert,
} from "../adapters/qdrant/actions.js";
import { insertRow, updateRows } from "../adapters/supabase/actions.js";
import { assertSupabaseToolAccess } from "../adapters/supabase/security.js";

/**
 * Knowledge Store Tools.
 * Хранение собранных практик: метаданные → Supabase, векторы → Qdrant.
 */
export async function registerKnowledgeTools(server: McpServer): Promise<void> {
  server.tool(
    "qdrant.upsert",
    "Insert/update vectors in Qdrant (semantic search index). Store Supabase record id in payload for join.",
    {
      collection: z.string().describe("Collection name, e.g. 'knowledge_base'"),
      points: z.array(z.object({
        id: z.string().describe("Point id (use supabase record id)"),
        vector: z.array(z.number()).describe("Embedding vector"),
        payload: z.record(z.string(), z.unknown()).optional().describe("Metadata payload"),
      })).describe("Points to upsert"),
    },
    { readOnlyHint: false },
    async ({ collection, points }) => {
      try {
        const result = await qdrantUpsert(collection, points);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "qdrant.search",
    "Semantic search in Qdrant vector DB. Provide an embedding vector to find most similar collected patterns.",
    {
      collection: z.string().describe("Collection name, e.g. 'knowledge_base'"),
      vector: z.array(z.number()).describe("Query embedding"),
      limit: z.number().int().min(1).max(50).optional().describe("Max results (default: 5)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async ({ collection, vector, limit }) => {
      try {
        const result = await qdrantSearch(collection, vector, limit ?? 5);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "qdrant.ensure_collection",
    "Create a Qdrant collection with a given vector size if it doesn't exist.",
    {
      collection: z.string().describe("Collection name"),
      vectorSize: z.number().int().min(64).max(4096).describe("Embedding dimension"),
      distance: z.enum(["Cosine", "Euclid", "Dot"]).optional().describe("Distance metric (default: Cosine)"),
    },
    { readOnlyHint: false },
    async ({ collection, vectorSize, distance }) => {
      try {
        const result = await qdrantEnsureCollection(collection, vectorSize, distance ?? "Cosine");
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "qdrant.collections",
    "List all Qdrant collections.",
    {},
    { readOnlyHint: true, idempotentHint: true },
    async () => {
      try {
        const result = await qdrantListCollections();
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "supabase.insert",
    "Insert a row into an allowlisted knowledge-staging Supabase table (Admin-only). Server credentials may bypass PostgREST RLS, so Tower enforces fail-closed Admin RBAC, table/column allowlists, and tenant isolation before issuing any request.",
    {
      accountId: z.string().describe("Account id (supabase-primary)"),
      table: z.string().describe("Allowlisted knowledge table name, e.g. 'best_practices'"),
      data: z.record(z.string(), z.unknown()).describe("Row data"),
    },
    { readOnlyHint: false },
    async ({ accountId, table, data }) => {
      // বাংলা মন্তব্য (#1082): জেনেরিক রাইট টুলে হ্যান্ডলার স্তরেও fail-closed Admin RBAC যাচাই।
      const denial = assertSupabaseToolAccess("supabase.insert", "admin");
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }
      try {
        const result = await insertRow(accountId, table, data);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );

  server.tool(
    "supabase.update",
    "Update rows in an allowlisted knowledge-staging Supabase table with a validated PostgREST filter (Admin-only). Server credentials may bypass PostgREST RLS, so Tower enforces fail-closed Admin RBAC, table/column allowlists, and tenant isolation before issuing any request.",
    {
      accountId: z.string().describe("Account id (supabase-primary)"),
      table: z.string().describe("Allowlisted knowledge table name"),
      data: z.record(z.string(), z.unknown()).describe("Update payload"),
      filter: z.string().describe("PostgREST filter, e.g. 'id=eq.123'"),
    },
    { readOnlyHint: false },
    async ({ accountId, table, data, filter }) => {
      const denial = assertSupabaseToolAccess("supabase.update", "admin");
      if (denial) {
        return { isError: true, content: [{ type: "text", text: denial }] };
      }
      try {
        const result = await updateRows(accountId, table, data, filter);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      } catch (err) {
  console.error(err instanceof Error ? err.name : "error");
        return { isError: true, content: [{ type: "text", text: `Error: ${(err as Error).message}` }] };
      }
    }
  );
}