import { createHash } from "node:crypto";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { RequestContextStore } from "../policy/auth.context.js";
import { towerToolCatalog, type TowerToolCatalog } from "./tower.catalog.js";
import { tinyBrainExecutionState, type BrainPlanStep } from "./tiny_brain_execution_state.js";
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

// /v1/brain/experience requires BOTH credentials: the route token
// (verify_brain_token) and the separate experience-writer token
// (verify_experience_writer → BRAIN_EXPERIENCE_WRITE_TOKEN on the Brain).
function getTinyBrainExperienceHeaders(): Record<string, string> {
  const headers = getTinyBrainHeaders();
  const writer = (process.env.BRAIN_EXPERIENCE_WRITE_TOKEN || "").trim();
  if (writer) {
    headers["x-brain-experience-write-token"] = writer;
  }
  return headers;
}

// বাংলা মন্তব্য (#2994): ব্রেইন-সাইড capabilities[].name স্কিমা ^[A-Za-z0-9_-]+$ —
// এই টুলের নিজস্ব preferred_capabilities চুক্তিও (নিচে L182) এই প্যাটার্নই। মার্কেটপ্লেস
// মেটা-টুলের স্পেসসহ প্রদর্শন-নাম (যেমন "PR Reviewer") স্ন্যাপশটে ঢুকলে ব্রেইন
// /v1/brain/route 422 string_pattern_mismatch দেয় (প্রমাণ: issue #2994-র লাইভ reproduction)
// — তাই candidate সংগ্রহেই fail-closed ফিল্টার; স্লাগিফাই নয়, কারণ ক্যাটালগ describe()
// পরিবর্তিত নাম চিনত না (hasValidatedPlanContracts সেই প্ল্যান যেভাবেই বাতিল করত)।
const BRAIN_CAPABILITY_NAME_PATTERN = /^[A-Za-z0-9_-]{1,96}$/;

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
      // বাংলা মন্তব্য (#2994): ব্রেইন-স্কিমা-অসঙ্গত নাম (স্পেস/ইউনিকোড) এখানেই বাদ —
      // মেটা-টুল (dynamic policy-তে Forbidden) কখনো বৈধ প্ল্যান-ক্যাপাবিলিটি নয়।
      if (!BRAIN_CAPABILITY_NAME_PATTERN.test(item.name)) continue;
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

function hasValidatedPlanContracts(
  steps: BrainPlanStep[],
  snapshot: ReturnType<typeof discoverForPrompt>,
  catalog: TowerToolCatalog,
  attemptedCapabilities: ReadonlySet<string>,
): boolean {
  if (steps.length === 0 || steps.length > 3) return false;
  const allowed = new Set(snapshot.capabilities.map((capability) => capability.name));
  const byId = new Map<string, BrainPlanStep>();
  const usedCapabilities = new Set<string>();
  for (const step of steps) {
    if (!/^step-[1-3]$/.test(step.step_id) || byId.has(step.step_id) || !allowed.has(step.capability_name)
        || attemptedCapabilities.has(step.capability_name) || usedCapabilities.has(step.capability_name)) return false;
    usedCapabilities.add(step.capability_name);
    const target = catalog.describe(step.capability_name);
    if (!target.ok) return false;
    const params = target.tool.parameters as Record<string, { type?: unknown; required?: unknown }>;
    const dependencies = new Set(step.dependencies);
    const boundDependencies = new Set<string>();
    for (const binding of step.input_bindings) {
      const sourceStep = byId.get(binding.from_step);
      if (!sourceStep || !dependencies.has(binding.from_step)) return false;
      const source = catalog.describe(sourceStep.capability_name);
      if (!source.ok) return false;
      const outputs = source.tool.outputs as Record<string, { type?: unknown; required?: unknown }>;
      const input = params[binding.input_name];
      const output = outputs[binding.output_name];
      if (binding.input_name !== binding.output_name
          || !input || input.required !== true || !output || output.required !== true || input.type !== output.type) return false;
      boundDependencies.add(binding.from_step);
    }
    if ([...dependencies].some((dependency) => !byId.has(dependency) || !boundDependencies.has(dependency))) return false;
    byId.set(step.step_id, step);
  }
  return true;
}

