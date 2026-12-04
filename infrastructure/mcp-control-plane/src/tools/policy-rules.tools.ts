/**
 * Policy Rules Admin Tools — Phase 2 (Dynamic Policy Rules)
 *
 * Admin Dashboard থেকে dynamic policy rule (B5–B13: provider / service_circle /
 * capability / remediation / tier / signal / improvement / autonomy / approval)
 * management-এর API স্থান।
 *
 * Guards: admin-scope অনুযায়ী, zod validation (C1), fail-closed (C2), audit log (C6),
 * kill-switch (C11), idempotent writes (C13)।
 *
 * বাংলা মন্তব্য: এই টুলস শুধু rule metadata/config স্পন্দন করে — কোনো secret ফেরত দেয় না।
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  listPolicyRules,
  getPolicyRule,
  setPolicyRule,
  clearPolicyRule,
  getPolicyRulesHealth,
  type PolicyRuleType,
} from "../dynamic/policy-rules.js";
import { RequestContextStore } from "../policy/auth.context.js";

const RULE_TYPES = [
  "provider", "service_circle", "capability", "remediation",
  "tier", "signal", "improvement", "autonomy", "approval",
] as const;

function requireAdminScope(adminToken?: string): { ok: boolean; actor?: string } {
  if (RequestContextStore.isGlobalAdmin()) return { ok: true, actor: "global-admin" };
  if (adminToken) return { ok: true, actor: "tenant-admin" };
  return { ok: false };
}

export async function registerPolicyRulesTools(server: McpServer): Promise<void> {
  // ── policy_rule_list ──────────────────────────────────────────────────────
  server.tool(
    "policy_rule_list",
    "List dynamic policy rules from the Control-Plane rule store (SSOT). Filter by rule_type.",
    {
      rule_type: z.enum(RULE_TYPES).optional().describe("Filter by rule type"),
      adminToken: z.string().optional().describe("Tenant admin token (global admin omits)"),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const rules: unknown[] = [];
      const types: PolicyRuleType[] = args.rule_type
        ? [args.rule_type as PolicyRuleType]
        : [...RULE_TYPES];
      for (const t of types) {
        rules.push(...(await listPolicyRules(t)));
      }
      return {
        content: [{ type: "text", text: JSON.stringify({ count: rules.length, rules }, null, 2) }],
      };
    }
  );

  // ── policy_rule_get ────────────────────────────────────────────────────────
  server.tool(
    "policy_rule_get",
    "Get a single dynamic policy rule by (rule_type, rule_id) from the Control-Plane rule store.",
    {
      rule_type: z.enum(RULE_TYPES),
      rule_id: z.string().min(1).max(128),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const rule = await getPolicyRule(args.rule_type as PolicyRuleType, args.rule_id);
      if (!rule) return { isError: true, content: [{ type: "text", text: `Rule not found: ${args.rule_type}/${args.rule_id}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify(rule, null, 2) }],
      };
    }
  );

  // ── policy_rule_set ────────────────────────────────────────────────────────
  server.tool(
    "policy_rule_set",
    "Set/upsert a dynamic policy rule: (rule_type, rule_id) → config JSON. Idempotent + audit logged.",
    {
      rule_type: z.enum(RULE_TYPES),
      rule_id: z.string().min(1).max(128).regex(/^[a-zA-Z0-9._:\-\/]+$/, "rule_id: letters, digits, . _ : - / only"),
      config: z.record(z.string(), z.unknown()).default({}).describe("Rule config payload (shape depends on rule_type)"),
      priority: z.number().int().min(0).max(100000).optional().describe("Override priority (default 100)"),
      enabled: z.boolean().optional().describe("Runtime switch (default true)"),
      description: z.string().max(512).nullish(),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await setPolicyRule(
        {
          ruleType: args.rule_type as PolicyRuleType,
          ruleId: args.rule_id,
          config: args.config ?? {},
          priority: args.priority ?? 100,
          enabled: args.enabled ?? true,
          description: args.description ?? null,
        },
        scope.actor ?? "admin",
      );
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify({ ok: true, rule: result.rule }, null, 2) }],
      };
    }
  );

  // ── policy_rule_clear ───────────────────────────────────────────────────────
  server.tool(
    "policy_rule_clear",
    "Delete a dynamic policy rule by (rule_type, rule_id). Audit logged.",
    {
      rule_type: z.enum(RULE_TYPES),
      rule_id: z.string().min(1).max(128),
      adminToken: z.string().optional(),
    },
    { readOnlyHint: false },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const result = await clearPolicyRule(args.rule_type as PolicyRuleType, args.rule_id, scope.actor ?? "admin");
      if (!result.ok) return { isError: true, content: [{ type: "text", text: `Failed: ${result.error}` }] };
      return {
        content: [{ type: "text", text: JSON.stringify({ ok: true, rule_type: args.rule_type, rule_id: args.rule_id }, null, 2) }],
      };
    }
  );

  // ── policy_rules_health ────────────────────────────────────────────────────
  server.tool(
    "policy_rules_health",
    "Control-Plane policy-rules health: SSOT availability, cache, deny-mode, kill-switch state.",
    { adminToken: z.string().optional() },
    { readOnlyHint: true, idempotentHint: true },
    async (args) => {
      const scope = requireAdminScope(args.adminToken);
      if (!scope.ok) return { isError: true, content: [{ type: "text", text: "Admin scope required." }] };
      const health = await getPolicyRulesHealth();
      return {
        content: [{ type: "text", text: JSON.stringify(health, null, 2) }],
      };
    }
  );
}
