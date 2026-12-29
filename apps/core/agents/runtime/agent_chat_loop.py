"""core.agent_chat_loop — Autonomous ReAct chat engine (M09 P-C).

বাংলা: ধাপ ১ (governed tool surface — ``core.agent_tool_policy``,
``core.agent_tool_specs``, ``/api/agent/tools`` + ``/api/agent/tool-calls`` এবং
গেটওয়ে প্রক্সি) ইতিমধ্যে main-এ আছে। এই মডিউল তার উপরে দাঁড়িয়ে চ্যাট-পথের
অসম্পূর্ণ অর্ধেকটি সম্পূর্ণ করে: একটি বহু-পদক্ষেপ ReAct লুপ যা ইউজারের কথাকে
টুল-সিদ্ধান্তে রূপ দেয়, গভর্নড গেট দিয়ে সত্যিই নির্বাহ করে এবং
পর্যবেক্ষণের ভিত্তিতে চূড়ান্ত উত্তর টোকেন-স্ট্রিম করে।

স্তর-চুক্তি (কে কী করে — DRY, কোনো গেট ডুপ্লিকেট নয়):

* **টেন্যান্ট-দৃশ্যমানতা**: ``core.agent_tool_policy.tenant_tool_view`` —
  flag → allowlist → policy। flag-off মানে সাদামাটা চ্যাট মোড (সৎ, কোনো
  সিদ্ধান্ত-থিয়েটার নয়);
* **সিদ্ধান্ত**: ``ReasoningOrchestrator.decide`` — LLM ReAct JSON +
  deterministic fallback, ``source``-এ সৎ উৎস;
* **নির্বাহ**: ``core.tool_loop.execute_tool_decision`` — flag → রেজিস্ট্রি →
  MCP পলিসি; এই তিন গেট এখানে কখনো কপি হয় না;
* **সংশ্লেষণ**: ``LLMGateway.acompletion`` (stream) — বাধ্যতামূলক
  ``InferenceContext`` attribution (ops/ci/check_gateway_context.py চুক্তি)।

ইভেন্ট-চুক্তি (``run_stream`` যা yield করে):

* ``{"type": "meta", ...}`` — লুপ-শুরুর প্রসঙ্গ (toolsEnabled, availableTools, maxSteps);
* ``{"type": "thought", ...}`` — সিদ্ধান্ত-পর্বের চিন্তা + সৎ source;
* ``{"type": "tool_call", ...}`` — মডেল টুল বেছে নিয়েছে;
* ``{"type": "tool_result", ...}`` — গেট-পরবর্তী সত্য ফল (executed/status/observation/reason);
* ``{"type": "content_delta", ...}`` — চূড়ান্ত উত্তরের টোকেন-খণ্ড;
* ``{"type": "final", ...}`` — পূর্ণ উত্তর + পদক্ষেপ-হিসাব (boundedStop সহ);
* ``{"type": "error", ...}`` — সৎ ব্যর্থতা (কখনো ভান নয়)।

নিরাপত্তা: ``max_steps`` বাউন্ডেড (ডিফল্ট ৫, সর্বোচ্চ ৮) — অসীম ReAct
পুনরাবৃত্তি কাঠামোগতভাবে অসম্ভব। টেন্যান্ট-allowlist-এর বাইরের টুল এখানেও
নির্বাহ হয় না (``tenant_blocked`` — রাউটারের 403-চুক্তির লুপ-রূপ);
policy_blocked/ব্যর্থতা পর্যবেক্ষণ হয়ে মডেলের কাছে ফেরত যায় — নীরবে হজম নয়।
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from typing import Any

from core.agents.runtime.agent_tool_policy import tenant_tool_view
from core.llm.prompt_utils import (
    COMPACTION_BLOCK_LABEL,
    COMPACTION_SUMMARY_CHAR_CAP,
    build_compaction_messages,
    plan_history_compaction,
)
from core.monitoring.logging_config import logger

#: লুপ-বাউন্ড: ডিফল্ট পদক্ষেপ-সীমা ও কাঠামোগত সর্বোচ্চ।
DEFAULT_MAX_STEPS = 5
HARD_MAX_STEPS = 8

#: প্রতি-পদক্ষেপ পর্যবেক্ষণ-দৈর্ঘ্য সীমা — প্রম্পট-বিস্ফোরণ ঠেকাতে।
MAX_OBSERVATION_CHARS = 4000

#: Synthesis-এর আগে history token-budget (PLAN-002 compaction trigger) —
#: এর বেশি হলে পুরনো বার্তাগুলো semantic summary-তে compact হয় (নীরব লোপ নয়)।
HISTORY_TOKEN_BUDGET = 6000

#: সংশ্লেষণ-প্রম্পটের স্থির অংশ — সততা ও ভাষা-মিররিং এখানেই শেখানো হয়।
_SYNTHESIS_PREAMBLE = (
    "You are SupremeAI, the user's personal executive agent.\n"
    "Answer the user's latest request using ONLY the conversation and the REAL "
    "tool observations below.\n"
    "Rules:\n"
    "1. Ground every factual claim in the observations. If a tool was refused, "
    "blocked or failed, or data is missing, say so honestly — never invent results.\n"
    "2. Reply in the same language the user wrote in (বাংলা প্রশ্ন → খাঁটি বাংলা "
    "উত্তর; English question → professional English).\n"
    "3. Be concise and actionable.\n"
)

_BUDGET_NOTE = (
    "NOTE: the tool-execution budget was exhausted before the model finished "
    "working. Answer from the observations already collected and state plainly "
    "what could not be checked.\n"
)


def _truncate(text: str, limit: int = MAX_OBSERVATION_CHARS) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + f" …[truncated {len(cleaned) - limit} chars]"


def _spill_enabled() -> bool:
    """Adoption spill flag — default ON (২০২৬-১২-২৯ audit P1); explicit
    "0/false/no/off" দিলে বন্ধ, তখন history আচরণ আগের truncate-ই থাকে।"""
    return os.environ.get(
        "SUPREMEAI_CONTEXT_ENGINE_ENABLED", ""
    ).strip().lower() not in ("0", "false", "no", "off")


def _observation_for_history(text: str, tool_name: str) -> str:
    """বড় tool observation history-তে spill করে locator দিন (flag ON হলে)।

    বাংলা: flag OFF বা spill unavailable হলে আগের ``_truncate`` আচরণই ফেরত
    যায় — কোনো অবস্থাতেই observation নীরবে হারায় না এবং turn আটকায় না।
    Storage dir env ``SUPREMEAI_SPILL_DIR`` থেকে আসে (default ``.supremeai_spill``)।
    """
    if not _spill_enabled():
        return _truncate(text)
    try:
        from core.knowledge.context_compaction import ToolOutputSpiller
        from core.knowledge.spill_stores import FileSpillStorage

        root = os.environ.get("SUPREMEAI_SPILL_DIR", ".supremeai_spill")
        spiller = ToolOutputSpiller(FileSpillStorage(root), max_inline_tokens=1000)
        result = spiller.spill_if_needed(text, tool_name=tool_name)
        if result.spilled:
            return result.text_for_model
    except Exception as exc:  # spill কখনো turn ব্লক করে না — truncate-এ ফেরত যান
        logger.warning(f"[agent_chat_loop] spill failed ({type(exc).__name__}), truncating")
    return _truncate(text)


class AgentChatLoop:
    """এক চ্যাট-টার্নের বহু-পদক্ষেপ ReAct অর্কেস্ট্রেটর।

    ``decider`` ও ``llm`` ইনজেক্টযোগ্য — টেস্ট অফলাইনে ফেক দেয়; প্রোডাকশনে
    ডিফল্ট lazy-লোড হয় (ReasoningOrchestrator ও LLMGateway)।
    """

    def __init__(
        self,
        decider: Any | None = None,
        llm: Any | None = None,
    ) -> None:
        self._decider = decider
        self._llm = llm

    # ── collaborators (lazy — টেস্ট ফেক ইনজেক্ট করতে পারে) ────────────────────

    async def _decide(
        self,
        task: str,
        context: dict[str, Any] | None,
        tools: list[str],
    ) -> dict[str, Any]:
        if self._decider is None:
            from core.brain.reasoning_orchestrator import ReasoningOrchestrator

            self._decider = ReasoningOrchestrator.get_instance()
        return await self._decider.decide(task, context=context, tools=tools)

    def _gateway(self) -> Any:
        if self._llm is None:
            from core.llm.llm_gateway import get_llm_gateway

            self._llm = get_llm_gateway()
        return self._llm

    @staticmethod
    def _absorb_memory_best_effort(tenant: str, task: str) -> None:
        """Passive UserMemoryGraph absorb (blueprint pillar 1) — কখনো লুপ ব্লক করে না।

        বাংলা: ইউজারের কথা থেকে নীরব, deterministic ফ্যাক্ট-নিষ্কাশন। কিল-সুইচ
        (``SUPREMEAI_MEMORY_GRAPH=false``) ও টেস্ট-স্টাব দুটোই সম্মানিত; ব্যর্থ
        হলে কেবল debug লগ — চ্যাট-ফল কখনো মেমরির জন্য বদলায় না।
        """
        if not tenant or tenant == "*" or not (task or "").strip():
            return
        try:
            from core.services.memory_graph import absorb_text, memory_enabled

            if not memory_enabled():
                return
            absorb_text(tenant, task, source="chat")
        except Exception as exc:  # noqa: BLE001 — প্যাসিভ হুক: ব্যর্থতা চ্যাটে ছড়াবে না
            logger.debug(f"[agent_chat_loop] memory absorb skipped: {type(exc).__name__}: {exc}")

    async def _execute(
        self, tool: str, args: dict[str, Any], tenant_id: str = "*"
    ) -> dict[str, Any]:
        """গভর্নড নির্বাহ — গেটগুলো core.tool_loop-এ, এখানে শুধু আহ্বান (টেন্যান্ট আইসোলেশনসহ)।"""
        from core.tool_loop import execute_tool_decision

        return await execute_tool_decision(
            {
                "tool": tool,
                "args": args or {},
                "source": "agent_chat_loop",
                "tenant_id": tenant_id,
            }
        )

    # ── main entry ───────────────────────────────────────────────────────────

    async def run_stream(
        self,
        messages: list[dict[str, Any]],
        tenant_id: str = "*",
        model: str = "auto",
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> AsyncIterator[dict[str, Any]]:
        """Full ReAct turn as an event stream (see module docstring contract)."""
        tenant = (tenant_id or "").strip() or "*"
        steps_limit = max(1, min(int(max_steps or DEFAULT_MAX_STEPS), HARD_MAX_STEPS))

        convo = [
            {"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")}
            for m in (messages or [])
            if isinstance(m, dict)
        ]
        if not convo:
            yield {"type": "error", "message": "messages must contain at least one message"}
            yield {"type": "final", "answer": "", "stepsUsed": 0, "toolCalls": [], "boundedStop": False}
            return
        task = next(
            (m["content"] for m in reversed(convo) if m["role"] == "user"),
            convo[-1]["content"],
        )
        self._absorb_memory_best_effort(tenant, task)

        # Stateful-actions T1 (docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md):
        # deterministic @Phone/@Mail/@Inbox mention routing — a leading mention
        # is stripped from the DECIDER task and surfaced as a hint (meta event +
        # decider context). Memory absorb keeps the original utterance; history
        # stays untouched; the hint never executes anything by itself.
        surface_hint_value: str | None = None
        try:
            from core.services.contacts.mentions import extract_mention

            mention = extract_mention(task)
            if mention is not None:
                surface_hint_value, task = mention
        except Exception as exc:  # noqa: BLE001 — mention hint কখনো লুপ ভাঙবে না
            logger.debug(f"[agent_chat_loop] mention routing skipped: {type(exc).__name__}: {exc}")

        view = tenant_tool_view(tenant)
        available = view.available_names() if view.enabled else []
        meta: dict[str, Any] = {
            "type": "meta",
            "tenantId": tenant,
            "toolsEnabled": bool(view.enabled),
            "allowlistSource": view.allowlist_source,
            "availableTools": available,
            "maxSteps": steps_limit,
                }
        if surface_hint_value:
            from core.services.contacts.mentions import surface_hint as _surface_hint

            meta["surfaceHint"] = surface_hint_value
            meta["surfaceTool"] = (_surface_hint(surface_hint_value) or {}).get("tool")
        if view.allowlist_error:
            meta["allowlistError"] = view.allowlist_error
        yield meta

        history: list[dict[str, str]] = list(convo)
        tool_records: list[dict[str, Any]] = []
        bounded_stop = False

        for step in range(1, steps_limit + 1):
            if not available:
                break  # সাদামাটা চ্যাট মোড — সৎ, সিদ্ধান্ত-থিয়েটার নয়

            decide_context: dict[str, Any] = {"history": history[-8:]}
            if surface_hint_value:
                decide_context["surface_hint"] = surface_hint_value
            decision = await self._decide(
                task, context=decide_context, tools=available
            )
            chosen = str((decision or {}).get("tool") or "done")
            yield {
                "type": "thought",
                "step": step,
                "thought": str((decision or {}).get("thought") or ""),
                "reasoning": str((decision or {}).get("reasoning") or ""),
                "source": str((decision or {}).get("source") or "unknown"),
            }
            if chosen == "done":
                break

            args = (decision or {}).get("args") or {}
            if chosen not in available:
                # টেন্যান্ট-সীমা লুপ-স্তরেও কঠোর — নির্বাহ হবে না; সত্য
                # প্রত্যাখ্যান পর্যবেক্ষণ হয়ে মডেলের কাছে ফেরত যাবে।
                # দুই রকম সৎ প্রত্যাখ্যান:
                #   * declared কিন্তু policy-unavailable → "policy_blocked"
                #     (ম্যানিফেস্টের নিজস্ব reason — অনুমোদন লাগবে);
                #   * টেন্যান্টের জন্য ডিক্লেয়ার্ডই নয় → "tenant_blocked"।
                declared = {t["function"]["name"]: t for t in view.tools}
                if chosen in declared:
                    agent_meta = declared[chosen].get("agent") or {}
                    status = "policy_blocked"
                    risk = agent_meta.get("risk")
                    reason = (
                        f"tool '{chosen}' refused: "
                        f"{agent_meta.get('reason') or 'policy requires human approval'}"
                    )
                else:
                    status = "tenant_blocked"
                    risk = None
                    reason = (
                        f"tool '{chosen}' refused: not declared for this tenant "
                        f"(allowlist source={view.allowlist_source}) — choose another tool or 'done'"
                    )
                logger.warning(f"[agent_chat_loop] {status} tool={chosen} tenant={tenant}")
                if status == "policy_blocked":
                    import uuid as _uuid

                    yield {
                        "type": "approval_required",
                        "step": step,
                        "approvalId": f"hitl_{_uuid.uuid4().hex[:12]}",
                        "tool": chosen,
                        "args": args,
                        "risk": risk,
                        "reason": reason,
                    }
                yield {
                    "type": "tool_result",
                    "step": step,
                    "tool": chosen,
                    "executed": False,
                    "status": status,
                    "risk": risk,
                    "reason": reason,
                }
                tool_records.append({"step": step, "tool": chosen, "status": status, "executed": False})
                history.append({"role": "assistant", "content": f"[tool:{chosen} blocked] {reason}"})
                continue

            yield {"type": "tool_call", "step": step, "tool": chosen, "args": args}
            result = await self._execute(chosen, args, tenant_id=tenant)
            executed = bool(result.get("executed"))
            observation = str(result.get("observation")) if executed else str(
                result.get("reason") or result.get("error") or "tool did not execute"
            )
            if executed and observation.startswith("[USER_HANDOFF_REQUIRED:"):
                yield {
                    "type": "user_handoff_required",
                    "step": step,
                    "tool": chosen,
                    "reason": "captcha_or_otp",
                    "message": observation,
                }
            event: dict[str, Any] = {
                "type": "tool_result",
                "step": step,
                "tool": chosen,
                "executed": executed,
                "status": result.get("status"),
                "risk": result.get("risk"),
            }
            if executed:
                event["observation"] = _truncate(observation)
            else:
                event["reason"] = _truncate(observation, 800)
            yield event
            tool_records.append(
                {"step": step, "tool": chosen, "status": result.get("status"), "executed": executed}
            )
            history.append(
                {"role": "assistant", "content": f"[tool:{chosen} status={result.get('status')}] {_observation_for_history(observation, chosen)}"}
            )
        else:
            bounded_stop = True  # বাজেট শেষ — সৎভাবে স্বীকার করা হবে

        # ── PLAN-002 compaction: synthesis-এর আগে token-budget সামারি ───────
        history, evicted_count = await self._compact_history(history, tenant, model)

        # ── চূড়ান্ত সংশ্লেষণ (সবসময় — টুল থাকুক বা না থাকুক) ─────────────────
        answer_parts: list[str] = []
        failure: str | None = None
        try:
            stream = await self._synthesize_stream(history, tenant, model, bounded_stop)
            if isinstance(stream, dict):
                # Tier-0 deterministic bypass ইত্যাদি — non-streamed dict ফল।
                text = str(stream.get("text") or "")
                if text:
                    answer_parts.append(text)
                    yield {"type": "content_delta", "delta": text}
            else:
                async for chunk in stream:
                    delta = str(chunk) if not isinstance(chunk, str) else chunk
                    if delta:
                        answer_parts.append(delta)
                        yield {"type": "content_delta", "delta": delta}
        except Exception as exc:
            logger.error(f"[agent_chat_loop] synthesis failed: {type(exc).__name__}: {exc}")
            failure = f"final synthesis failed ({type(exc).__name__})"
            yield {"type": "error", "message": failure}

        if failure is not None or not "".join(answer_parts).strip():
            # সৎ দ্বিতীয় প্রচেষ্টা: non-streaming এক-কল ফলব্যাক।
            try:
                res = await self._synthesize_once(history, tenant, model, bounded_stop)
                text = str((res or {}).get("text") or "")
                if text:
                    answer_parts = [text]
                    yield {"type": "content_delta", "delta": text}
                    failure = None
            except Exception as exc:
                logger.error(f"[agent_chat_loop] synthesis fallback failed: {type(exc).__name__}")
                if failure is None:
                    failure = f"final synthesis failed ({type(exc).__name__})"
                    yield {"type": "error", "message": failure}

        answer = "".join(answer_parts)
        yield {
            "type": "final",
            "answer": answer,
            "stepsUsed": len(tool_records),
            "toolCalls": tool_records,
            "boundedStop": bounded_stop,
            "toolsEnabled": bool(view.enabled),
            "compacted": evicted_count > 0,
            "evictedMessages": evicted_count,
        }

    async def run(
        self,
        messages: list[dict[str, Any]],
        tenant_id: str = "*",
        model: str = "auto",
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> dict[str, Any]:
        """Non-streaming convenience: এক টার্ন চালিয়ে পূর্ণ ফল ফেরত দেয়।"""
        answer_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        errors: list[str] = []
        meta: dict[str, Any] = {}
        steps_used = 0
        bounded_stop = False
        compacted = False
        evicted_messages = 0
        async for event in self.run_stream(
            messages=messages, tenant_id=tenant_id, model=model, max_steps=max_steps
        ):
            etype = event.get("type")
            if etype == "meta":
                meta = event
            elif etype == "tool_call":
                tool_calls.append(event)
            elif etype == "content_delta":
                answer_parts.append(str(event.get("delta") or ""))
            elif etype == "error":
                errors.append(str(event.get("message") or ""))
            elif etype == "final":
                steps_used = int(event.get("stepsUsed") or 0)
                bounded_stop = bool(event.get("boundedStop"))
                compacted = bool(event.get("compacted"))
                evicted_messages = int(event.get("evictedMessages") or 0)
        return {
            "answer": "".join(answer_parts),
            "toolCalls": tool_calls,
            "meta": meta,
            "stepsUsed": steps_used,
            "boundedStop": bounded_stop,
            "compacted": compacted,
            "evictedMessages": evicted_messages,
            "errors": errors,
        }

    # ── synthesis internals ──────────────────────────────────────────────────

    async def _compact_history(
        self,
        history: list[dict[str, Any]],
        tenant_id: str,
        model: str,
    ) -> tuple[list[dict[str, Any]], int]:
        """Synthesis-এর আগে token-budget compaction (PLAN-002-এর আসল wiring)।

        বাংলা: history estimate বাজেটের বেশি হলে সবচেয়ে পুরনো বার্তাগুলো
        evict করে LLM দিয়ে semantic summary বানানো হয়
        (``build_compaction_messages``) এবং labeled block সবার আগে বসে —
        নীরব history-লোপ নয় (সংবিধান #11/#13)। Summarizer ব্যর্থ হলে সৎ
        fallback block (ভান-সারসংক্ষেপ কখনো নয়) এবং synthesis এগিয়ে যায়।
        বাজেটের ভেতরে থাকলে পুরো no-op — সাধারণ টার্নে আচরণ অপরিবর্তিত।
        Returns (history, evicted_count)।
        """
        kept, evicted = plan_history_compaction(
            list(history), token_budget=HISTORY_TOKEN_BUDGET
        )
        if not evicted:
            return history, 0
        summary: str | None = None
        try:
            from core.llm.llm_gateway.context import InferenceContext

            compaction_messages = build_compaction_messages(evicted)
            prompt_text = (
                compaction_messages[0]["content"]
                + "\n\n"
                + compaction_messages[1]["content"]
            )
            model_arg = None if model in (None, "", "auto") else model
            res = await self._gateway().acompletion(
                prompt=prompt_text,
                context=InferenceContext(
                    tenant_id=tenant_id or "anonymous",
                    task_type="chat",
                    stream=False,
                ),
                model=model_arg,
            )
            text = str((res or {}).get("text") or "").strip()
            if text:
                summary = text[:COMPACTION_SUMMARY_CHAR_CAP]
        except Exception as exc:  # noqa: BLE001 — compaction কখনো synthesis আটকায় না
            logger.warning(
                f"[agent_chat_loop] compaction summary failed: {type(exc).__name__}: {exc}"
            )
        if summary:
            block_content = f"{COMPACTION_BLOCK_LABEL}\n{summary}"
        else:
            block_content = (
                f"{COMPACTION_BLOCK_LABEL}\n"
                f"[summary unavailable — {len(evicted)} oldest message(s) evicted "
                "to fit the context budget]"
            )
        logger.info(
            f"[agent_chat_loop] history compacted: evicted={len(evicted)} "
            f"kept={len(kept)} summary={'ok' if summary else 'fallback'}"
        )
        block = {"role": "system", "content": block_content}
        return [block, *kept], len(evicted)

    def _synthesis_prompt(
        self,
        history: list[dict[str, str]],
        bounded_stop: bool,
    ) -> str:
        convo_lines = [f"{m['role']}: {m['content']}" for m in history]
        parts = [
            _SYNTHESIS_PREAMBLE,
            "Conversation:\n" + "\n".join(convo_lines) + "\n",
        ]
        if bounded_stop:
            parts.append(_BUDGET_NOTE)
        return "\n".join(parts)

    async def _synthesize_stream(
        self,
        history: list[dict[str, str]],
        tenant_id: str,
        model: str,
        bounded_stop: bool,
    ) -> Any:
        from core.llm.llm_gateway.context import InferenceContext

        model_arg = None if model in (None, "", "auto") else model
        return await self._gateway().acompletion(
            prompt=self._synthesis_prompt(history, bounded_stop),
            context=InferenceContext(
                tenant_id=tenant_id or "anonymous",
                task_type="chat",
                stream=True,
            ),
            model=model_arg,
        )

    async def _synthesize_once(
        self,
        history: list[dict[str, str]],
        tenant_id: str,
        model: str,
        bounded_stop: bool,
    ) -> dict[str, Any]:
        from core.llm.llm_gateway.context import InferenceContext

        model_arg = None if model in (None, "", "auto") else model
        res = await self._gateway().acompletion(
            prompt=self._synthesis_prompt(history, bounded_stop),
            context=InferenceContext(
                tenant_id=tenant_id or "anonymous",
                task_type="chat",
                stream=False,
            ),
            model=model_arg,
        )
        return res if isinstance(res, dict) else {}


def agent_chat_result_payload(result: dict[str, Any]) -> dict[str, Any]:
    """HTTP payload for ``POST /api/agent/chat`` — the run() dict, JSON-safe."""
    payload = dict(result)
    meta = payload.get("meta")
    if isinstance(meta, dict):
        payload["meta"] = json.loads(json.dumps(meta, ensure_ascii=False, default=str))
    return payload
