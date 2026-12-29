"""Workspace context assembler: AGENTS.md নির্দেশনা + সময় + references।

DeepSeek Harness-এর `context/` গ্রুপের ধারণা (model-visible request context):
workspace instruction ফাইল থেকে প্রাসঙ্গিক অংশ, বর্তমান সময়ের প্রসঙ্গ,
এবং caller-এর দেওয়া reference — সব progressive budget-এর ভেতরে fit করে।

SupremeAI-এ বাস্তব জায়গা: core/knowledge/context_synthesizer.py-এর assembly-তে
stage অনুযায়ী (discovery-তে সারাংশ, activation-এ প্রাসঙ্গিক section)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_WORKSPACE_CONTEXT_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from datetime import UTC, datetime, timezone
from pathlib import Path

from core.knowledge.context_compaction import STAGE_BUDGETS, estimate_tokens, fit_context


def _extract_relevant_section(text: str, query: str) -> str:
    """Markdown heading section গুলো থেকে query-র সাথে মেলে এমন অংশ তোলে।"""
    if not query:
        return text
    current_title = ""
    current: list[str] = []
    chunks: list[tuple[str, str]] = []
    for line in text.splitlines():
        if line.startswith("#"):
            if current:
                chunks.append((current_title, "\n".join(current)))
            current_title = line.lstrip("# ").strip()
            current = [line]
        else:
            current.append(line)
    if current:
        chunks.append((current_title, "\n".join(current)))
    q = query.lower()
    hits = [body for title, body in chunks if q in title.lower() or q in body.lower()]
    return "\n\n".join(hits) if hits else text


class WorkspaceContextAssembler:
    def __init__(self, workspace_root: str | Path):
        self.root = Path(workspace_root)

    def assemble(self, stage: str = "activation", query: str = "",
                 references: list[str] | None = None, now: datetime | None = None) -> str:
        budget_stage = stage if stage in STAGE_BUDGETS else "activation"
        parts: list[str] = []
        agents_path = self.root / "AGENTS.md"
        if agents_path.exists():
            raw = agents_path.read_text(encoding="utf-8", errors="ignore")
            relevant = _extract_relevant_section(raw, query)
            # discovery-তে পুরো ফাইল নয়, সারাংশ-আকারে fit_context দিয়ে কাটা
            parts.append(fit_context(budget_stage, relevant))
        ts = (now or datetime.now(UTC)).isoformat()
        parts.append(f"[সময় প্রসঙ্গ: {ts}]")
        for ref in references or []:
            parts.append(fit_context(budget_stage, f"[reference] {ref}"))
        joined = "\n\n".join(p for p in parts if p)
        # পুরো assembler-এর আউটপুটও stage budget ছাড়াবে না
        return fit_context(budget_stage, joined) if estimate_tokens(joined) > STAGE_BUDGETS[budget_stage] else joined
