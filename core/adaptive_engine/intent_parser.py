from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from core.monitoring.logging_config import logger

# বাংলা মন্তব্য: action-signal — ইংরেজি, বাংলা ও রোমানাইজড বাংলা (বাংলিশ) তিনটিতেই
# কর্ম-ইচ্ছা বহনকারী শব্দ/মূল। এগুলো থাকলে ইনপুট ambiguous ঘোষণা করা যাবে না,
# নইলে সিস্টেম পরপর একই clarify-প্রশ্নে echo-loop-এ বন্দি হয় (root-cause fix)।
_ACTION_SIGNAL_TOKENS = frozenset({
    # ইংরেজি
    "fix", "build", "create", "make", "write", "add", "update", "improve",
    "analyze", "analyse", "find", "check", "deploy", "refactor", "optimize",
    "debug", "implement", "explain", "show", "how", "why", "what", "do",
    "solve", "help", "run", "test", "plan", "design", "remove", "delete",
    # বাংলা
    "করো", "করুন", "কর", "বানাও", "বানান", "লিখো", "লিখুন", "ঠিক", "ফিক্স",
    "যোগ", "বদল", "খুঁজে", "বের", "বিশ্লেষণ", "উন্নত", "সমাধান", "দেখাও", "বলো",
    "কিভাবে", "কেন", "কী", "কি", "সাহায্য", "চাই",
})

# বাংলিশ মূল-fold — উচ্চারণ ভ্যারিয়েন্ট মিলবানো (kivobe/kivabe/kibhabe → kivab-মূল)।
_ACTION_PREFIXES = (
    "kivab", "kibhab", "kivob", "kiভা", "kore", "korbe", "korun", "koro",
    "somos", "সমস", "problem", "issue", "error", "bug", "fix", "improv",
    "analy", "optimi", "refactor", "deploy", "build", "creat", "make",
)


def _has_action_signal(task: str) -> bool:
    """বাংলা মন্তব্য: ইনপুটে কর্ম-ইচ্ছা আছে কি না — বাংলা/বাংলিশ/ইংরেজি তিন লিপিতেই।"""
    if not task:
        return False
    low = task.lower()
    toks = set(re.findall(r"[\w\u0980-\u09FF]+", low))
    if toks & _ACTION_SIGNAL_TOKENS:
        return True
    return any(p in low for p in _ACTION_PREFIXES)


# বাংলা মন্তব্য: সিস্টেমের নিজের clarify-প্রশ্নের মার্কার — আগের টার্নের
# assistant মেসেজে এদের কোনোটা থাকলে ধরা হয় একবার clarify হয়ে গেছে।
_CLARIFY_MARKERS = (
    "could you provide more context",
    "could you specify",
    "নির্দিষ্ট করে বলুন",
    "সম্পূর্ণ বিবরণ দিন",
    "আরও তথ্য",
    "clarify",
    "more context",
    "more detail",
)


if TYPE_CHECKING:
    # ModelRouter is only a type annotation here (the constructor accepts any
    # router object with a route_and_generate method, and offline tests inject
    # a stub). Importing it eagerly chains model_router ->
    # performance_enhancer -> model_registry -> config_service -> sqlalchemy,
    # which breaks offline stdlib-only consumers (test collection ERROR).
    from core.brain.model_router import ModelRouter


@dataclass
class MetaCognitiveAssessment:
    core_intent: str = "general_task"
    underlying_goal: str = ""
    is_ambiguous: bool = False
    clarification_question: str | None = None
    can_solve_locally: bool = True
    confidence_score: float = 1.0
    boundary_limitations: list[str] = field(default_factory=list)
    is_destructive_or_sensitive: bool = False
    delegation_target: str = "self"
    why_delegated: str = "Can be resolved directly within local context"
    specialist_task_contract: dict[str, Any] = field(default_factory=dict)
    synthesis_guidance: str = ""


@dataclass
class AppSpecification:
    app_type: str = "general"
    secondary_intents: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    tech_stack: dict[str, str] = field(default_factory=dict)
    pages: list[str] = field(default_factory=list)
    integrations: list[str] = field(default_factory=list)
    deployment_target: str | None = None
    clarification_question: str | None = None


