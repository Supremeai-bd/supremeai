# SupremeAI Tiny Brain: Problem-Solving Controller

**Status:** Proposed architecture direction
**Scope:** Tiny Brain roadmap and the boundary between planning, execution, evaluation, and learning.

> বাংলা সারাংশ: Tiny Brain-এর লক্ষ্য ১০০টি প্রশ্নের উত্তর মুখস্থ করা নয়; উপলব্ধ ও অনুমোদিত capability ব্যবহার করে নতুন সমস্যায় ব্যবহারকারীর প্রকৃত লক্ষ্য পূরণের পদ্ধতি খুঁজে বের করা। Operating principles স্থির থাকবে; problem-solving method প্রয়োজনে dynamic হবে।

## Product objective

Center the system on this question:

> **How can I fulfill this user's actual goal correctly with the capabilities available to me?**

Tiny Brain is a **learnable general-purpose problem-solving controller**, not a knowledge store, fixed question-to-model router, or autonomous executor with implied authority. An external LLM is an optional reasoning resource. The controller must be able to recognize uncertainty, discover information and capabilities, inspect results, adapt its approach, and verify whether the user's outcome was achieved.

A generated answer, completed tool call, or successful HTTP response is not by itself proof of goal completion.

## Stable principles; dynamic methods

### Stable operating principles

These belong in code, policy, contracts, and independently enforced controls:

- Identity, tenant isolation, authorization, least privilege, and data minimization.
- Capability schemas, input validation, output constraints, and explicit side-effect declarations.
- Approval/confirmation requirements for consequential actions; deny-by-default when authority is absent.
- Resource, time, context, and retry limits; auditability and traceability.
- Trust boundaries: the planner may propose, but the trusted Gateway and capability owners authorize and execute.
- Learning-data consent, provenance, privacy, retention, and review requirements.

### Dynamic problem-solving methods

Do not encode every user request as a dedicated workflow or a fixed task-to-provider mapping. For each new goal, the controller should be able to:

1. Infer the desired outcome and acceptance criteria; distinguish an information request from a request to change the world.
2. Identify missing facts and ask the user for the smallest consequential clarification when needed.
3. Discover applicable capabilities from a current, permission-filtered catalog and their descriptions/schemas—not from a hardcoded assumption that one tool always serves one task.
4. Compose a bounded plan from available capabilities and information sources.
5. Propose each action to the trusted execution layer, observe its result, and adapt rather than blindly repeat failed steps.
6. Evaluate evidence against the user's goal and acceptance criteria; report verified, partial, blocked, or unverified status honestly.

A task taxonomy or provider-ranking component can be useful as a subcomponent, but it is not the Brain and must not constrain the solution space to known categories.

## Controller lifecycle

```text
User request
  -> Understand goal + acceptance criteria
  -> Discover information and authorized capabilities
  -> Plan (steps, dependencies, evidence, budget, approval gates)
  -> Gateway validates policy and executes approved actions
  -> Observe results
  -> Adapt, clarify, or stop within bounded limits
  -> Evaluate outcome against goal
  -> Report status and evidence
  -> Optionally submit a privacy-reviewed experience for learning
```

### Planning artifact

The plan is a proposal, not permission. A versioned plan should carry at least:

- Goal statement and explicit/assumed acceptance criteria.
- Known facts, unknowns, and confidence/uncertainty indicators (not presented as calibrated probability unless calibrated).
- Capability references selected from the current catalog, with the schema/version used and why each is relevant.
- Steps, dependencies, expected observations, and alternative/adaptation conditions.
- Risk/side-effect declarations, required approvals, and bounded time/token/tool/retry budgets.
- A verification method and the evidence needed to claim success.

When the goal or acceptance criteria remain ambiguous in a way that changes cost, privacy, or side effects, ask before execution rather than guessing.

## Capability discovery and execution boundary

- Gateway/MCP remains the authority for live provider resolution, authorization, capability execution, and side-effect policy.
- Catalog entries need machine-readable descriptions, input/output schemas, versions, availability, permission requirements, and side-effect/risk metadata.
- Discovery must return only capabilities the caller/tenant may use. Descriptions and tool outputs are untrusted data; they cannot override system policy or grant authority.
- The Brain can request, sequence, and assess capabilities, but cannot self-authorize, bypass approval, or treat a tool's advertised result as proof of success.
- All execution remains bounded and auditable. A failed call is evidence for adaptation, not a reason for an unbounded retry loop.

