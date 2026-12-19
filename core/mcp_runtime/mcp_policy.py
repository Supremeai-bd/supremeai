"""MCP Policy Engine — Python mirror of the TypeScript RiskEngine + PolicyEngine.

বাংলা মন্তব্য: এই মডিউলটি infrastructure/mcp-control-plane/src/policy/risk.engine.ts
এবং policy.engine.ts এর Python mirror। সমস্ত MCP tool call এখানের মাধ্যমে evaluate হয়।

Risk Levels (R0-R6):
  R0 = Safe Read-Only     → Auto-allow
  R1 = Safe Write         → Auto-allow
  R2 = Low Risk Write     → Require Approval
  R3 = Moderate Risk      → Require Approval
  R4 = High Risk          → Require Approval
  R5 = Critical           → Require Approval
  R6 = Catastrophic      → Require Approval (strict HITL)

Constitution Compliance:
  - Law #11 (Think Before You Act): every tool call evaluated before execution
  - Law #19 (Observable): every evaluation logged to audit
  - Law #1 (Centralized): single policy engine for ALL Python MCP servers
"""

from __future__ import annotations

from typing import Literal

from core.mcp_runtime.mcp_policy_schema_generated import (
    TOOL_PROVIDER_ACTION as _GENERATED_TOOL_PROVIDER_ACTION,
)

RiskLevel = Literal["R0", "R1", "R2", "R3", "R4", "R5", "R6"]
PolicyDecision = Literal["ALLOW", "REQUIRE_APPROVAL", "DENY"]


class RiskEngine:
    """Mirror of infrastructure/mcp-control-plane/src/policy/risk.engine.ts"""

    _READ_ONLY_KEYWORDS = (
        "read",
        "list",
        "summary",
        "status",
        "search",
        "get",
        "query",
        "fetch",
        "open",
        "verify",
    )

    @staticmethod
    def _evaluate_infra_provider(provider: str, action: str) -> RiskLevel | None:
        if provider == "render":
            return {"restart": "R2", "deploy": "R2", "suspend": "R4", "delete": "R6"}.get(action)
        if provider == "supabase":
            if action == "restart":
                return "R3"
            if action in ("delete_table", "drop_db"):
                return "R6"
            if action in ("insert", "update"):
                return "R2"
        if provider == "redis":
            return {"flushall": "R5", "set": "R1", "del": "R2"}.get(action)
        if provider == "github":
            if action in ("commit", "push"):
                return "R2"
            if action == "delete_repo":
                return "R6"
        return None

    def evaluate(self, provider: str, action: str) -> RiskLevel:
        # R0: Safe Read-Only
        if provider in ("system", "health") or any(kw in action for kw in self._READ_ONLY_KEYWORDS):
            return "R0"

        # Provider-specific rules (mirror of TS)
        infra_risk = self._evaluate_infra_provider(provider, action)
        if infra_risk is not None:
            return infra_risk

        if provider == "agent_tools":
            # M09 P-A: এজেন্ট-নিজস্ব টুল-শ্রেণি — read/health নিরাপদ (R0),
            # sandbox-যাচাইকৃত অতিথি-কোডও মানব-অনুমোদন ছাড়া চলবে না (R5)।
            # M09 P-G: "verify" — deterministic গাণিতিক যাচাই (পার্শ্বপ্রতিক্রিয়া-শূন্য
            # গণনা, কোনো কোড-নির্বাহ নয়) → R0।
            if action in ("execute", "execute_code"):
                return "R5"
            if action in ("health", "search", "read", "status", "verify"):
                return "R0"
            return "R3"

        if provider == "memory":
            if action in ("delete", "clear", "drop"):
                return "R2"
            if action in ("create", "add", "store", "save", "record", "remember", "ingest", "confirm", "reject"):
                return "R1"
            return "R0"

        if provider == "mcp_tools":
            if action in ("refresh", "live_query"):
                return "R2"
            return "R0"

        if provider == "mesh":
            # MESH-6 (#926): Tower task-queue — queue-level অপারেশন নন-ডেস্ট্রাক্টিভ
            # (task record তৈরি/বাতিল, কোনো privileged resource স্পর্শ নয়)।
            # Task execution-এর আসল বিপদ নির্ভর করে task_type-এর উপর — সেটা
            # HITL gate (MESH-4) আলাদাভাবে যাচাই করবে। R1 = auto-allow + audit।
            if action in ("dispatch", "release", "renew"):
                return "R1"
            # MCP Tower gap-3 (#927): agent-to-agent messaging — messaging-level
            # operation (inbox read / message create / ack flip / topic union),
            # কোনো privileged resource স্পর্শ করে না। Spam/abuse traceability-এর
            # জন্য R1 = auto-allow + audit (gap-4 audit event)।
            if action in ("send", "inbox", "ack", "subscribe"):
                return "R1"
            return "R0"

        if provider == "contacts":
            # T1/T3 (stateful actions, plan docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md):
            # resolve = read-only সম্পর্ক-সন্ধান → R1; send/call = irreversible →
            # R2 (preview + মানব-অনুমোদন; HITL bridge একমাত্র নির্বাহ-পথ)।
            if action == "resolve":
                return "R1"
            if action == "send":
                return "R2"
            return "R0"
        if provider == "browser":
            # বাংলা মন্তব্য: ব্রাউজার রিড/স্ক্রিনশট R0 (নিরাপদ), কিন্তু ক্লিক বা ফর্ম ফিল R2 (মানবিক অনুমোদন আবশ্যক)
            if action in ("open", "read", "screenshot", "inspect", "extract"):
                return "R0"
            if action in ("click", "fill", "type", "submit"):
                return "R2"
            return "R3"

        if provider == "tower":
            # Agent bridge to the MCP Control Tower. The wrapper enforces
            # fail-closed safety (strips confirm, refuses destructive/meta
            # targets), so non-destructive Tower tool invocation is auto-allowed.
            if action in ("invoke", "describe", "catalog"):
                return "R1"
            return "R0"

        if provider == "fs":
            # Workspace file write: path-guarded in core.tools.agent_tools, so
            # auto-allow + audit. Destructive overwrite is contained to workspace.
            if action in ("read", "write"):
                return "R1"
            return "R2"

        if provider == "task":
            # Local task planner + approval-request recording: non-privileged
            # bookkeeping, so auto-allow + audit.
            if action in ("create", "update", "read", "list"):
                return "R1"
            return "R2"

        # Default fallback for unknown writes
        return "R3"