export function registerTinyBrainTools(server: McpServer, catalog: TowerToolCatalog = towerToolCatalog): void {
  // Both Tiny Brain calls may refresh provider state; do not advertise them as reads.
  server.tool(
    "tiny_brain.route",
    "Create a bounded Bangla/Banglish/English task plan via Tiny Brain. It may surface tenant-scoped verified strategy guidance when the trusted Gateway supplies tenant context and learning storage is configured. It does not execute tools or call a model; execution and live model selection remain in the SupremeAI Gateway. Disabled when TINY_BRAIN_URL is unset.",
    {
      prompt: z.string().min(1).describe("User prompt to classify and route"),
      context: z.string().optional().default("").describe("Optional short conversation context"),
      clarification: z.string().max(2_000).optional().describe("User clarification for a stopped/partial run"),
      acceptance_criteria: z.array(z.object({
        criterion_id: z.string().min(1).max(32).regex(/^[a-z0-9][a-z0-9_-]{0,31}$/),
        statement: z.string().min(1).max(280),
      }).strict()).max(8).optional().default([]).describe("Explicit user acceptance criteria; never inferred by the planner"),
      execution_id: z.string().uuid().optional().describe("Gateway-owned bounded execution handle for a continuation"),
      previous_attempts: z.array(z.object({
        capability_name: z.string().min(1).max(96).regex(/^[A-Za-z0-9_-]+$/),
        outcome: z.enum(["success", "failure", "partial"]),
        evidence_ref: z.string().regex(/^[a-fA-F0-9]{64}$/).optional(),
      }).strict()).max(3).optional().default([])
        .describe("Deprecated; caller-supplied observations are ignored"),
      semantic_intent: z.object({
        goal: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9:_.-]{0,63}$/).optional(),
        language: z.enum(["bn", "bn-Latn", "en"]).optional(),
        confidence: z.number().min(0).max(1).optional(),
        needs_web: z.boolean().optional(),
        freshness: z.enum(["none", "recent", "real_time"]).optional(),
        complexity: z.enum(["simple", "medium", "complex"]).optional(),
        security_boundary: z.enum(["none", "sensitive", "destructive"]).optional(),
        requires_confirmation: z.boolean().optional(),
        preferred_capabilities: z.array(z.string().regex(/^[A-Za-z0-9_-]{1,96}$/)).max(12).optional(),
      }).strict().optional()
        .describe("Optional semantic hint from a trusted analyzer (meaning only; Brain validates and may raise but never lower risk boundaries)"),
      planner_mode: z.enum(["legacy_keyword", "semantic_experience", "shadow"]).optional()
        .describe("Planner mode: legacy_keyword (default), semantic_experience, or shadow comparison"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ prompt, context, clarification, acceptance_criteria, execution_id, previous_attempts: _untrustedAttempts, semantic_intent, planner_mode }) => {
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
      let runState = null;
      if (execution_id) {
        if (!tenantId || !catalogSnapshot) {
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "tenant_bound_gateway_context_required" }) }], isError: true };
        }
        const lookup = tinyBrainExecutionState.get({ executionId: execution_id, tenantId, prompt,
          catalogRevision: catalogSnapshot.capability_catalog_revision, snapshotId: catalogSnapshot.capability_snapshot_id });
        if (!lookup.ok) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: lookup.reason }) }], isError: true };
        if (clarification?.trim() && !tinyBrainExecutionState.resumeAfterClarification(execution_id)) {
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "clarification_not_available_for_this_run" }) }], isError: true };
        }
        runState = lookup.state;
      } else if (tenantId && catalogSnapshot) {
        runState = tinyBrainExecutionState.create({ tenantId, prompt,
          catalogRevision: catalogSnapshot.capability_catalog_revision, snapshotId: catalogSnapshot.capability_snapshot_id,
          budget: { max_steps: 3, max_tool_calls: 3, deadline_ms: 30_000 } });
      }
      const observations = execution_id && runState ? tinyBrainExecutionState.continuation(runState.executionId) : null;
      const resp = await fetch(`${base}/v1/brain/route`, {
        method: "POST",
        headers: getTinyBrainHeaders(),
        body: JSON.stringify({
          task: prompt,
          context_length: context ? context.length : 0,
          ...(clarification?.trim() ? { clarification: clarification.trim() } : {}),
          ...(observations
            ? { acceptance_criteria: observations.acceptanceCriteria }
            : acceptance_criteria.length ? { acceptance_criteria } : {}),
          ...(observations ? { previous_attempts: observations.attempts,
            prior_adaptation_count: observations.adaptationCount, remaining_budget: observations.remainingBudget } : {}),
          ...(tenantId && catalogSnapshot ? { tenant_id: tenantId, ...catalogSnapshot } : {}),
          ...(semantic_intent ? { semantic_intent } : {}),
          ...(planner_mode ? { planner_mode } : {}),
        }),
      });
      const text = await resp.text();
      if (!resp.ok) {
        if (runState && !execution_id) tinyBrainExecutionState.complete(runState.executionId);
        return { content: [{ type: "text", text }], isError: true };
      }
      // বাংলা মন্তব্য (#3147, লাইভ-অডিট Fix 2): tenant-bound gateway caller না হলে
      // টাওয়ার কোনো execution_id ইস্যু করে না — কিন্তু আগে সেটা response-এ জানানো হতো না।
      // এজেন্ট Brain-এর decision_id-কে execution handle ধরে নিয়ে execute_step-এ
      // "execution_id_expired_or_unknown" খেয়ে আটকে যেত (লাইভ-অডিট 2026-12-31-এ ঘটেছিল)।
      // এখন সৎ এনভেলপ: execution_id:null + reason — পরিষ্কার নির্দেশনা সহ।
      if (!runState) {
        let parsedBody: Record<string, unknown> | null = null;
        try { parsedBody = JSON.parse(text) as Record<string, unknown>; } catch { parsedBody = null; }
        const envelope = parsedBody
          ? {
              ...parsedBody,
              execution_id: null,
              execution_available: false,
              execution_reason: "tenant_bound_gateway_context_required",
              execution_hint: "This caller has no tenant-bound gateway context, so no execution handle was issued. Execute the plan's steps yourself with regular Tower tools (they run under the same governance); tiny_brain.execute_step is reserved for tenant-bound gateway delegation. decision_id is NOT an execution handle.",
            }
          : text;
        return { content: [{ type: "text", text: typeof envelope === "string" ? envelope : JSON.stringify(envelope) }], isError: false };
      }
      let responseBody: Record<string, unknown>;
      try { responseBody = JSON.parse(text) as Record<string, unknown>; }
      catch { tinyBrainExecutionState.complete(runState.executionId); return { content: [{ type: "text", text }], isError: false }; }
      const routePlan = responseBody.plan as Record<string, unknown> | undefined;
      const dynamicPlan = routePlan?.dynamic_plan as Record<string, unknown> | undefined;
      const goalContract = routePlan?.goal_contract as Record<string, unknown> | undefined;
      const rawCriteria = goalContract?.acceptance_criteria;
      const acceptanceCriteria = Array.isArray(rawCriteria) ? rawCriteria.flatMap((item) => {
        if (!item || typeof item !== "object") return [];
        const criterion = item as Record<string, unknown>;
        if (typeof criterion.criterion_id !== "string" || typeof criterion.statement !== "string") return [];
        return [{ criterion_id: criterion.criterion_id, statement: criterion.statement }];
      }).slice(0, 8) : [];
      const decisionId = typeof responseBody.decision_id === "string" ? responseBody.decision_id : "";
      const criteriaShapeValid = Array.isArray(rawCriteria) && rawCriteria.length <= 8
        && acceptanceCriteria.length === rawCriteria.length;
      const goalContractAccepted = criteriaShapeValid
        && goalContract?.criteria_source === (acceptanceCriteria.length ? "caller_supplied" : "not_supplied")
        && tinyBrainExecutionState.setGoalContract(runState.executionId, decisionId, acceptanceCriteria);
      const steps = Array.isArray(dynamicPlan?.steps) ? dynamicPlan.steps.flatMap((item) => {
        if (!item || typeof item !== "object") return [];
        const step = item as Record<string, unknown>;
        if (typeof step.step_id !== "string" || typeof step.capability_name !== "string") return [];
        const bindings = Array.isArray(step.input_bindings) ? step.input_bindings.flatMap((item) => {
          if (!item || typeof item !== "object") return [];
          const b = item as Record<string, unknown>;
          if (typeof b.input_name !== "string" || typeof b.from_step !== "string" || typeof b.output_name !== "string") return [];
          return [{ input_name: b.input_name, from_step: b.from_step, output_name: b.output_name }];
        }).slice(0, 32) : [];
        const dependencyValues = step.depends_on ?? step.dependencies;
        return [{ step_id: step.step_id, capability_name: step.capability_name,
          dependencies: Array.isArray(dependencyValues)
            ? dependencyValues.filter((x): x is string => typeof x === "string").slice(0, 3)
            : [],
          input_bindings: bindings, approval_required: step.approval_required === true }];
      }).slice(0, 3) : [];
      const planBudget = routePlan?.budget as Record<string, unknown> | undefined;
      const maxSteps = typeof planBudget?.max_steps === "number" && Number.isInteger(planBudget.max_steps)
        ? Math.max(0, planBudget.max_steps) : 0;
      const maxToolCalls = typeof planBudget?.max_tool_calls === "number" && Number.isInteger(planBudget.max_tool_calls)
        ? Math.max(0, planBudget.max_tool_calls) : 0;
      const deadlineMs = typeof planBudget?.deadline_ms === "number" && Number.isInteger(planBudget.deadline_ms)
        ? Math.max(0, planBudget.deadline_ms) : 0;
      tinyBrainExecutionState.capBudget(runState.executionId, {
        max_steps: maxSteps, max_tool_calls: maxToolCalls, deadline_ms: deadlineMs,
      });
      const accepted = goalContractAccepted && dynamicPlan?.status === "proposed" && catalogSnapshot
        && hasValidatedPlanContracts(
          steps, catalogSnapshot, catalog, new Set(runState.attempts.map((attempt) => attempt.capability_name)),
        )
        && tinyBrainExecutionState.setPlan(runState.executionId, steps);
      if (!accepted) tinyBrainExecutionState.complete(runState.executionId);
      return { content: [{ type: "text", text: JSON.stringify({ ...responseBody, execution_id: runState.executionId }) }], isError: false };
    },
  );

  server.tool(
    "tiny_brain.execute_step",
    "Execute only the next read-only step from a tenant-bound Tiny Brain plan. Tower live handlers and all governance remain in force; approval-required and non-read steps stop for external approval.",
    { execution_id: z.string().uuid(), prompt: z.string().min(1).max(12_000), tool: z.string().min(1).max(96).regex(/^[A-Za-z0-9_-]+$/), arguments: z.record(z.string(), z.unknown()).optional().default({}) },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ execution_id, prompt, tool, arguments: toolArgs }, extra) => {
      const caller = RequestContextStore.get();
      const tenantId = caller?.authenticated === true && caller.tenantBound === true && caller.isGlobalAdmin !== true
        && /^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/.test(caller.tenantId ?? "") ? caller.tenantId : undefined;
      if (!tenantId) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "tenant_bound_gateway_context_required" }) }], isError: true };
      const snapshot = discoverForPrompt(prompt, catalog);
      const lookup = tinyBrainExecutionState.get({ executionId: execution_id, tenantId, prompt,
        catalogRevision: snapshot.capability_catalog_revision, snapshotId: snapshot.capability_snapshot_id });
      // বাংলা মন্তব্য (#3147): execution handle চেনা না গেলে reason-এর সাথে নির্দেশনা —
      // decision_id কখনোই execution handle নয়; handle আসে শুধু tenant-bound
      // tiny_brain.route response-এর execution_id ফিল্ড থেকে।
      if (!lookup.ok) return { content: [{ type: "text", text: JSON.stringify(
        lookup.reason === "execution_id_expired_or_unknown"
          ? { ok: false, reason: lookup.reason, hint: "execution_id must come from the execution_id field of a tenant-bound tiny_brain.route response — decision_id is never an execution handle." }
          : { ok: false, reason: lookup.reason }
      ) }], isError: true };
      const step = tinyBrainExecutionState.readyStep(execution_id);
      const described = catalog.describe(tool);
      if (!step || step.capability_name !== tool || !described.ok) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "tool_not_the_next_planned_step" }) }], isError: true };
      const annotations = described.tool.annotations as Record<string, unknown> | undefined;
      if (step.approval_required || described.tool.risk !== "read"
          || annotations?.readOnlyHint !== true || annotations.destructiveHint === true) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "approval_required" }) }], isError: true };
      }
      const args = { ...toolArgs };
      for (const binding of step.input_bindings) {
        if (Object.hasOwn(args, binding.input_name)) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "bound_input_override_refused" }) }], isError: true };
        const source = tinyBrainExecutionState.getStepOutput(execution_id, binding.from_step);
        if (!source || !Object.hasOwn(source, binding.output_name)) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "dependency_evidence_missing" }) }], isError: true };
        args[binding.input_name] = source[binding.output_name];
      }
      const validated = catalog.validatePartialArguments(tool, args);
      if (!validated.ok) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "invalid_arguments", detail: validated.error }) }], isError: true };
      if (!tinyBrainExecutionState.begin(execution_id)) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "execution_in_progress" }) }], isError: true };
      try {
        if (!tinyBrainExecutionState.consumeStep(execution_id)) {
          tinyBrainExecutionState.complete(execution_id);
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "execution_budget_exhausted" }) }], isError: true };
        }
        const result = await catalog.invoke(tool, validated.value, extra, { confirm: false });
        const failed = Boolean(result && typeof result === "object" && "isError" in result && result.isError === true);
        const downstream = lookup.state.planSteps.some((candidate) => candidate.dependencies.includes(step.step_id));
        let output: Record<string, unknown> | undefined;
        const hasOutputContract = Object.keys((described.tool.outputs ?? {}) as Record<string, unknown>).length > 0;
        if (!failed && result && typeof result === "object" && "structuredContent" in result
            && typeof result.structuredContent === "object" && result.structuredContent !== null) {
          const parsed = catalog.validateStructuredOutput(tool, result.structuredContent);
          if (parsed.ok) output = parsed.value;
        }
        if (!failed && (downstream || hasOutputContract) && !output) {
          tinyBrainExecutionState.record(execution_id, tool, "partial");
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: downstream
            ? "structured_dependency_evidence_unavailable" : "structured_result_evidence_unavailable" }) }], isError: true };
        }
        const evidenceRef = output
          ? createHash("sha256").update(JSON.stringify(output)).digest("hex")
          : undefined;
        const state = tinyBrainExecutionState.record(execution_id, tool, failed ? "failure" : "success", evidenceRef);
        if (!failed) {
          if (output && !tinyBrainExecutionState.saveStepOutput(execution_id, step.step_id, output)) {
            tinyBrainExecutionState.record(execution_id, tool, "partial");
            return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "structured_output_too_large_or_unavailable" }) }], isError: true };
          }
          tinyBrainExecutionState.markStepCompleted(execution_id, step.step_id);
        }
        if (!state) return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "execution_state_expired" }) }], isError: true };
        return result as { content: Array<{ type: "text"; text: string }> };
      } catch {
        tinyBrainExecutionState.record(execution_id, tool, "partial");
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "execution_interrupted_clarification_required" }) }], isError: true };
      } finally { tinyBrainExecutionState.end(execution_id); }
    },
  );

  server.tool(
    "tiny_brain.verify_outcome",
    "Submit criterion-level results to Tiny Brain's allowlisted verifier aggregator. This never executes actions or writes learning records; an allowlisted Gateway verifier must supply evidence hashes already observed in this run.",
    {
      execution_id: z.string().uuid(),
      prompt: z.string().min(1).max(12_000),
      results: z.array(z.object({
        criterion_id: z.string().min(1).max(32).regex(/^[a-z0-9][a-z0-9_-]{0,31}$/),
        status: z.enum(["satisfied", "partially_satisfied", "not_satisfied", "unverified"]),
        evidence_refs: z.array(z.string().regex(/^[a-f0-9]{64}$/i)).max(8).optional().default([]),
      }).strict()).min(1).max(8),
      blocker_code: z.enum([
        "permission_denied", "capability_unavailable", "missing_input", "budget_exhausted",
        "user_cancelled", "external_dependency_failed",
      ]).optional(),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ execution_id, prompt, results, blocker_code }) => {
      const base = getTinyBrainBaseUrl();
      if (!base) return { content: [{ type: "text", text: JSON.stringify(DISABLED_TINY_BRAIN) }], isError: true };
      const caller = RequestContextStore.get();
      const tenantId = caller?.authenticated === true && caller.tenantBound === true
        && caller.isGlobalAdmin !== true && /^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/.test(caller.tenantId ?? "")
        ? caller.tenantId : undefined;
      const verifierId = caller?.clientId;
      if (!tenantId || !verifierId || !/^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/.test(verifierId)) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "trusted_tenant_verifier_context_required" }) }], isError: true };
      }
      const snapshot = discoverForPrompt(prompt, catalog);
      const lookup = tinyBrainExecutionState.get({ executionId: execution_id, tenantId, prompt,
        catalogRevision: snapshot.capability_catalog_revision, snapshotId: snapshot.capability_snapshot_id });
      // বাংলা মন্তব্য (#3147): execution handle চেনা না গেলে reason-এর সাথে নির্দেশনা —
      // decision_id কখনোই execution handle নয়; handle আসে শুধু tenant-bound
      // tiny_brain.route response-এর execution_id ফিল্ড থেকে।
      if (!lookup.ok) return { content: [{ type: "text", text: JSON.stringify(
        lookup.reason === "execution_id_expired_or_unknown"
          ? { ok: false, reason: lookup.reason, hint: "execution_id must come from the execution_id field of a tenant-bound tiny_brain.route response — decision_id is never an execution handle." }
          : { ok: false, reason: lookup.reason }
      ) }], isError: true };
      const state = lookup.state;
      if (!tinyBrainExecutionState.allPlannedStepsComplete(execution_id)) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "plan_steps_not_complete" }) }], isError: true };
      }
      if (state.acceptanceCriteria.length === 0) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "explicit_acceptance_criteria_required" }) }], isError: true };
      }
      const expectedIds = new Set(state.acceptanceCriteria.map((criterion) => criterion.criterion_id));
      if (results.length !== expectedIds.size || results.some((result) => !expectedIds.has(result.criterion_id))) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "criterion_results_do_not_match_goal_contract" }) }], isError: true };
      }
      const availableEvidence = new Set(tinyBrainExecutionState.evidenceReferences(execution_id));
      for (const result of results) {
        if (result.status !== "unverified" && result.evidence_refs.length === 0) {
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "criterion_evidence_required" }) }], isError: true };
        }
        if (result.evidence_refs.some((reference) => !availableEvidence.has(reference.toLowerCase()))) {
          return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "evidence_not_observed_in_run" }) }], isError: true };
        }
      }
      const resp = await fetch(`${base}/v1/brain/outcome/evaluate`, {
        method: "POST",
        headers: getTinyBrainHeaders(),
        body: JSON.stringify({
          decision_id: state.decisionId,
          tenant_id: tenantId,
          acceptance_criteria: state.acceptanceCriteria,
          results: results.map((result) => ({
            criterion_id: result.criterion_id,
            status: result.status,
            evidence: result.evidence_refs.map((reference) => ({
              kind: "external_observation",
              reference,
              sha256: reference,
            })),
          })),
          verified_by: verifierId,
          ...(blocker_code ? { blocker_code } : {}),
        }),
      });
      const text = await resp.text();
      if (!resp.ok) return { content: [{ type: "text", text }], isError: true };
      let evaluation: Record<string, unknown>;
      try { evaluation = JSON.parse(text) as Record<string, unknown>; }
      catch { return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "invalid_evaluator_response" }) }], isError: true }; }
      if (evaluation.verifier_trusted !== true) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "verifier_not_allowlisted" }) }], isError: true };
      }
      const outcomeStatus = evaluation.status;
      if (outcomeStatus === "fulfilled" || outcomeStatus === "partially_fulfilled"
          || outcomeStatus === "blocked" || outcomeStatus === "unverified") {
        tinyBrainExecutionState.markEvaluated(execution_id, outcomeStatus);
      }
      return { content: [{ type: "text", text: JSON.stringify(evaluation) }], isError: false };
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

  server.tool(
    "tiny_brain.experience",
    "Record a bounded problem-solving experience (goal, strategy, outcome) to Tiny Brain's /v1/brain/experience so future plans can learn from it. Advisory learning data only — never execution authority; Tower governance and approval gates remain in force. Writes are rejected by Brain unless consent_to_learn is explicitly true, and verified results additionally require evidence plus a trusted verifier (this tool defaults to unverified). #2926: supply decision_id from a real tiny_brain.route response (Brain requires it — never fabricated) and optionally tenant_id; both are forwarded as-is, and a tenant-bound caller's own tenant is auto-attached when the param is absent. Disabled when TINY_BRAIN_URL is unset.",
    {
      goal: z.string().min(1).max(12_000).describe("Task goal text; Brain uses it transiently and does not persist the raw text"),
      strategy_key: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/).describe("Bounded strategy identifier"),
      strategy_steps: z.array(z.string().regex(/^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/)).max(8).optional().default([]).describe("Bounded strategy step identifiers (max 8)"),
      outcome: z.enum(["success", "failure", "partial"]).describe("Observed outcome of the attempt"),
      consent_to_learn: z.boolean().optional().default(false).describe("Explicit consent to store this experience; Brain returns 403 without it"),
      verified: z.boolean().optional().default(false).describe("Only true with verification evidence and a trusted verifier"),
      verified_by: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/).optional().describe("Verifier identifier when verified=true"),
      verification_evidence: z.array(z.object({
        kind: z.enum(["test", "metric", "user_acceptance", "external_observation"]),
        reference: z.string().min(1).max(64),
        sha256: z.string().regex(/^[a-fA-F0-9]{64}$/),
      }).strict()).max(8).optional().default([]).describe("Evidence entries when verified=true (Brain rejects verified results without them)"),
      // বাংলা মন্তব্য (#3147): schema-রে বাধ্যতামূলক না করে runtime-এ বলবৎ — কারণ
      // টুল DISABLED থাকলে (TINY_BRAIN_URL নেই) caller কোনো decision_id পাবেই না;
      // schema-gate করলে সৎ DISABLED এনভেলপটাই অগম্য হয়ে যেত। enabled হলে অনুপস্থিতি
      // স্পষ্ট এররে ফেরে — #2926-এর no-fabrication গ্যারান্টি অক্ষত।
      decision_id: z.string().uuid().optional()
        .describe("Real decision_id from a tiny_brain.route response; required when Tiny Brain is enabled (Brain 422 without it). Forwarded as-is — never fabricated"),
      tenant_id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/).optional()
        .describe("Tenant scope for this experience; when absent, a tenant-bound caller's own tenant is auto-attached, and when supplied it must match that identity (fail-closed)"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ goal, strategy_key, strategy_steps, outcome, consent_to_learn, verified, verified_by, verification_evidence, decision_id, tenant_id }) => {
      const base = getTinyBrainBaseUrl();
      if (!base) {
        return { content: [{ type: "text", text: JSON.stringify(DISABLED_TINY_BRAIN) }], isError: false };
      }
      // #2926: টেন্যান্ট-স্কোপ — explicit param বাউন্ড caller-এর নিজ identity-র সাথে
      // মিলতে হবে (cross-tenant write fail-closed); param অনুপস্থিত হলে বাউন্ড
      // tenant auto-attach হয় (tiny_brain.route-এর একই ডেরিভেশন)।
      const caller = RequestContextStore.get();
      const boundTenant = caller?.authenticated === true && caller.tenantBound === true
        && caller.isGlobalAdmin !== true && /^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$/.test(caller.tenantId ?? "")
        ? caller.tenantId
        : undefined;
      if (tenant_id && boundTenant && tenant_id !== boundTenant) {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "tenant_id_mismatch_with_bound_caller" }) }], isError: true };
      }
      try {
        const resp = await fetch(`${base}/v1/brain/experience`, {
          method: "POST",
          headers: getTinyBrainExperienceHeaders(),
          body: JSON.stringify({
            goal,
            strategy: { key: strategy_key, steps: strategy_steps },
            outcome,
            consent_to_learn,
            verified,
            ...(verified ? { verified_by: verified_by ?? "unverified", verification_evidence } : {}),
            ...(decision_id ? { decision_id } : {}),
            ...(tenant_id ? { tenant_id } : boundTenant ? { tenant_id: boundTenant } : {}),
          }),
        });
        const text = await resp.text();
        return { content: [{ type: "text", text }], isError: !resp.ok };
      } catch {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "brain_unreachable" }) }], isError: true };
      }
    },
  );

  // #3306: Verified Agent-to-Brain Continuous Teaching — Quarantine → ৪-গেট →
  // Live Adoption। Intake কোনো এজেন্টই করতে পারে (brain token), কিন্তু promotion
  // শুধুই Brain-এর deterministic গেটে (schema/hygiene → anti-poisoning →
  // beneficial-proof) — কোনো এজেন্ট সরাসরি লাইভ Brain বদলাতে পারে না। Raw goal
  // কোনোখানে persist হয় না।
  server.tool(
    "tiny_brain.teach",
    "Teach Tiny Brain a verified strategy packet (goal + strategy steps + evidence). The packet lands in Quarantine and is promoted to live learning ONLY after Brain's deterministic 4-gate verification (schema/hygiene, anti-poisoning, beneficial-proof vs current behavior, bounded golden regression). consent_to_learn must be true; raw goal text is never persisted. Advisory learning data only — never execution authority. Disabled when TINY_BRAIN_URL is unset.",
    {
      teacher_agent: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/).describe("Bounded teaching-agent identifier (recorded for trust-ladder + rate limiting)"),
      category: z.enum(["planning", "multilingual_bn", "security", "routing", "tooling"]).describe("Knowledge category; must match the bounded set"),
      goal: z.string().min(1).max(800).describe("Task goal text the strategy solves; Brain uses it transiently (beneficial proof) and never persists the raw text"),
      strategy_key: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,63}$/).describe("Lowercase bounded strategy identifier"),
      strategy_steps: z.array(z.string().regex(/^[a-z0-9][a-z0-9:_-]{0,63}$/)).min(1).max(8).describe("Lowercase bounded strategy step identifiers (1-8)"),
      notes: z.string().max(400).optional().default("").describe("Optional short teaching rationale (hygiene-scanned)"),
      evidence: z.array(z.object({
        kind: z.enum(["test", "metric", "user_acceptance", "external_observation"]),
        reference: z.string().min(1).max(64),
        sha256: z.string().regex(/^[a-fA-F0-9]{64}$/),
      }).strict()).max(8).optional().default([]).describe("Verification evidence for the claimed strategy"),
      consent_to_learn: z.boolean().describe("Must be explicitly true; Brain rejects consentless teaching"),
    },
    { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    async ({ teacher_agent, category, goal, strategy_key, strategy_steps, notes, evidence, consent_to_learn }) => {
      const base = getTinyBrainBaseUrl();
      if (!base) {
        return { content: [{ type: "text", text: JSON.stringify(DISABLED_TINY_BRAIN) }], isError: false };
      }
      try {
        const resp = await fetch(`${base}/v1/brain/teach`, {
          method: "POST",
          headers: getTinyBrainHeaders(),
          body: JSON.stringify({
            teacher_agent,
            category,
            goal,
            strategy_key,
            strategy_steps,
            notes,
            evidence,
            consent_to_learn,
          }),
        });
        const text = await resp.text();
        return { content: [{ type: "text", text }], isError: !resp.ok };
      } catch {
        return { content: [{ type: "text", text: JSON.stringify({ ok: false, reason: "brain_unreachable" }) }], isError: true };
      }
    },
  );
}
