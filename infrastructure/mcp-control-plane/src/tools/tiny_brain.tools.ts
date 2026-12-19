import { createHash } from "node:crypto";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { RequestContextStore } from "../policy/auth.context.js";
import { towerToolCatalog, type TowerToolCatalog } from "./tower.catalog.js";
import { z } from "zod";

// The public HF tiny-brain space (njelitltd-tiny-brain.hf.space) is dead.
// Tiny Brain tools are DISABLED unless the operator explicitly sets
// TINY_BRAIN_URL to a live, compatible deployment (e.g. the Render brain
// service). No dead endpoint is probed by default (unified training plan 0.4).
const DISABLED_TINY_BRAIN = {
  ok: false,
  disabled: true,
  reason:
    "Tiny Brain tools disabled: TINY_BRAIN_URL is not configured (the default HF space is retired).",
};

function getTinyBrainBaseUrl(): string | null {
  const url = (process.env.TINY_BRAIN_URL || "").trim().replace(/\/+$/, "");
  return url ? url : null;
}

function getTinyBrainHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = (process.env.BRAIN_AUTH_TOKEN || "").trim();
  if (token) {
    headers["x-brain-token"] = token;
  }
  return headers;
}

type BrainCapability = {
  name: string;
  domain: string;
  risk: "read" | "write" | "destructive";
  summary: string;
  description: string;
  parameters: Record<string, { type: string; required: boolean; description?: string }>;
  outputs: Record<string, { type: string; required: boolean; description?: string }>;
  availability: "registered";
  contract_version: "unversioned";
  trust: "untrusted_metadata";
};

function boundedSchemaFields(schema: unknown): BrainCapability["parameters"] {
  const fields: BrainCapability["parameters"] = {};
  if (!schema || typeof schema !== "object") return fields;
  for (const [key, value] of Object.entries(schema as Record<string, unknown>).slice(0, 32)) {
    if (!value || typeof value !== "object") continue;
    const field = value as { type?: unknown; required?: unknown; description?: unknown };
    fields[key.slice(0, 96)] = {
      type: typeof field.type === "string" ? field.type.slice(0, 40) : "unknown",
      required: field.required === true,
      ...(typeof field.description === "string" ? { description: field.description.slice(0, 280) } : {}),
    };
  }
  return fields;
}

function discoverForPrompt(prompt: string, catalog: TowerToolCatalog): {
  capabilities: BrainCapability[];
  capability_catalog_revision: number;
  capability_snapshot_id: string;
} {
  const terms = [...new Set(prompt.toLocaleLowerCase().match(/[\p{L}\p{N}_-]+/gu) ?? [])]
    .filter((term) => term.length >= 3).slice(0, 8);
  const candidates = new Map<string, { summary: string; score: number }>();
  for (const term of terms) {
    for (const item of catalog.search({ query: term, limit: 8 }).tools) {
      const current = candidates.get(item.name);
      candidates.set(item.name, { summary: item.summary, score: (current?.score ?? 0) + 1 });
    }
  }
  const capabilities: BrainCapability[] = [...candidates.entries()]
    .sort(([nameA, a], [nameB, b]) => b.score - a.score || nameA.localeCompare(nameB))
    .slice(0, 12)
    .flatMap(([name, item]) => {
      const result = catalog.describe(name);
      if (!result.ok) return [];
      const tool = result.tool;
      const parameters = boundedSchemaFields(tool.parameters);
      const outputs = boundedSchemaFields(tool.outputs);
      return [{
        name,
        domain: typeof tool.domain === "string" ? tool.domain.slice(0, 48) : "unknown",
        risk: tool.risk === "write" || tool.risk === "destructive" ? tool.risk : "read",
        summary: item.summary.slice(0, 160),
        description: typeof tool.description === "string" ? tool.description.slice(0, 2_000) : "",
        parameters,
        outputs,
        availability: "registered" as const,
        contract_version: "unversioned" as const,
        trust: "untrusted_metadata" as const,
      }];
    });
  const capability_catalog_revision = catalog.revision;
  const capability_snapshot_id = createHash("sha256")
    .update(JSON.stringify({ capability_catalog_revision, capabilities }))
    .digest("hex");
  return { capabilities, capability_catalog_revision, capability_snapshot_id };
}

export function registerTinyBrainTools(server: McpServer, catalog: TowerToolCatalog = towerToolCatalog): void {
  // Both Tiny Brain calls may refresh provider state; do not advertise them as reads.
  server.tool(
    "tiny_brain.route",
    "Create a bounded Bangla/Banglish/English task plan via Tiny Brain. It may surface tenant-scoped verified strategy guidance when the trusted Gateway supplies tenant context and learning storage is configured. It does not execute tools or call a model; execution and live model selection remain in the SupremeAI Gateway. Disabled when TINY_BRAIN_URL is unset.",
    {
      prompt: z.string().min(1).describe("User prompt to classify and route"),
      context: z.string().optional().default("").describe("Optional short conversation context"),
      previous_attempts: z.array(z.object({
        capability_name: z.string().min(1).max(96).regex(/^[A-Za-z0-9_-]+$/),
        outcome: z.enum(["success", "failure", "partial"]),
        evidence_ref: z.string().regex(/^[a-fA-F0-9]{64}$/).optional(),
      }).strict()).max(2).optional().default([])
        .describe("Bounded Gateway observations; they inform an advisory replan only"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ prompt, context, previous_attempts }) => {
      const base = getTinyBrainBaseUrl();
      if (!base) {
        return { content: [{ type: "text", text: JSON.stringify(DISABLED_TINY_BRAIN) }], isError: false };
      }
      const caller = RequestContextStore.get();
      const tenantId = caller?.authenticated === true && caller.tenantBound === true
        && caller.isGlobalAdmin !== true && /^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/.test(caller.tenantId ?? "")
        ? caller.tenantId
        : undefined;
      const catalogSnapshot = tenantId ? discoverForPrompt(prompt, catalog) : undefined;
      const resp = await fetch(`${base}/v1/brain/route`, {
        method: "POST",
        headers: getTinyBrainHeaders(),
        body: JSON.stringify({
          task: prompt,
          context_length: context ? context.length : 0,
          ...(previous_attempts.length ? { previous_attempts } : {}),
          ...(tenantId && catalogSnapshot ? { tenant_id: tenantId, ...catalogSnapshot } : {}),
        }),
      });
      const text = await resp.text();
      return {
        content: [{ type: "text", text }],
        isError: !resp.ok,
      };
    },
  );

  server.tool(
    "tiny_brain.top_ai",
    "Get health & availability status from the configured Tiny Brain deployment (TINY_BRAIN_URL). Disabled when TINY_BRAIN_URL is unset.",
    {
      force: z.boolean().optional().default(false).describe("Force an immediate probe refresh"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ force: _force }) => {
      const base = getTinyBrainBaseUrl();
      if (!base) {
        return { content: [{ type: "text", text: JSON.stringify(DISABLED_TINY_BRAIN) }], isError: false };
      }
      const resp = await fetch(`${base}/health`, {
        method: "GET",
        headers: getTinyBrainHeaders(),
      });
      const text = await resp.text();
      return {
        content: [{ type: "text", text }],
        isError: !resp.ok,
      };
    },
  );

  server.tool(
    "kaggle_shadow.status",
    "Kaggle Shadow is disabled (phone verification unavailable).",
    {},
    { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
    async () => {
      return {
        content: [{ type: "text", text: JSON.stringify({ ok: false, disabled: true, reason: "Kaggle Shadow disabled (phone verification unavailable)" }) }],
        isError: false,
      };
    },
  );
}
