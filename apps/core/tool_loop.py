"""core.tool_loop — governed tool-execution loop (M09 P-A).

বাংলা: ``ReasoningOrchestrator.decide()`` এখন পর্যন্ত শুধু *সিদ্ধান্ত*
ফেরত দিত — কোনো টুল সত্যিই চলত না (decision-without-execution)। এই মডিউল
সেই অর্ধেক সম্পূর্ণ করে: প্রতিটি নির্বাচিত টুল কল তিনটি গেট পার হয়ে
নির্বাহ হয় —

1. **ফ্ল্যাগ-গেট** — ``SUPREMEAI_AGENT_TOOLS=true`` না থাকলে কিছুই চলে না
   (default OFF, fail-safe; অজানা মানও OFF);
2. **রেজিস্ট্রি-গেট** — শুধু ``tools.agent_tools.SUPREME_TOOLS``-এর সদস্য
   চলতে পারে; অজানা টুল = সৎ ``unknown_tool`` ব্যর্থতা;
3. **পলিসি-গেট** — ``core.mcp_runtime.mcp_policy.evaluate_tool`` (R0 → ALLOW,
   R5 → REQUIRE_APPROVAL); অনুমোদন-বিহীন ঝুঁকি-টুল চলে না, সৎ
   ``policy_blocked`` অবস্থা ফেরত যায় (P-B-তে HITL-hook যুক্ত হবে)।

কোনো স্তরেই নীরব ভান নেই — প্রতিটি ফলাফলে স্পষ্ট ``status`` থাকে।
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any

from core.mcp_runtime.mcp_policy import evaluate_tool_with_dynamic_policy
from core.monitoring.logging_config import logger

#: প্রতি-টুল প্রাথমিক প্যারামিটার-নাম — deterministic fallback
#: ``{"target": task}`` আকৃতিটিকে টুলের প্রকৃত সিগনেচারে ম্যাপ করত।
_PRIMARY_ARG: dict[str, str] = {
    "search_database": "query",
    "execute_python_code": "code",
    "sandbox_execute": "code",
    "browser_open": "url",
    "browser_inspect": "selector",
    "browser_screenshot": "full_page",
    "browser_verify_result": "expected_selector_or_url",
    "browser_click": "selector",
}

#: বাংলা (M09 P-G): বহু-প্যারামিটার টুল — নাম-মিল কেবল জানা কীগুলোর,
#: অতিরিক্ত কী পাস হয় না (গভর্নড পৃষ্ঠ)।
_MULTI_ARG: dict[str, tuple[str, ...]] = {
    "cot_verify_math": ("expression", "claimed_result"),
    "browser_fill": ("selector", "value"),
    "contacts_resolve": ("query", "kind"),
    "contacts_send": ("query", "kind", "message"),
}

#: বাংলা: Tower-ব্রিজ + লোকাল ডাটা টুল — আর্গুমেন্ট যেমন আছে তেমনি পাস করো।
_PASS_THROUGH_ARGS: set[str] = {
    "mcp_tower_catalog",
    "mcp_tower_describe",
    "mcp_tower_invoke",
    "supabase_query",
    "web_fetch",
    "file_read",
    "file_write",
    "sandbox_execute",
    "memory_store",
    "memory_recall",
    "task_create",
    "task_update",
    "approval_request",
}


def agent_tools_enabled() -> bool:
    """Flag-gate: ``SUPREMEAI_AGENT_TOOLS=true`` হলেই কেবল সত্য (default OFF)।"""
    return os.environ.get("SUPREMEAI_AGENT_TOOLS", "").strip().lower() == "true"


#: বাংলা (adoption): LoopGuard singleton — repeat-reminder + per-tool timeout।
#: Flag default ON (২০২৬-১২-২৯ audit P1 triage); explicit off হলে singleton
#: তৈরি হয় না এবং আচরণ আগের মতোই থাকে।
_LOOP_GUARD: Any | None = None


def loop_guard_enabled() -> bool:
    """LoopGuard flag (audit P1 triage): ``SUPREMEAI_LOOP_GUARD_ENABLED``
    default ON — শুধু explicit "0/false/no/off" বন্ধ করে।"""
    return os.environ.get(
        "SUPREMEAI_LOOP_GUARD_ENABLED", ""
    ).strip().lower() not in ("0", "false", "no", "off")


def _get_loop_guard() -> Any:
    global _LOOP_GUARD
    if _LOOP_GUARD is None:
        from core.agents.runtime.loop_guard import LoopGuard

        _LOOP_GUARD = LoopGuard()
    return _LOOP_GUARD


def tool_registry() -> dict[str, Callable[..., Any]]:
    """নাম → কলযোগ্য ম্যাপ — কেবল governed রেজিস্ট্রি-সদস্যই নির্বাহযোগ্য।

    বাংলা (M09 P-G): ``governed_tools()`` flag-off-এ SUPREME_TOOLS-এর
    প্রতিলিপি (আজকের আচরণ), flag-on-এ প্রথম-ফ্লিট টুল যুক্ত হয়।
    """
    from core.tools.agent_tools import governed_tools

    return {fn.__name__: fn for fn in governed_tools()}


def _resolve_call_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """LLM/fallback-args-কে টুল-সিগনেচারে নিরাপদে ম্যাপ করা।"""
    if tool in _PASS_THROUGH_ARGS:
        # বাংলা: Tower-ব্রিজ — আর্গুমেন্ট যেমন আছে তেমনি পাস (arguments ডিক্ট হিসেবে থাকবে)।
        return {k: v for k, v in (args or {}).items()}
    if tool == "browser_screenshot":
        raw_fp = (args or {}).get("full_page", False)
        if isinstance(raw_fp, str):
            return {"full_page": raw_fp.strip().lower() in ("true", "1", "yes")}
        return {"full_page": bool(raw_fp)}
    multi = _MULTI_ARG.get(tool)
    if multi is not None:
        mapped = {k: str(args[k]) for k in multi if k in (args or {})}
        # বাংলা: {"target": ...} deterministic fallback — মুখ্য প্যারামিটার অনুপস্থিত
        # হলেও প্রথম প্যারামিটারে ম্যাপ হয় (সিঙ্গেল-আর্গ টুলের মতোই)।
        primary = multi[0]
        if primary not in mapped:
            target = (args or {}).get("target")
            if target:
                mapped[primary] = str(target)
        return mapped
    param = _PRIMARY_ARG.get(tool)
    if param is None:
        # check_system_health — বিধানহীন টুল।
        return {}
    if param in (args or {}):
        return {param: args[param]}
    target = (args or {}).get("target") or (args or {}).get(param)
    return {param: str(target)} if target else {param: ""}


async def execute_tool_decision(decision: dict[str, Any]) -> dict[str, Any]:
    """Execute one ReAct tool decision through all three governance gates.

    বাংলা: রিটার্ন-চুক্তি — ``{"tool", "executed": bool, "status", ...}``;
    ``executed=True`` মানে টুল সত্যিই চলেছে এবং ``observation`` এ প্রকৃত
    আউটপুট; বাকি সব ক্ষেত্রে স্পষ্ট কারণ।

    M06 P-A (৮/৮ RunType adoption): প্রতিটি গভর্নড টুল-নির্বাহ ক্যানোনিকাল
    ``run_type="tool"`` রান হিসেবেও পর্যবেক্ষিত (flag-gated, best-effort —
    রান-ফ্যাব্রিক ব্যর্থতা টুল-নির্বাহ কখনো ব্লক করে না)।
    """
    from core.runs.run_scope import observe_run

    tool_name = str((decision or {}).get("tool", "done"))
    async with observe_run(
        run_type="tool",
        title=f"tool:{tool_name}",
        source_type="tool",
        source_ref=tool_name,
    ) as run_ctx:
        result = await _execute_tool_decision_gated(decision)
        if run_ctx is not None:
            # বাংলা: বাস্তব ব্যর্থতা কেবল execution-error; gate-refusal (disabled/
            # unknown/policy_blocked) নির্বাহ-অনুপস্থিতি — সেটি failed নয়।
            run_ctx.finish("failed" if result.get("status") == "error" else "succeeded")
        return result


async def _execute_tool_decision_gated(decision: dict[str, Any]) -> dict[str, Any]:
    tool = str((decision or {}).get("tool", "done"))
    base: dict[str, Any] = {
        "tool": tool,
        "decision_source": (decision or {}).get("source", "unknown"),
    }

    if not agent_tools_enabled():
        logger.debug("[tool_loop] disabled (SUPREMEAI_AGENT_TOOLS!=true) — no execution")
        return {
            **base,
            "executed": False,
            "status": "disabled",
            "reason": "SUPREMEAI_AGENT_TOOLS != true — governed tool execution is OFF (fail-safe)",
        }

    if tool == "done":
        return {**base, "executed": False, "status": "done"}

    registry = tool_registry()
    if tool not in registry:
        # বাংলা (owner 2026-11-29, P-009): অজানা চাহিদায় শুধু "নেই" নয় — সৎ
        # দিকনির্দেশ: কোন কোন governed টুল আছে, যাতে মডেল সঠিক বিকল্প বেছে নিতে পারে।
        available = ", ".join(sorted(registry.keys()))
        return {
            **base,
            "executed": False,
            "status": "unknown_tool",
            "reason": f"tool '{tool}' is not in the governed SUPREME_TOOLS registry",
            "available_tools": available,
            "honest_guidance": (
                "Do not improvise this capability. Follow playbook P-009: decompose "
                "the demand, use the listed governed tools or web research for what "
                "maps, and tell the user exactly what capability is missing."
            ),
        }

    # বাংলা (dynamic overlay ২০২৬-১২-৩০): DB tool_access_policy থেকে admin-এর
    # role/client grant — deny সবসময় আটকায়, allow R5/R6 ফ্লোর ছাড়া override করে
    # (DB না থাকলে static সিদ্ধান্ত হুবহু)। chat agent role = "agent"।
    _owner_pre = str(
        (decision or {}).get("tenant_id") or (decision or {}).get("owner_id") or ""
    ).strip()
    policy_decision, risk = evaluate_tool_with_dynamic_policy(
        tool, role="agent", client_id=_owner_pre
    )
    if policy_decision != "ALLOW":
        logger.warning(
            f"[tool_loop] {tool} blocked by policy (risk={risk}, decision={policy_decision})"
        )
        return {
            **base,
            "executed": False,
            "status": "policy_blocked",
            "policy": policy_decision,
            "risk": risk,
            "reason": f"policy decision '{policy_decision}' (risk {risk}) — human approval required",
        }

    fn = registry[tool]
    call_args = _resolve_call_args(tool, decision.get("args") or {})
    from core.tools.agent_tools import CURRENT_TOOL_OWNER

    owner_ctx = str(
        (decision or {}).get("tenant_id") or (decision or {}).get("owner_id") or ""
    ).strip()
    owner_token = CURRENT_TOOL_OWNER.set(owner_ctx)
    guard_decision = None
    try:

        async def _invoke() -> Any:
            if asyncio.iscoroutinefunction(fn):
                return await fn(**call_args)
            return fn(**call_args)

        if loop_guard_enabled():
            guard = _get_loop_guard()
            guard_decision = guard.check(tool, call_args)
            if not guard_decision.allowed:
                logger.warning(f"[tool_loop] {tool} blocked by loop guard: {guard_decision.reminder}")
                return {
                    **base,
                    "executed": False,
                    "status": "loop_guard_blocked",
                    "policy": policy_decision,
                    "risk": risk,
                    "reason": guard_decision.reminder or "loop guard blocked this call",
                }
            observation = await guard.timeout.run(tool, _invoke)
        else:
            observation = await _invoke()
    except TimeoutError as exc:
        logger.error(f"[tool_loop] {tool} timed out: {exc}")
        return {
            **base,
            "executed": False,
            "status": "timeout",
            "policy": policy_decision,
            "risk": risk,
            "error": f"{type(exc).__name__}: {exc}",
        }
    except Exception as exc:
        logger.error(f"[tool_loop] {tool} execution failed: {type(exc).__name__}: {exc}")
        return {
            **base,
            "executed": False,
            "status": "error",
            "policy": policy_decision,
            "risk": risk,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        CURRENT_TOOL_OWNER.reset(owner_token)

    logger.info(
        f"[tool_loop] {tool} executed (risk={risk}) — observation len={len(str(observation))}"
    )
    result: dict[str, Any] = {
        **base,
        "executed": True,
        "status": "ok",
        "policy": policy_decision,
        "risk": risk,
        "observation": str(observation),
    }
    if guard_decision is not None and guard_decision.reminder:
        # বাংলা: repeat-reminder মডেলের কাছে পৌঁছাতে result-এই যায় (নীরব নয়)।
        result["loop_guard_reminder"] = guard_decision.reminder
    return result
