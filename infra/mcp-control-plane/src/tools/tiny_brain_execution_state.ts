import { createHash, randomUUID } from "node:crypto";

export type BrainExecutionOutcome = "success" | "failure" | "partial";

export interface BrainExecutionAttempt {
  capability_name: string;
  outcome: BrainExecutionOutcome;
  evidence_ref?: string;
}

export interface BrainExecutionBudget {
  max_steps: number;
  max_tool_calls: number;
  deadline_ms: number;
}

export interface BrainPlanStep {
  step_id: string;
  capability_name: string;
  dependencies: string[];
  input_bindings: Array<{ input_name: string; from_step: string; output_name: string }>;
  approval_required: boolean;
}

export interface BrainAcceptanceCriterion {
  criterion_id: string;
  statement: string;
}

export type BrainOutcomeStatus = "fulfilled" | "partially_fulfilled" | "blocked" | "unverified";

export interface BrainExecutionState {
  executionId: string;
  decisionId: string;
  acceptanceCriteria: BrainAcceptanceCriterion[];
  outcomeStatus: BrainOutcomeStatus | null;
  tenantId: string;
  promptDigest: string;
  catalogRevision: number;
  snapshotId: string;
  remainingBudget: BrainExecutionBudget;
  attempts: BrainExecutionAttempt[];
  planSteps: BrainPlanStep[];
  completedSteps: string[];
  stepOutputs: Record<string, Record<string, unknown>>;
  adaptationCount: number;
  complete: boolean;
  expiresAt: number;
  deadlineAt: number;
}

const MAX_RUNS = 256;
const RUN_TTL_MS = 15 * 60_000;
const MAX_ADAPTATIONS = 2;
const MAX_PLAN_STEPS = 3;

function digestPrompt(prompt: string): string {
  return createHash("sha256").update(prompt).digest("hex");
}

/** Process-local, tenant-bound run ledger. It stores only prompt digests and bounded structured outputs needed for schema-linked steps. */
export class TinyBrainExecutionStateStore {
  private readonly states = new Map<string, BrainExecutionState>();
  private readonly inFlight = new Set<string>();

  create(args: {
    tenantId: string;
    prompt: string;
    catalogRevision: number;
    snapshotId: string;
    budget: BrainExecutionBudget;
  }): BrainExecutionState {
    this.prune();
    while (this.states.size >= MAX_RUNS) {
      const oldest = this.states.keys().next().value as string | undefined;
      if (!oldest) break;
      this.states.delete(oldest);
    }
    const now = Date.now();
    const state: BrainExecutionState = {
      executionId: randomUUID(),
      decisionId: "",
      acceptanceCriteria: [],
      outcomeStatus: null,
      tenantId: args.tenantId,
      promptDigest: digestPrompt(args.prompt),
      catalogRevision: args.catalogRevision,
      snapshotId: args.snapshotId,
      remainingBudget: {
        max_steps: Math.min(MAX_PLAN_STEPS, Math.max(0, args.budget.max_steps)),
        max_tool_calls: Math.min(MAX_PLAN_STEPS, Math.max(0, args.budget.max_tool_calls)),
        deadline_ms: Math.min(30_000, Math.max(0, args.budget.deadline_ms)),
      },
      attempts: [],
      planSteps: [],
      completedSteps: [],
      stepOutputs: {},
      adaptationCount: 0,
      complete: false,
      expiresAt: now + RUN_TTL_MS,
      deadlineAt: now + Math.min(30_000, Math.max(0, args.budget.deadline_ms)),
    };
    this.states.set(state.executionId, state);
    return this.copy(state);
  }

  get(args: {
    executionId: string;
    tenantId: string;
    prompt: string;
    catalogRevision: number;
    snapshotId: string;
  }): { ok: true; state: BrainExecutionState } | { ok: false; reason: string } {
    this.prune();
    const state = this.states.get(args.executionId);
    if (!state) return { ok: false, reason: "execution_id_expired_or_unknown" };
    if (state.tenantId !== args.tenantId) return { ok: false, reason: "tenant_mismatch" };
    if (state.promptDigest !== digestPrompt(args.prompt)) return { ok: false, reason: "goal_mismatch" };
    if (state.catalogRevision !== args.catalogRevision || state.snapshotId !== args.snapshotId) {
      return { ok: false, reason: "catalog_snapshot_stale" };
    }
    return { ok: true, state: this.copy(state) };
  }

