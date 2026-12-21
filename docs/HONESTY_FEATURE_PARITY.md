# Honesty-Feature Parity — Gateway vs Core

> **Provenance:** F6 duplication audit ([#2547](https://github.com/Supremeai-bd/supremeai/issues/2547)) recommendation **R2**, motivated by verdict **V4** — *honesty-feature drift is the biggest consolidation risk* (gateway-only F1–F4 adapters vs core-only curriculum/recall).
> **Anchor:** [`MASTER_SIMPLIFICATION_PLAN.md`](MASTER_SIMPLIFICATION_PLAN.md) rows 86–90 (journey-based stance, **M06 before M07**) — this document **restates the existing stance with file evidence; it creates no new policy**.
> **Snapshot:** `c7ea5e1` @ 2026-12-20. Every row below is grep-verified at that commit.
> **Scope:** docs-only. Consolidation/migration work happens in separate issues/PRs (`Refs #4 + #2547`).

## Why this table exists

The two live chat surfaces carry honesty-adjacent behavior in **different places**:

- **Gateway** (`gateway/service/` — production `/v1/chat/completions` path) owns the Brain-contract adapters (F1–F4 of the #2514 ladder).
- **Core** (`core/` — `/api/chat` + SSE routers) owns the honesty curriculum, recall and context machinery.

Neither side imports the other's honesty modules. Without an ownership map, a feature added to one surface silently drifts from the other (F6 verdict V4).

## Group A — Gateway-only honesty features

| # | Feature | Location (verified) | How it enters chat | Status | Decision anchor |
|---|---|---|---|---|---|
| A1 | **F1 advisory plan inject** (flag-gated, fail-open) | [`gateway/service/brain_adapter.py`](../apps/gateway/service/brain_adapter.py) `fetch_advisory_plan` / `format_advisory_block` | imported at [`gateway/service/context_compiler.py:390`](../apps/gateway/service/context_compiler.py) | Live (F1, #2516 → #2514) | #4 Brain contract |
| A2 | **F2 experience writer** (bounded turn outcome → `POST /v1/brain/experience`, token-gated) | [`gateway/service/brain_adapter.py`](../apps/gateway/service/brain_adapter.py) §"F2 experience writer" (`EXPERIENCE_ENDPOINT`, `BRAIN_EXPERIENCE_WRITE_TOKEN` gates) | wired through the answer-metadata seam [`gateway/service/model_routes.py`](../apps/gateway/service/model_routes.py) `_attach_answer_metadata` | Live (F2, #2527 → #2514) | #4 Brain contract |
| A3 | **F3 clarification route-emit** (`needs_clarification` status surfaced to the client) | [`gateway/service/source_discovery_chat.py:41`](../apps/gateway/service/source_discovery_chat.py) reads the contract status emitted by core Brain | contract status flows core → gateway (see Group C) | Live (F3, #2534 → #2514) | #4 Brain contract (source of truth in core) |
| A4 | **F4 evidence-gated `verification` label** on task-like non-stream answers | [`gateway/service/brain_adapter.py`](../apps/gateway/service/brain_adapter.py) `build_verification_report` / `attach_verification_label`; attached at [`gateway/service/model_routes.py:44`](../apps/gateway/service/model_routes.py) | response-body field on completed answers | Live (F4, #2539 → #2514) | #4 Brain contract |

## Group B — Core-only honesty features

| # | Feature | Location (verified) | Core consumers | Status | Decision anchor |
|---|---|---|---|---|---|
| B1 | **Honesty curriculum** (prompt block loaded once per process) | [`core/services/honesty/curriculum.py`](../apps/core/services/honesty/curriculum.py) (`load_curriculum`, `prompt_block`) | [`core/api/routes/chat.py:24-26`](../apps/core/api/routes/chat.py), `core/api/routes/deep_research.py`, `core/agents/runtime/agent_factory.py` | Live — **no gateway counterpart** | core chat |
| B2 | **Knowledge recall** | [`core/services/knowledge/recall.py`](../apps/core/services/knowledge/recall.py) (+ `core/services/knowledge/__init__.py`, `core/services/brain/experience_store.py`) | core chat / knowledge pipeline | Live — **no gateway counterpart** | core chat |
| B3 | **i18n gating** | [`core/i18n/__init__.py`](../apps/core/i18n/__init__.py) (also referenced from `core/api/routes/chat.py`, `core/context_engine/budget.py`, `core/feature_flags.py`) | core chat + context budget | Live — **no gateway counterpart** | core chat |
| B4 | **ContextEngine budget** | [`core/context_engine/`](../apps/core/context_engine/) (`budget.py`) | core `/api/chat` context assembly | Live — gateway has its own [`gateway/service/context_compiler.py`](../apps/gateway/service/context_compiler.py) (F6 P2: two context stacks) | M-plan journey rows (context belongs to the journey that serves it) |
| B5 | **Golden goal-contract structural rule** (uncertainty assessed by rule, not vibes) | [`core/services/brain/golden_goal_contract.py`](../apps/core/services/brain/golden_goal_contract.py) | consumed by B6 | Live | #4 Brain contract |

## Group C — Shared, single-source (keep it single-source)

| # | Feature | Source of truth | Gateway side | Rule |
|---|---|---|---|---|
| C1 | **`uncertainty_status`** (`not_assessed` / `needs_clarification` / `clarified`) | [`core/services/brain/main.py:222`](../apps/core/services/brain/main.py) field, `assess_uncertainty_status` at `:466`, emitted at `:523` | [`gateway/service/source_discovery_chat.py:41`](../apps/gateway/service/source_discovery_chat.py) **reads** the contract; never re-assesses | Gateway must keep reading, never re-implement the assessment (prevents A3/C1 drift). |

## Parity rules (restated from existing stance — not new policy)

1. **New honesty feature ⇒ both surfaces, or an explicit single-surface pin.** A feature that only one chat surface carries must either land on the other surface in the same ladder step, or get a pinned reason here (pattern: F1–F4 were gateway-pinned because they ride the Brain contract; curriculum is core-pinned because it rides core prompt assembly).
2. **Contract status flows one way:** core Brain assesses → gateway renders (Group C). Re-assessment on the gateway side is drift.
3. **Consolidation order is not decided here** — it follows `MASTER_SIMPLIFICATION_PLAN.md` rows 86–90 (journey-based, **M06 before M07**). This table only makes the drift visible.
4. **Keeping it honest:** any PR that adds an honesty-adjacent feature to exactly one surface updates this table in the same PR (evidence row + anchor), the same way F-series PRs updated their own closeouts.

## Verification commands

```bash
# Group A — gateway adapters
grep -n "fetch_advisory_plan\|format_advisory_block" gateway/service/brain_adapter.py gateway/service/context_compiler.py
grep -n "attach_verification_label\|_attach_answer_metadata" gateway/service/model_routes.py gateway/service/brain_adapter.py
grep -n "needs_clarification" gateway/service/source_discovery_chat.py

# Group B — core-only
grep -rn "from core.services.honesty.curriculum import" core/api/routes/*.py
ls core/services/knowledge/recall.py core/i18n/__init__.py core/context_engine/budget.py

# Group C — single source
grep -n "uncertainty_status\|assess_uncertainty_status" core/services/brain/main.py
```

## Out of scope (see [#2547](https://github.com/Supremeai-bd/supremeai/issues/2547) matrix)

- **P1 inference execution** (gateway `route_arbiter.py`/pool vs core `llm/llm_gateway` fallback+spend metering) and **P3 storage** (gateway `storage`/`memory_store` vs core `ai_memory`/relational) — duplication confirmed, consolidation = separate issues (`Refs #4 + #2547`).
- **R1 per-journey contract fixtures** — separate follow-up; core currently lacks a gateway-level contract suite.
- **R4 authoritative transcript** — separate decision issue (M-plan row 90).

Refs #4 (North Star: honesty/verification must keep working), #2547 (F6 R2), #2514 (F-series ladder)
