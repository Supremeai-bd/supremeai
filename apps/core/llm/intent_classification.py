import re
from dataclasses import dataclass

# TaskType is the canonical enum (core/contracts/canonical_status.py).
# Its lowercase member names — general, coding, admin, … — are kept as
# aliases there, so the classifier's call sites are unchanged.
from core.contracts.canonical_status import TaskType


@dataclass
class Intent:
    task_type: TaskType
    confidence: float
    requires_admin: bool = False
    requires_vision: bool = False


# Tie-break priority: enum order, except the generic catch-all REASONING is moved
# just ahead of ADMIN (which keeps its existing last place).
_TIE_BREAK_ORDER: tuple[TaskType, ...] = tuple(
    t for t in TaskType if t not in (TaskType.REASONING, TaskType.ADMIN)
) + (TaskType.REASONING, TaskType.ADMIN)


class IntentClassifier:
    KEYWORDS = {
        TaskType.coding: [
            "code",
            "function",
            "python",
            "javascript",
            "bug",
            "debug",
            "api",
            "sql",
            "crash",
            "error",
            "program",
            "class",
            "method",
            "variable",
            "loop",
            "algorithm",
            "compile",
            "runtime",
            "exception",
            "stack",
            "syntax",
        ],
        TaskType.translation: [
            "translate",
            "translation",
            "bengali",
            "hindi",
            "french",
            "spanish",
            "arabic",
            "japanese",
            "german",
        ],
        TaskType.sentiment: ["sentiment", "mood", "emotion", "positive", "negative"],
        TaskType.vision: [
            "image",
            "picture",
            "screenshot",
            "photo",
            "vision",
            "see",
            "look",
        ],
        TaskType.reasoning: [
            "prove",
            "proof",
            "math",
            "logic",
            "deduce",
            "analyze",
            "plan",
        ],
        TaskType.admin: ["admin", "rule", "kill switch", "stop", "shutdown", "disable"],
    }

    def classify(self, prompt: str) -> Intent:
        text = prompt.lower()
        scores = dict.fromkeys(TaskType, 0)
        for task_type, words in self.KEYWORDS.items():
            for w in words:
                if re.search(r"(^|\W)" + re.escape(w) + r"(\W|$)", text):
                    scores[task_type] += 1
        if max(scores.values()) == 0:
            return Intent(task_type=TaskType.general, confidence=0.5)
        # বাংলা মন্তব্য (#1580): সমান score-এ আগে enum-ক্রম জিতত — generic `reasoning` ("analyze",
        # "plan") enum-এ আগে থাকায় "analyze the sentiment ..." sentiment-এর বদলে reasoning হতো।
        # এখন tie-এ নির্দিষ্ট domain অগ্রাধিকার পায়; `admin` আগের মতোই শেষে (gating আচরণ অপরিবর্তিত)।
        best = max(_TIE_BREAK_ORDER, key=lambda t: scores[t])
        total = sum(scores.values())
        confidence = scores[best] / total
        return Intent(
            task_type=best,
            confidence=round(confidence, 3),
            requires_admin=(best == TaskType.admin),
            requires_vision=(best == TaskType.vision),
        )