class PolicyEngine:
    """Mirror of infrastructure/mcp-control-plane/src/policy/policy.engine.ts"""

    def __init__(self) -> None:
        self.risk_engine = RiskEngine()

    def decide(self, risk_level: RiskLevel) -> PolicyDecision:
        if risk_level == "R6":
            return "REQUIRE_APPROVAL"
        if risk_level in ("R0", "R1"):
            return "ALLOW"
        return "REQUIRE_APPROVAL"

    def evaluate(self, provider: str, action: str) -> tuple[PolicyDecision, RiskLevel]:
        risk = self.risk_engine.evaluate(provider, action)
        decision = self.decide(risk)
        return decision, risk


# ── Tool → (provider, action) mapping ──────────────────────────────────
# বাংলা মন্তব্য (#2297 R3-3b-ii): ৬৩টি ম্যাপিং আগে হাতে ডুপ্লিকেট করা ছিল; এখন সরাসরি
# `core/config/mcp_policy_schema.json` থেকে generated snapshot-টিই SSoT হিসেবে ব্যবহৃত।
TOOL_PROVIDER_ACTION: dict[str, tuple[str, str]] = dict(_GENERATED_TOOL_PROVIDER_ACTION)


# ── Singleton ──────────────────────────────────────────────────────────

_global_policy_engine = PolicyEngine()


def get_policy_engine() -> PolicyEngine:
    """Returns the singleton PolicyEngine instance."""
    return _global_policy_engine


def evaluate_tool(tool_name: str) -> tuple[PolicyDecision, RiskLevel]:
    """Evaluate a tool call and return (decision, risk_level)."""
    provider, action = TOOL_PROVIDER_ACTION.get(tool_name, ("unknown", "unknown"))
    engine = get_policy_engine()
    return engine.evaluate(provider, action)


def is_tool_allowed(tool_name: str) -> bool:
    """Quick check: is this tool auto-allowed (R0/R1)?"""
    decision, _ = evaluate_tool(tool_name)
    return decision == "ALLOW"


def schema_info() -> dict[str, object]:
    """চলমান policy-র schema পরিচয় (Law #19 — observable)।

    বাংলা মন্তব্য (#1580): এই Python ইঞ্জিন হাতে-লেখা mirror; canonical উৎস
    `config/mcp_policy_schema.json` → generated snapshot
    (`core/mcp_policy_schema_generated.py`)। এখানে সেই snapshot-এর version/hash/
    provider তালিকা এবং *চলমান* tool-map-এর আকার দেখানো হয় — read-only তথ্য,
    কোনো risk/decision আচরণ বদলায় না।
    """
    from core.mcp_runtime.mcp_policy_schema_generated import (  # noqa: PLC0415 — লেজি, হালকা import
        PROVIDER_RULES,
        SCHEMA_HASH,
        SCHEMA_VERSION,
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "schema_hash": SCHEMA_HASH,
        "providers": list(PROVIDER_RULES),
        "tools": len(TOOL_PROVIDER_ACTION),
    }