  setGoalContract(executionId: string, decisionId: string, criteria: BrainAcceptanceCriterion[]): boolean {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now() || !/^[0-9a-f-]{36}$/i.test(decisionId) || criteria.length > 8) return false;
    const ids = new Set<string>();
    for (const criterion of criteria) {
      if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(criterion.criterion_id)
          || !criterion.statement.trim() || criterion.statement.length > 280 || ids.has(criterion.criterion_id)) return false;
      ids.add(criterion.criterion_id);
    }
    state.decisionId = decisionId;
    state.acceptanceCriteria = criteria.map((criterion) => ({ ...criterion }));
    state.outcomeStatus = null;
    return true;
  }

  evidenceReferences(executionId: string): string[] {
    const state = this.states.get(executionId);
    return state ? [...new Set(state.attempts.flatMap((attempt) => attempt.evidence_ref ? [attempt.evidence_ref] : []))] : [];
  }

  allPlannedStepsComplete(executionId: string): boolean {
    const state = this.states.get(executionId);
    return Boolean(state && state.planSteps.length > 0
      && state.planSteps.every((step) => state.completedSteps.includes(step.step_id)));
  }

  markEvaluated(executionId: string, status: BrainOutcomeStatus): void {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return;
    state.outcomeStatus = status;
    state.complete = true;
    state.expiresAt = Date.now() + RUN_TTL_MS;
  }

  resumeAfterClarification(executionId: string): boolean {
    const state = this.states.get(executionId);
    if (!state || !state.complete || state.expiresAt <= Date.now() || state.deadlineAt <= Date.now()) return false;
    if (state.attempts.at(-1)?.outcome !== "partial") return false;
    state.complete = false;
    state.planSteps = [];
    state.completedSteps = [];
    state.stepOutputs = {};
    return true;
  }

  begin(executionId: string): boolean {
    if (this.inFlight.has(executionId)) return false;
    this.inFlight.add(executionId);
    return true;
  }

  end(executionId: string): void {
    this.inFlight.delete(executionId);
  }

  capBudget(executionId: string, budget: BrainExecutionBudget): void {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return;
    state.remainingBudget.max_steps = Math.min(state.remainingBudget.max_steps, Math.max(0, budget.max_steps));
    state.remainingBudget.max_tool_calls = Math.min(state.remainingBudget.max_tool_calls, Math.max(0, budget.max_tool_calls));
    const deadline = Math.min(30_000, Math.max(0, budget.deadline_ms));
    state.remainingBudget.deadline_ms = Math.min(state.remainingBudget.deadline_ms, deadline);
    state.deadlineAt = Math.min(state.deadlineAt, Date.now() + deadline);
  }

  setPlan(executionId: string, steps: BrainPlanStep[]): boolean {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now() || state.complete) return false;
    if (state.deadlineAt <= Date.now() || state.remainingBudget.deadline_ms <= 0
        || steps.length > state.remainingBudget.max_steps || steps.length > state.remainingBudget.max_tool_calls) return false;
    state.completedSteps = [];
    state.stepOutputs = {};
    state.planSteps = steps.slice(0, MAX_PLAN_STEPS).map((step) => ({
      step_id: step.step_id.slice(0, 32),
      capability_name: step.capability_name.slice(0, 96),
      dependencies: step.dependencies.slice(0, MAX_PLAN_STEPS),
      input_bindings: step.input_bindings.slice(0, 32).map((binding) => ({
        input_name: binding.input_name.slice(0, 96),
        from_step: binding.from_step.slice(0, 32),
        output_name: binding.output_name.slice(0, 96),
      })),
      approval_required: step.approval_required === true,
    }));
    return true;
  }

  readyStep(executionId: string): BrainPlanStep | null {
    const state = this.states.get(executionId);
    if (!state || state.complete || state.expiresAt <= Date.now()) return null;
    return state.planSteps.find((step) =>
      !state.completedSteps.includes(step.step_id)
      && step.dependencies.every((dependency) => state.completedSteps.includes(dependency))
    ) ?? null;
  }

  saveStepOutput(executionId: string, stepId: string, output: Record<string, unknown>): boolean {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return false;
    let serialized: string;
    try {
      serialized = JSON.stringify(output);
    } catch (err) {
      console.debug('[tb-state] step output not serializable:', err);
      return false;
    }
    if (serialized.length > 32_000) return false;
    state.stepOutputs[stepId] = JSON.parse(serialized) as Record<string, unknown>;
    return true;
  }

  getStepOutput(executionId: string, stepId: string): Record<string, unknown> | null {
    const output = this.states.get(executionId)?.stepOutputs[stepId];
    return output ? JSON.parse(JSON.stringify(output)) as Record<string, unknown> : null;
  }

  markStepCompleted(executionId: string, stepId: string): void {
    const state = this.states.get(executionId);
    if (state && !state.completedSteps.includes(stepId)) {
      state.completedSteps = [...state.completedSteps, stepId].slice(-MAX_PLAN_STEPS);
    }
  }

  consumeStep(executionId: string): boolean {
    const state = this.states.get(executionId);
    if (!state || state.complete || state.expiresAt <= Date.now() || state.deadlineAt <= Date.now()) return false;
    if (state.remainingBudget.max_steps <= 0 || state.remainingBudget.max_tool_calls <= 0) return false;
    state.remainingBudget.max_steps -= 1;
    state.remainingBudget.max_tool_calls -= 1;
    return true;
  }

  record(executionId: string, capabilityName: string, outcome: BrainExecutionOutcome, evidenceRef?: string): BrainExecutionState | null {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return null;
    state.attempts.push({
      capability_name: capabilityName,
      outcome,
      ...(evidenceRef && /^[a-f0-9]{64}$/.test(evidenceRef) ? { evidence_ref: evidenceRef } : {}),
    });
    state.attempts = state.attempts.slice(-MAX_PLAN_STEPS);
    if (outcome === "failure") state.adaptationCount = Math.min(MAX_ADAPTATIONS, state.adaptationCount + 1);
    if (outcome !== "success") state.complete = outcome === "partial" || state.adaptationCount >= MAX_ADAPTATIONS;
    if (state.deadlineAt <= Date.now()) state.complete = true;
    state.expiresAt = Date.now() + RUN_TTL_MS;
    return this.copy(state);
  }

  complete(executionId: string): BrainExecutionState | null {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return null;
    state.complete = true;
    state.expiresAt = Date.now() + RUN_TTL_MS;
    return this.copy(state);
  }

  /** Replan envelope for Brain; values come only from this run's bounded state. */
  continuation(executionId: string): {
    attempts: BrainExecutionAttempt[];
    adaptationCount: number;
    remainingBudget: BrainExecutionBudget;
    acceptanceCriteria: BrainAcceptanceCriterion[];
  } | null {
    const state = this.states.get(executionId);
    if (!state || state.expiresAt <= Date.now()) return null;
    return {
      attempts: state.attempts.slice(-MAX_PLAN_STEPS),
      adaptationCount: state.adaptationCount,
      acceptanceCriteria: state.acceptanceCriteria.map((criterion) => ({ ...criterion })),
      remainingBudget: {
        ...state.remainingBudget,
        deadline_ms: Math.max(0, Math.min(state.remainingBudget.deadline_ms, state.deadlineAt - Date.now())),
      },
    };
  }

  private prune(): void {
    const now = Date.now();
    for (const [id, state] of this.states) {
      if (state.expiresAt <= now && !this.inFlight.has(id)) this.states.delete(id);
    }
  }

  private copy(state: BrainExecutionState): BrainExecutionState {
    return {
      ...state,
      remainingBudget: { ...state.remainingBudget },
      acceptanceCriteria: state.acceptanceCriteria.map((criterion) => ({ ...criterion })),
      attempts: state.attempts.map((attempt) => ({ ...attempt })),
      planSteps: state.planSteps.map((step) => ({
        ...step,
        dependencies: [...step.dependencies],
        input_bindings: step.input_bindings.map((binding) => ({ ...binding })),
      })),
      completedSteps: [...state.completedSteps],
      stepOutputs: JSON.parse(JSON.stringify(state.stepOutputs)) as Record<string, Record<string, unknown>>,
    };
  }
}

export const tinyBrainExecutionState = new TinyBrainExecutionStateStore();
