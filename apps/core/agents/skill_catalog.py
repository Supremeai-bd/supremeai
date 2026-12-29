"""Lazy skills catalog: context-এ শুধু নাম + ১ লাইনের সারাংশ, বডি on-demand।

DeepSeek Harness-এর `skill/` catalog/loader প্যাটার্নের নিজস্ব বাস্তবায়ন।
SupremeAI-এর বাস্তব জায়গা: apps/core/agents/skill_librarian.py +
core/schemas/skill_index.py (SkillIndexManager ইতিমধ্যে আছে) — তার ওপর পাতলা catalog layer।

যাচাইকৃত অভাব: skill_librarian.py-তে lifecycle/quarantine আছে, lazy catalog নেই।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SKILL_CATALOG_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from dataclasses import dataclass, field


def _one_line(text: str, limit: int = 140) -> str:
    line = " ".join((text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


@dataclass
class SkillEntry:
    name: str
    summary: str  # ১ লাইনের বিবরণ (catalog-এ এটাই যাবে)
    body: str     # পুরো নির্দেশনা (শুধু load করলেই আসবে)
    source: str = "local"
    version: str = "1"

    @property
    def instruction_bearing(self) -> bool:
        # Pruner/spiller-এর সুরক্ষার জন্য চিহ্ন — skill body কখনো কাটা যাবে না।
        return True


@dataclass
class LoadedSkill:
    entry: SkillEntry
    loaded_via: str = "on-demand"


class LazySkillsCatalog:
    def __init__(self, entries: list[SkillEntry] | None = None):
        self._entries: dict[str, SkillEntry] = {}
        self.load_counts: dict[str, int] = {}
        for e in entries or []:
            self.register(e)

    def register(self, entry: SkillEntry) -> None:
        entry.summary = _one_line(entry.summary)
        self._entries[entry.name] = entry

    @classmethod
    def from_manifest_dicts(cls, manifests) -> LazySkillsCatalog:
        """আসল ``SkillIndexManager``/manifest dict থেকে catalog বানানোর adapter।

        বাংলা: ``core.schemas.skill_manifest.SkillManifest``-এর dict রূপ
        (``skill_id``/``name``/``description``/``version``) ম্যাপ করা হয়।
        Manifest-এ instruction body না থাকলে body খালি থাকে — load() তখন
        সৎভাবে খালি ফেরত দেয় (ভুয়া নির্দেশনা কখনো বানানো হয় না); body
        থাকা dict-এ ``instructions``/``body``/``content`` কী নেওয়া হয়।
        """
        catalog = cls()
        for m in manifests or []:
            if isinstance(m, dict):
                data = m
            else:  # pydantic model ইত্যাদি — attributes পড়া হয়
                data = {
                    k: getattr(m, k, None)
                    for k in ("skill_id", "name", "description", "version",
                              "source_url", "instructions", "body", "content")
                }
            name = str(data.get("skill_id") or data.get("name") or "").strip()
            if not name:
                continue
            summary = str(data.get("description") or data.get("summary") or "")
            body = str(data.get("instructions") or data.get("body") or data.get("content") or "")
            catalog.register(SkillEntry(
                name=name,
                summary=summary,
                body=body,
                source=str(data.get("source") or data.get("source_url") or "manifest"),
                version=str(data.get("version") or "1"),
            ))
        return catalog

    # --- catalog: শুধু name + one-line (token-সাশ্রয়ী) -------------------
    def catalog(self) -> list[dict[str, str]]:
        return [
            {"name": e.name, "summary": e.summary, "source": e.source, "version": e.version}
            for e in sorted(self._entries.values(), key=lambda x: x.name)
        ]

    def catalog_tokens_estimate(self) -> int:
        import core.knowledge.context_compaction as ctx

        return ctx.estimate_tokens("\n".join(f"{c['name']}: {c['summary']}" for c in self.catalog()))

    def full_bodies_tokens_estimate(self) -> int:
        import core.knowledge.context_compaction as ctx

        return ctx.estimate_tokens("\n".join(e.body for e in self._entries.values()))

    # --- on-demand load --------------------------------------------------
    def load(self, name: str) -> LoadedSkill:
        if name not in self._entries:
            raise KeyError(f"skill '{name}' catalog-এ নেই। উপলব্ধ: {sorted(self._entries)}")
        self.load_counts[name] = self.load_counts.get(name, 0) + 1
        return LoadedSkill(entry=self._entries[name])

    def search_catalog(self, query: str, limit: int = 5) -> list[dict[str, str]]:
        """Query দিয়ে catalog-level search — ফলাফলেও শুধু ১ লাইন (বডি আসে না)।"""
        q = query.lower()
        scored = []
        for e in self._entries.values():
            score = (e.name.lower().count(q) * 3) + e.summary.lower().count(q)
            if q in e.name.lower() or q in e.summary.lower():
                scored.append((score, e))
        scored.sort(key=lambda t: -t[0])
        return [
            {"name": e.name, "summary": e.summary}
            for _, e in scored[:limit]
        ]
