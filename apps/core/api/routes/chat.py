import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from api.dependencies import get_tenant_db
from api.deps import get_current_user_token
from context_engine import ContextBlock, ContextEngine, Section
from context_engine.budget import context_engine_enabled
from core.cache.multi_layer_cache import multi_layer_cache
from core.i18n.language_directive import (
    build_language_directive,
    language_loop_enabled,
    resolve_preferred_language,
)
from core.llm.llm_gateway import llm_gateway
from core.llm.llm_gateway.context import InferenceContext

# বাংলা মন্তব্য (owner 2026-11-29): সততা-কারিকুলাম + অপারেশনাল playbook (JSON SSOT)
# মূল chat prompt-এ যুক্ত হয় — শিক্ষা কেবল ফাইলে সীমাবদ্ধ নয়, প্রতিটি উত্তরের
# আগে মডেল পড়ে। fail-loud: ভাঙা কারিকুলাম থাকলে চুপচাপ ভান নয়।
from core.services.honesty.curriculum import load_curriculum, prompt_block

_HONESTY = load_curriculum()
# বাংলা (owner 2026-11-29): production-এ preset-বহির্ভূত চাহিদার এক উৎস = সিস্টেমের
# নিজের জমা জ্ঞান (promoted decision records)। recall সৎ: কিছু না পেলে খালি — ভান নয়।
from core.services.knowledge.recall import recall_insights, render_insights

# বাংলা (2026-12-09 reuse fix): #4054 refine করে knowledge/skills +
# regression_guards লিখে — কিন্তু কোনো live path পড়ত না (compose unwired)।
# shared builder (readers-এর সাথে এক মডিউল) main chat prompt-এ refined
# knowledge inject করে — chat/deep-research/agent-factory তিনটাই এটিই ব্যবহার করে।
from core.learning.skill_template_writer import render_learned_knowledge_block


async def _augment_prompt(prompt: str) -> str:
    """সততা-কারিকুলাম (static) + প্রাসঙ্গিক সিস্টেম-জ্ঞান (dynamic recall)
    + refine করা নিজস্ব knowledge (skill templates/guards — reuse)।"""
    base = _with_honesty(prompt)
    parts = [base]
    try:
        insights = await recall_insights(prompt[:400])
        block = render_insights(insights)
        if block:
            parts.append(block)
    except Exception as exc:
        logger.warning(f"[chat] knowledge recall failed (honest skip): {exc}")
    learned = _learned_knowledge_block()
    if learned:
        parts.append(learned)
    return "\n\n".join(parts)


def _learned_knowledge_block() -> str:
    """Refined knowledge (#4054 YAML) → live chat prompt block (task="chat").

    বাংলা: shared builder ``skill_template_writer.render_learned_knowledge_block``
    — kill-switch, ≈400-token cap, fail-honest সব সেখানেই; এখানে শুধু chat
    task-filter সহ delegation (তিনটি surface-এ একটাই implementation)।
    """
    return render_learned_knowledge_block("chat")


def _with_honesty(prompt: str) -> str:
    """কারিকুলাম-প্রিফিক্স — একবারই (context-engine/cache পুনঃপ্রবেশে দ্বিগুণ নয়)。"""
    if "HONESTY LESSONS" in prompt or "OPERATIONAL PLAYBOOKS" in prompt:
        return prompt
    return f"{prompt_block(_HONESTY, scope='chat')}\n\n{prompt}"
from core.monitoring.logging_config import logger
from core.orchestration.conversation_orchestrator import (
    ConversationCommand,
    get_conversation_orchestrator,
)
from core.resilience.circuit_breaker import RedisCircuitBreaker

# Global circuit breaker instance
main_llm_circuit = RedisCircuitBreaker(
    name="llm_gateway", failure_threshold=3, recovery_timeout=30.0
)

router = APIRouter(
    prefix="/api/chat", tags=["AI-Orchestration"], dependencies=[Depends(get_current_user_token)]
)