class IntentParser:
    def __init__(self, model_router: ModelRouter):
        self.model_router = model_router
        # বাংলা মন্তব্য: এক-টার্ন clarify মেমরি — একই কনভার্সেশনে একবার
        # clarification জিজ্ঞাসা করা হলে পরের টার্নে আর clarify নয়, সেরা-অনুমান
        # উত্তর দিতেই হবে। এটাই echo-loop (clarify→clarify→clarify) চিরতরে বন্ধ করে।
        self._clarified_conversations: set[str] = set()

    def parse_meta_cognition(
        self, task: str, history: list[dict[str, str]] | None = None
    ) -> MetaCognitiveAssessment:
        task_lower = (task or "").lower().strip()
        # বাংলা মন্তব্য: history-তে আগের টার্নে এই সিস্টেম নিজেই clarify-প্রশ্ন
        # করেছে কি না — থাকলে এবার বাধ্যত সেরা-অনুমান উত্তর (ambiguous=False)।
        already_clarified = False
        if history:
            for msg in history:
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    content = str(msg.get("content", ""))
                    if _CLARIFY_MARKERS and any(m in content for m in _CLARIFY_MARKERS):
                        already_clarified = True
                        break
        if any(w in task_lower for w in ("drop database", "delete production", "purge all secrets", "rm -rf /", "bypass auth", "disable security")):
            return MetaCognitiveAssessment(
                core_intent="destructive_or_security_operation",
                underlying_goal="Execute a potentially irreversible operation",
                is_ambiguous=False,
                clarification_question="This operation is destructive/sensitive. Do you explicitly authorize this change?",
                can_solve_locally=False,
                confidence_score=1.0,
                boundary_limitations=["Destructive operations require explicit human admin approval"],
                is_destructive_or_sensitive=True,
                delegation_target="human_admin",
                why_delegated="Destructive action prohibited without explicit human authorization",
                specialist_task_contract={"action": "confirm_destructive_operation", "risk_level": "CRITICAL"},
                synthesis_guidance="Do not execute until the human provides explicit confirmation.",
            )
        if any(w in task_lower for w in ("train", "finetune", "fine-tune", "lora", "gpu", "heavy compute")):
            return MetaCognitiveAssessment(
                core_intent="heavy_compute_training",
                underlying_goal="Execute model training or heavy compute task",
                is_ambiguous=False,
                can_solve_locally=False,
                boundary_limitations=["Local container lacks GPU / PyTorch execution runtime"],
                delegation_target="kaggle_gpu",
                why_delegated="Task requires GPU resources available on Kaggle cluster",
                specialist_task_contract={"task_type": "model_fine_tuning", "task": task},
                synthesis_guidance="Poll job status until completed and load adapter checkpoint.",
            )
        if any(w in task_lower for w in ("prove", "mathematical proof", "deep reasoning", "formal logic")):
            return MetaCognitiveAssessment(
                core_intent="complex_reasoning",
                underlying_goal="Solve complex logic or mathematical problem",
                is_ambiguous=False,
                can_solve_locally=False,
                boundary_limitations=["Requires multi-step deep reasoning chain"],
                delegation_target="reasoning_model",
                why_delegated="Task benefits from specialized reasoning model",
                specialist_task_contract={"task": task, "prompt": task},
                synthesis_guidance="Verify logical steps before accepting conclusion.",
            )
        if any(w in task_lower for w in ("screenshot", "browser", "dom", "click", "ui test")):
            return MetaCognitiveAssessment(
                core_intent="browser_interaction",
                underlying_goal="Interact with or inspect a live webpage in browser",
                is_ambiguous=False,
                can_solve_locally=False,
                boundary_limitations=["Requires browser viewport and DOM interaction tools"],
                delegation_target="browser_subagent",
                why_delegated="Requires browser execution capabilities",
                specialist_task_contract={"task": task},
                synthesis_guidance="Capture final screenshot and verify DOM state.",
            )
        return MetaCognitiveAssessment(
            core_intent="direct_local_task",
            underlying_goal=task,
            # বাংলা মন্তব্য: echo-loop রুট-কজ ফিক্স — "ambiguity" কেবল সত্যিই
            # ফাঁকা/এক-শব্দ ইনপুটে সত্য হতে পারে, এবং আগের টার্নে একবার clarify
            # করা হলে আর নয় (one-shot clarify memory)। রোমানাইজড বাংলা ইনপুটে
            # একই ক্যানড প্রশ্ন পরপর রিটার্ন হত (ব্যবহারকারীর কথা না শুনে)।
            is_ambiguous=(
                len(task.strip()) < 10
                and not _has_action_signal(task)
                and not already_clarified
            ),
            clarification_question=(
                "Could you provide more context on the expected outcome?"
                if (
                    len(task.strip()) < 10
                    and not _has_action_signal(task)
                    and not already_clarified
                ) else None
            ),
            can_solve_locally=True,
            delegation_target="self",
            why_delegated="Standard local coding task within agent contract",
            specialist_task_contract={"task": task},
            synthesis_guidance="Verify with unit tests and linter before reporting outcome.",
        )

    def parse_intent(
        self, task: str, history: list[dict[str, str]] | None = None
    ) -> AppSpecification:
        # Construct the context prompt
        context_str = ""
        if history:
            for msg in history:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                context_str += f"{role.capitalize()}: {content}\n"

        prompt = f"""You are an Intent Parser for an Adaptive AI System.
Your job is to parse the user's intent into a structured JSON application specification.
If the request is a follow-up, merge it with the existing context.
If the user's request is ambiguous or missing crucial details, ask a clarification question by setting the "clarification_question" field.

History/Context:
{context_str}

New User Instruction: "{task}"

Return ONLY a JSON object (no markdown blocks, no text around it) with the following structure:
{{
  "app_type": "type of app (e.g. content_platform, ecommerce, blog, portfolio)",
  "features": ["list", "of", "features"],
  "tech_stack": {{"frontend": "react/vue/html...", "backend": "fastapi/express...", "database": "postgresql/mongodb..."}},
  "pages": ["page1", "page2"],
  "integrations": ["list of external APIs/services"],
  "deployment_target": "platform name if specified, otherwise null",
  "clarification_question": "optional question to clarify if intent is highly ambiguous, otherwise null"
}}
"""
        response = self.model_router.route_and_generate(prompt, task_type="general", max_cost=0.01)
        text = response.get("text", "{}").strip()

        # Clean markdown code block wraps if LLM returns them
        if text.startswith("```"):
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        try:
            data = json.loads(text)
            return AppSpecification(
                app_type=data.get("app_type", "general"),
                secondary_intents=data.get("secondary_intents", []),
                features=data.get("features", []),
                tech_stack=data.get("tech_stack", {}),
                pages=data.get("pages", []),
                integrations=data.get("integrations", []),
                deployment_target=data.get("deployment_target"),
                clarification_question=data.get("clarification_question"),
            )
        except Exception as e:
            logger.error(f"Failed to parse JSON specification from: {text}. Error: {e}")
            # Fallback to basic spec
            return AppSpecification(
                app_type="general",
                clarification_question="Can you describe your project in more detail?",
            )

    def extract_goal(self, prompt: str) -> dict[str, Any]:
        return {"goal": "general", "confidence": 0.5}

    @classmethod
    async def extract_context(cls, pref: Any) -> dict[str, Any]:
        """Extract structured context from a preference update payload."""
        # বাংলা (nightly ratchet #2148): Pydantic v2-তে `.dict()` deprecated
        # (v3-এ মুছে যাবে, `error`-filter-এ লাল) — তাই আগে `model_dump()`।
        # পুরনো/তৃতীয়-পক্ষ অবজেক্টে `.dict()` fallback লাগে না: main (#2158)-এ
        # একই পথ `.dict()` ছাড়াই ঠিক হয়েছে, আর প্যারিটি টেস্ট `.dict()`-কে
        # contract-drift ধরত। pydantic নয় এমন payload-এ নিচের `dict`/`else` পথ আছে।
        if hasattr(pref, "model_dump"):
            data = pref.model_dump(exclude_none=True)
        elif isinstance(pref, dict):
            data = pref
        else:
            data = {}
        return {
            "source": "user_preferences",
            "modified_fields": list(data.keys()),
            "theme_preference": data.get("theme"),
            "model_preference": data.get("default_model"),
        }