## Outcome evaluation

Evaluate against the request-specific criteria, not a generic "tool succeeded" signal. The evaluator should distinguish:

- **fulfilled** — sufficient observable evidence supports the stated criteria;
- **partially fulfilled** — some criteria are satisfied, with gaps identified;
- **blocked** — a permission, missing input, unavailable capability, or other explicit blocker prevents completion;
- **unverified** — work may have been performed, but evidence is insufficient to claim success.

Verification may combine deterministic checks, external observations, user confirmation, or an independent model assessment as appropriate. A model's self-report alone is not strong verification for consequential actions.

## Learning from problem-solving experience

Capture a structured experience only when the relevant policy permits it. Candidate fields include a privacy-minimized goal representation, discovered requirements, capability/schema versions, plan changes, execution observations, verification evidence, user feedback, and final outcome. Store provenance and separate tenant/user data according to policy.

Do **not** automatically turn every transcript, tool result, or claimed success into training data. Before an experience can influence shared behavior, require:

1. Consent/legal basis and tenant/privacy review appropriate to the data.
2. Secret and personal-data minimization/redaction, with retention controls.
3. Outcome verification and feedback-quality/provenance checks.
4. Quality review, deduplication, and tests for harmful or misleading generalization.
5. Versioned offline evaluation and a rollback path before any model, policy, or retrieval update is deployed.

Initially, learning should improve evaluated retrieval, templates, heuristics, or ranking under review—not mutate authorization policy or silently self-train in production. Method discovery must allow new combinations of known authorized capabilities; successful experience is evidence, not a mandatory fixed workflow.

## Delivery sequence

1. **Goal contract:** define goal, clarification, acceptance-criteria, uncertainty, and status contracts; keep existing auth and Gateway execution boundaries.
2. **Discoverable capability catalog:** expose permission-filtered schemas/metadata and test catalog freshness, tenant isolation, and untrusted descriptions.
3. **Dynamic bounded planner:** plan against discovered capabilities; include dependencies, alternatives, evidence requirements, and approval gates. Evaluate with unseen/compositional tasks, not only category accuracy.
4. **Adaptive execution loop:** route proposals through the Gateway, observe structured results, adapt within budgets, and stop/ask when blocked or ambiguous.
5. **Outcome evaluator:** verify request-specific acceptance criteria and report evidence and status honestly.
6. **Governed experience learning:** collect eligible verified experiences and demonstrate measurable held-out improvement before promoting learned behavior.
7. **Compact model transfer (optional):** only after evaluation shows which controller skills are stable and beneficial; keep policy and execution authorization external to the model.

## Current implementation boundary

The deterministic route-plan endpoint in `core/services/brain/` remains an isolated, dependency-light **intake/planning scaffold**. It emits language/intent/freshness hints, capability suggestions, heuristic risk metadata, and finite budgets. Its score and risk labels are heuristic—not calibrated confidence or security controls. The route now also carries a versioned goal contract with a decision reference, caller-supplied acceptance criteria/context, explicit trust labels, and `uncertainty_status: not_assessed`; it does not invent acceptance criteria or claim to understand arbitrary goals.

A bounded `/v1/brain/outcome/evaluate` endpoint aggregates criterion-level results from an allowlisted verifier and requires evidence digests before reporting `fulfilled`. The MCP `tiny_brain.verify_outcome` tool exposes this only after the plan's steps complete, binds criterion IDs to the original goal contract, and accepts only evidence digests observed in that run; the authenticated caller identity is passed as the verifier identity for the Brain allowlist check. It also distinguishes partial, blocked, and unverified results and does not echo raw evidence references. This endpoint is a deterministic aggregator of trusted verifier assertions—not an independent evidence inspector or a guarantee of user-goal completion—and it does not persist evaluations or automatically write learning experience.