class ChatPayload(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    model_name: str = "gemini-2.5-pro"


class OrchestratedChatPayload(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    project_id: str | None = Field(default=None, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    url: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=256)
    artifact_type: str | None = Field(default=None, max_length=32)
    content: str | None = Field(default=None, max_length=500_000)
    confirmation: bool = False


@router.post("/orchestrate")
async def orchestrate_chat(
    payload: OrchestratedChatPayload,
    user: dict = Depends(get_current_user_token),
):
    """Canonical governed hub for conversational capability dispatch."""
    principal = user.get("tenant_id")
    subject = user.get("sub")
    if not principal or not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=401, detail="Authenticated tenant and subject required")
    result = await get_conversation_orchestrator().dispatch(
        ConversationCommand(
            prompt=payload.prompt,
            user_id=subject,
            tenant_id=str(principal),
            role=str(user.get("role", "user")),
            project_id=payload.project_id,
            conversation_id=payload.conversation_id,
            confirmation=payload.confirmation,
            metadata={
                "session_id": payload.session_id,
                "url": payload.url,
                "title": payload.title,
                "artifact_type": payload.artifact_type,
                "content": payload.content,
            },
        )
    )
    status_code = 202 if result.status == "confirmation_required" else 200
    if result.status == "denied":
        status_code = 403
    return JSONResponse(
        status_code=status_code,
        content={
            "success": result.status == "completed",
            "status": result.status,
            "correlation_id": result.correlation_id,
            "capability": result.capability,
            "response": result.response,
            "requires_confirmation": result.requires_confirmation,
            "error": result.error,
            "events": result.events,
        },
    )


@router.get("/capabilities")
async def list_chat_capabilities():
    """Discover connected spokes without exposing implementation details."""
    return {"success": True, "capabilities": get_conversation_orchestrator().capabilities()}


@router.get("/tasks/{task_id}")
async def get_chat_task(task_id: str, user: dict = Depends(get_current_user_token)):
    """Read durable task state through Chat with strict tenant ownership checks."""
    from adaptive_engine.task_engine import TaskEngine

    tenant_id = user.get("tenant_id") or user.get("sub")
    if not tenant_id:
        raise HTTPException(status_code=401, detail="Authenticated tenant required")
    task = TaskEngine().get(task_id)
    if not task or task.tenant_id != str(tenant_id) or task.created_by != str(user.get("sub")):
        raise HTTPException(status_code=404, detail="Task not found")
    return {"success": True, "task": task.model_dump(mode="json")}


async def _recall_chat_memories(
    prompt: str, *, owner: str, session_id: str | None, limit: int, threshold: float
):
    # The session header is a selector within the verified owner's records,
    # never authority to query a global or other owner's knowledge base.
    if not owner or not session_id:
        return []
    from services.memory_service import recall_memories

    return await recall_memories(
        task_description=prompt, user_id=owner, session_id=session_id, limit=limit, threshold=threshold
    )


@router.post("/get_completion")
async def get_completion(request: Request, payload: ChatPayload, db=Depends(get_tenant_db)):
    """Async completion with owner-scoped exact response reuse."""
    logger.info(f"⚡ Async API Hit: Generating completion for tenant: {db.tenant_id}")
    session_id = request.headers.get("X-Session-ID")
    cache_scope = {
        "user_id": db.tenant_id,
        "tenant_id": db.workspace_id,
        "session_id": session_id,
    }
    try:
        # M2 Context Engine: memory/RAG ফ্যাক্ট এখন budgeted block হিসেবে যোগ হয়
        # (আগে অবাধ্য concatenation হতো — ERR-F03 context bloat)
        context_blocks: list[ContextBlock] = [
            ContextBlock(section=Section.USER, text=payload.prompt, priority=0, block_id="user")
        ]

        try:
            rag_results = await _recall_chat_memories(
                payload.prompt, owner=db.tenant_id, session_id=session_id, limit=3, threshold=0.55
            )
            if rag_results:
                rag_facts = []
                for r in rag_results:
                    metadata = r.get("metadata", {})
                    content = metadata.get("content", r.get("summary", ""))
                    if content:
                        rag_facts.append(f"- {content}")
                for idx, fact in enumerate(rag_facts):
                    context_blocks.append(
                        ContextBlock(
                            section=Section.KNOWLEDGE,
                            text=fact,
                            priority=idx,
                            block_id=f"kb:{idx}",
                        )
                    )
        except Exception as rag_err:
            logger.debug(f"RAG Retrieval bypassed: {rag_err}")

        # K2.3 stealth webhook-context: গেটওয়ে /v1/webhooks/ingest-এ নীরবে জমা ইভেন্টগুলো
        # একটি কমপ্যাক্ট, budgeted MEMORY block হিসেবে (চ্যানেল-পিং নয়)। ব্যর্থতা নীরব।
        try:
            from core.context_engine.webhook_events import build_webhook_context_block

            _wh_block = await build_webhook_context_block()
            if _wh_block:
                context_blocks.append(_wh_block)
        except Exception as wh_err:
            logger.debug(f"Webhook stealth-context bypassed: {wh_err}")

        # M19 P-C: ভাষা-লুপ বন্ধ — সংরক্ষিত preferred_language এখন মডেলের কাছে
        # পৌঁছায় (system-directive block)। পছন্দ-অনুপস্থিত/en → কোনো block নেই
        # (আজকের আচরণ)। kill-switch SUPREMEAI_LANGUAGE_LOOP=off।
        if language_loop_enabled():
            _lang_directive = build_language_directive(
                await resolve_preferred_language(db.tenant_id)
            )
            if _lang_directive:
                context_blocks.append(
                    ContextBlock(
                        section=Section.SYSTEM,
                        text=_lang_directive,
                        priority=0,
                        block_id="lang-directive",
                    )
                )

        # Governed Intelligence Routing check
        from core.intelligence import IntelligenceRouter

        router = IntelligenceRouter()
        routing_decision = router.route(payload.prompt)
        logger.info(
            f"🧠 Governed Chat Route: tier={routing_decision.tier.value} "
            f"classification={routing_decision.classification.value} "
            f"audit_id={routing_decision.audit_id}"
        )

        if routing_decision.budget.requires_approval:
            from core.intelligence import manual_tasks

            task = manual_tasks.create(
                category="chat_governance",
                title=f"Review sensitive chat operation: {payload.prompt[:40]}...",
                steps=[
                    "Review prompt intent",
                    "Confirm authorization",
                    "Approve execution via release workflow",
                ],
                evidence_required=["operator identity", "approval timestamp"],
            )
            return {
                "success": False,
                "status": "approval_required",
                "requires_approval": True,
                "manual_task": task.model_dump(),
                "response": "এই কাজটি সংবেদনশীল বা অপরিবর্তনীয় হওয়ায় হিউম্যান রিভিউয়ের জন্য ম্যানুয়াল টাস্ক রেজিস্ট্রিভুক্ত করা হয়েছে।",
                "cached": False,
                "governance": routing_decision.model_dump(mode="json"),
            }

        # M2 Context Engine: budgeted, smallest-sufficient-context prompt
        # বাংলা (M07 P-F): kill-switch SUPREMEAI_CONTEXT_ENGINE=off → raw-prompt
        # passthrough (budget ছাড়া) — লাউড-লগ, নীরব ভাব নয়।
        if context_engine_enabled():
            assembled = ContextEngine().assemble(context_blocks)
            enriched_prompt = assembled.prompt
            logger.info(
                f"🧩 Context Engine: {assembled.report.total_tokens}/{assembled.report.budget} tokens, "
                f"kept={len(assembled.report.kept)}, dropped={len(assembled.report.dropped)}"
            )
        else:
            enriched_prompt = payload.prompt
            logger.info(
                "🧩 Context Engine OFF (SUPREMEAI_CONTEXT_ENGINE=off) — "
                "raw prompt passthrough; budget assembly skipped"
            )
        enriched_prompt = await _augment_prompt(enriched_prompt)

        # Use the same server-selected model for lookup and inference. The
        # legacy model_name field is not authorization to select a provider.
        selected_model = await llm_gateway.performance_optimizer.optimize_model_selection("chat", enriched_prompt)
        cache_scope["model_name"] = selected_model
        try:
            cached_result = await multi_layer_cache.get(prompt=enriched_prompt, **cache_scope)
        except Exception:
            logger.warning("Chat cache unavailable; attempting inference")
            cached_result = None
        if cached_result:
            return {
                "success": True,
                "response": cached_result["response"],
                "cached": True,
                "cache_source": cached_result["source"],
                "latency_ms": cached_result.get("latency_ms", 0),
            }

        if await main_llm_circuit.should_attempt_external():
            try:
                # বাংলা মন্তব্য: সরাসরি গুগল নেটিভ ক্লায়েন্ট কল না করে ইউনিভার্সাল llm_gateway ব্যবহার করে এপিআই কল করা হচ্ছে
                # M16 P-A: tenant_id propagate — এই পথ যেন CostGuard-এর একই
                # spend feed-এ ভিড়ে যায় (আগে এটি metering-bypass ছিল; ড্যাশবোর্ডে
                # খরচ অদৃশ্য থাকত)।
                response = await llm_gateway.acompletion(
                    prompt=enriched_prompt,
                    model=selected_model,
                    # M03 P0-পূর্ণাংশ: InferenceContext বাধ্যতামূলক — টেন্যান্ট/
                    # টাস্ক অ্যাট্রিবিউশন এক-কাঠামোয় (M16 P-A spend feed এই পথেই)।
                    context=InferenceContext(
                        tenant_id=str(db.tenant_id) if db.tenant_id else "anonymous",
                        task_type="chat",
                        stream=False,
                    ),
                )
                response_text = response.get("text") if isinstance(response, dict) and response.get("success") else None
                if not isinstance(response_text, str) or not response_text.strip():
                    raise RuntimeError("Provider returned no answer")
                await main_llm_circuit.record_success()

                # Do not use a fallback model's answer as a future primary hit.
                if response.get("model") == selected_model:
                    try:
                        await multi_layer_cache.set(prompt=enriched_prompt, response=response_text, **cache_scope)
                    except Exception:
                        logger.warning("Chat cache write unavailable; returning the generated answer")

                return {
                    "success": True,
                    "response": response_text,
                    "cached": False,
                    "cache_source": "L5_AI_MODEL",
                    "source": "external",
                }
            except Exception as e:
                logger.warning(f"External LLM API fail: {e!s} — falling back")
                await main_llm_circuit.record_failure()
                # Fall through to fallback logic

        # --- Fallback Path ---
        try:
            fallback_results = await _recall_chat_memories(
                payload.prompt, owner=db.tenant_id, session_id=session_id, limit=1, threshold=0.75
            )
            if fallback_results:
                best = fallback_results[0]
                metadata = best.get("metadata", {})
                answer = metadata.get("content", best.get("summary", ""))

                similarity = best.get("similarity", 0.8)
                disclaimer = " (এই উত্তরটি সম্পূর্ণ নিশ্চিত নাও হতে পারে।)" if similarity < 0.8 else ""

                response_text = answer + disclaimer
                return {
                    "success": True,
                    "response": response_text,
                    "cached": False,
                    "cache_source": "KNOWLEDGE_BASE_FALLBACK",
                    "source": "knowledge_base",
                }
        except Exception as e:
            logger.exception(f"Knowledge base fallback query failed: {e}")

        return {
            "success": False,
            "response": "দুঃখিত, এই মুহূর্তে আপনার প্রশ্নের উত্তর দিতে পারছি না। একটু পরে আবার চেষ্টা করুন।",
            "cached": False,
            "cache_source": "FALLBACK_NO_MATCH",
            "source": "no_match",
        }
    except Exception as e:
        logger.error(f"Async LLM Error: {e!s}")
        raise HTTPException(status_code=500, detail="AI Gateway Timeout.") from e


# ⚡ ২. Fully Async Streaming Generator
@router.post("/stream_chat")
async def stream_chat(
    payload: ChatPayload,
    db=Depends(get_tenant_db),
    session_id: Annotated[str | None, Header(alias="X-Session-ID")] = None,
):
    """High-Concurrency Async SSE Streamer."""
    logger.info(f"🌊 SSE Stream Initiated for tenant: {db.tenant_id}")

    # বাংলা (#2259 D1): পুরনো self-sufficiency pre-check বাদ —
    # UnifiedLearningEngine-এ `process_chat_message` মেথডই ছিল না, ফলে
    # প্রতিটি /stream_chat রিকোয়েস্টেই AttributeError → warning log হতো এবং
    # fast-path কখনোই কাজ করত না (dead path)। Semantic recall fast-path
    # canonical Experience store-এর উপর দিয়ে #2259 D2-তে (query verification
    # সহ) ফিরে আসবে।

    async def async_generator():
        try:
            # M2 Context Engine blocks (ERR-F03: budgeted assembly)
            context_blocks: list[ContextBlock] = [
                ContextBlock(section=Section.USER, text=payload.prompt, priority=0, block_id="user")
            ]
            try:
                rag_results = await _recall_chat_memories(
                    payload.prompt, owner=db.tenant_id, session_id=session_id, limit=3, threshold=0.55
                )
                if rag_results:
                    rag_facts = []
                    for r in rag_results:
                        metadata = r.get("metadata", {})
                        content = metadata.get("content", r.get("summary", ""))
                        if content:
                            rag_facts.append(f"- {content}")
                    for idx, fact in enumerate(rag_facts):
                        context_blocks.append(
                            ContextBlock(
                                section=Section.KNOWLEDGE,
                                text=fact,
                                priority=idx,
                                block_id=f"kb:{idx}",
                            )
                        )
            except Exception as rag_err:
                logger.debug(f"RAG Retrieval bypassed in stream: {rag_err}")

            # K2.3 stealth webhook-context (SSE-পথ) — বিস্তারিত উপরের get_completion-এ।
            try:
                from core.context_engine.webhook_events import build_webhook_context_block

                _wh_block = await build_webhook_context_block()
                if _wh_block:
                    context_blocks.append(_wh_block)
            except Exception as wh_err:
                logger.debug(f"Webhook stealth-context bypassed in stream: {wh_err}")

            # M19 P-C: ভাষা-লুপ বন্ধ (SSE-পথ) — বিস্তারিত উপরের get_completion-এ।
            # বাংলা: এটি নেস্টেড async_generator — identity এখানে db.tenant_id।
            if language_loop_enabled():
                _lang_directive = build_language_directive(
                    await resolve_preferred_language(db.tenant_id)
                )
                if _lang_directive:
                    context_blocks.append(
                        ContextBlock(
                            section=Section.SYSTEM,
                            text=_lang_directive,
                            priority=0,
                            block_id="lang-directive",
                        )
                    )

            # M2 Context Engine: budgeted, smallest-sufficient-context prompt
            # বাংলা (M07 P-F): kill-switch SUPREMEAI_CONTEXT_ENGINE=off → raw-prompt
            # passthrough (budget ছাড়া) — লাউড-লগ, নীরব ভাব নয়।
            if context_engine_enabled():
                assembled = ContextEngine().assemble(context_blocks)
                enriched_prompt = assembled.prompt
                logger.info(
                    f"🧩 Context Engine: {assembled.report.total_tokens}/{assembled.report.budget} tokens, "
                    f"kept={len(assembled.report.kept)}, dropped={len(assembled.report.dropped)}"
                )
            else:
                enriched_prompt = payload.prompt
                logger.info(
                    "🧩 Context Engine OFF (SUPREMEAI_CONTEXT_ENGINE=off) — "
                    "raw prompt passthrough; budget assembly skipped"
                )
            enriched_prompt = await _augment_prompt(enriched_prompt)

            if await main_llm_circuit.should_attempt_external():
                started = False
                try:
                    # বাংলা: ইউনিভার্সাল llm_gateway ব্যবহার করে স্ট্রিমিং সম্পন্ন করা হচ্ছে
                    # M16 P-A: streaming পথেও tenant_id propagate — non-streaming
                    # পথের সাথে একই metering parity।
                    response_stream = await llm_gateway.acompletion(
                        prompt=enriched_prompt,
                        # M03 P0-পূর্ণাংশ: streaming পথেও context বাধ্যতামূলক —
                        # non-streaming-এর সাথে একই attribution parity।
                        context=InferenceContext(
                            tenant_id=str(db.tenant_id) if db.tenant_id else "anonymous",
                            task_type="chat",
                            stream=True,
                        ),
                    )

                    meta_payload = json.dumps(
                        {"meta": {"provider": "llm_gateway", "status": "streaming"}}
                    )
                    yield f"data: {meta_payload}\n\n"

                    async for chunk in response_stream:
                        if chunk:
                            # SSE (Server-Sent Events) স্ট্যান্ডার্ড ফরম্যাট with JSON chunking
                            started = True
                            chunk_payload = json.dumps({"token": chunk})
                            yield f"data: {chunk_payload}\n\n"

                    if not started:
                        raise RuntimeError("Provider returned an empty stream")
                    await main_llm_circuit.record_success()
                    yield "data: [DONE]\n\n"

                    return

                except Exception as e:
                    logger.warning("External LLM API stream failed (%s)", type(e).__name__)
                    await main_llm_circuit.record_failure()
                    if started:
                        yield 'data: {"error": "Provider stream interrupted"}\n\n'
                        return

            # --- Fallback Path ---
            try:
                fallback_results = await _recall_chat_memories(
                    payload.prompt, owner=db.tenant_id, session_id=session_id, limit=1, threshold=0.75
                )
                if fallback_results:
                    best = fallback_results[0]
                    metadata = best.get("metadata", {})
                    answer = metadata.get("content", best.get("summary", ""))

                    similarity = best.get("similarity", 0.8)
                    disclaimer = " (এই উত্তরটি সম্পূর্ণ নিশ্চিত নাও হতে পারে।)" if similarity < 0.8 else ""

                    response_text = answer + disclaimer
                    chunk_payload = json.dumps({"token": response_text})
                    meta_payload = json.dumps(
                        {"meta": {"provider": "cache_fallback", "status": "completed"}}
                    )
                    yield f"data: {meta_payload}\n\n"
                    yield f"data: {chunk_payload}\n\n"
                    yield "data: [DONE]\n\n"
                    return
            except Exception as e:
                logger.exception(f"Knowledge base stream fallback failed: {e}")

            yield 'data: {"error": "No chat route available"}\n\n'
        except Exception as e:
            logger.error(f"Stream broken: {e!s}")
            yield 'data: {"error": "Internal Stream Error"}\n\n'

    # বাংলা: SSE হেডার — proxy/CDN বাফারিং রোধে ক্রিটিক্যাল।
    return StreamingResponse(
        async_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # nginx বাফারিং রোধে
            "Content-Encoding": "identity",  # কম্প্রেশন বন্ধ — SSE-এর জন্য প��রয���োজন
        },
    )


@router.get("/learning/stats")
async def get_learning_stats(db=Depends(get_tenant_db)):
    """Learning telemetry stats from the canonical LearningStore (#2259 D1).

    বাংলা: আগে এটি UnifiedLearningEngine-এর async `get_stats()`-কে await না
    করে coroutine রিটার্ন করত → endpoint কখনোই কাজ করত না। এখন সরাসরি
    durable LearningStore-এর বাস্তব stats।"""
    from core.learning import get_learning_store

    return get_learning_store().get_stats()