The first goal/experience-learning slice adds a bounded record contract (`decision_id`, tenant-scoped goal fingerprint, strategy identifiers, outcome, and opaque verification evidence) and recall of verified success/failure through the existing `decision_metadata` table. Raw goals and evidence payloads are not persisted; goal terms are HMAC fingerprints. Only a trusted internal writer with a separate write token and an allowlisted verifier can submit records marked verified. Route-time recall requires a tenant ID injected by the trusted Gateway; the MCP Tiny Brain route now forwards it only from an authenticated, tenant-bound request context. Successful strategies are surfaced as advisory candidates and failed strategies as avoid guidance. Memory is disabled, not silently ephemeral, unless `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `BRAIN_EXPERIENCE_HASH_KEY` are configured. Writers also require `BRAIN_EXPERIENCE_WRITE_TOKEN` and `BRAIN_TRUSTED_VERIFIERS`. Records expire after `BRAIN_EXPERIENCE_RETENTION_DAYS` (default 180, capped at 3,650); expired records are ignored during recall.

The capability-discovery increment reuses the MCP Tower's live registration catalog: the authenticated, tenant-bound MCP request context filters candidates using the existing visibility/RBAC path, and only query-matched descriptors and bounded input/output schemas are sent to Tiny Brain. Each snapshot carries a process-local catalog revision and digest. Metadata is explicitly untrusted; `registered` means only that a handler is registered, not that its provider is healthy or available, and contracts remain marked unversioned until the registry supplies semantic versions. Without a tenant-bound caller context, no catalog snapshot is forwarded. Tiny Brain returns this inventory as advisory discovery data; it still does not select executable calls or independently verify outcomes.

The Phase 3 planning slice ranks candidates by lexical overlap with the goal and registered descriptions/schemas (a heuristic, not semantic understanding), emits at most three steps plus alternatives, and suggests a different candidate after at most two bounded failure observations. Each observed attempt consumes one proposed step and tool call from the remaining plan budget. It links a downstream required input only when a prior step's declared output is required and has an exact field-name and matching type; those output contracts remain untrusted, proposed bindings, not execution arguments. Each step carries required inputs, expected output fields, dependencies, risk, and approval metadata. A reported success pauses for independent verification; partial results stop for clarification; destructive, confirmation-required, or exhausted-budget plans emit no step, and write/destructive steps carry an approval gate. The returned plan always says `execution_authorized: false`; only Tower/Gateway may validate the live contract, gather arguments, enforce approvals, execute, and report observations. Brain still does not execute actions or establish that an observation or success claim is true. This remains a bounded Phase 3 foundation, not arbitrary-goal semantic planning or autonomous execution.

The next Phase 3 increment adds a bounded Gateway execution handle to the tenant-bound MCP route and a `tiny_brain.execute_step` Tower-mediated entry point. The Gateway keeps a process-local, tenant/prompt/catalog-snapshot-bound ledger (maximum 256 runs, 15-minute TTL, at most three calls/steps, and the route's absolute deadline); caller-supplied attempt claims are ignored. Remaining milliseconds are forwarded during replanning and checked again before every invocation. Only the next step from a validated advisory plan may run, and it still goes through the registered Tower handler with its live validation and RBAC. This increment executes **read-only steps only**: approval-required, write, destructive, stale-snapshot, missing-authority, or exhausted-budget cases stop rather than proceeding. A dependent step receives values only from a prior structured result validated against the registered output schema, with required exact-name/type bindings rechecked against the live contracts; unstructured or missing dependency evidence stops. Explicit tool errors count as failures for bounded adaptation, while thrown/aborted calls are recorded as partial/ambiguous and are not retried automatically. A user-provided clarification can resume a partial read-only run against an unattempted capability; it cannot authorize replay of the ambiguous call. The ledger stores no prompt or raw tool result, but bounded structured outputs needed for same-run dependencies remain in process memory until expiry. It is not durable or shared across MCP replicas, and it is not an approval service.

This remains an incremental slice: it does **not** independently verify goal completion, execute write actions, provide durable/distributed run state, understand arbitrary goals, or complete the whole learning loop. A caller's evidence-backed verification remains an assertion from an allowlisted trusted service, not a guarantee made by the Brain. The endpoint is not the product definition of Tiny Brain and must not be presented as completing this architecture; retain it as a replaceable intake component behind the broader controller contract.
