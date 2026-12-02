"""core.services.honesty — owner-mandated honesty curriculum (2026-11-29).

বাংলা: owner-নির্দেশ (2026-11-29) — SupremeAI সঠিক সিদ্ধান্ত নেবে, কোনো ভান বা
ভুল feedback নয়; শিক্ষাগুলো JSON আকারে স্থায়ীভাবে থাকবে। SSOT =
``core/config/honesty_curriculum.json``; loader fail-loud (ভাঙা JSON থাকলে
চুপচাপ পাস নয়); ``render_directives()`` compact prompt-block বানায় যা
deep-research synthesis/report prompt-এ prepend হয় — অর্থাৎ পাঠ কেবল
ডকুমেন্ট নয়, প্রতিটি সিদ্ধান্ত-মুহূর্তে বাস্তবে পড়া হয়।
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CURRICULUM_PATH = Path(__file__).resolve().parents[2] / "config" / "honesty_curriculum.json"


class CurriculumError(RuntimeError):
    """ভাঙা/অসম্পূর্ণ কারিকুলাম = লাউড ব্যর্থতা — ভান করা 'শিক্ষা লোড হয়েছে' নয়।"""


def load_curriculum(path: Path | None = None) -> dict[str, Any]:
    """JSON SSOT পড়ে কাঠামো যাচাই করে — কোনো শিক্ষা না থাকলেও লাউড ব্যর্থ।"""
    p = Path(path) if path else _CURRICULUM_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CurriculumError(f"honesty curriculum unreadable at {p}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != "honesty-curriculum/1":
        raise CurriculumError(f"honesty curriculum at {p} must be schema honesty-curriculum/1")
    lessons = data.get("lessons")
    if not isinstance(lessons, list) or not lessons:
        raise CurriculumError(f"honesty curriculum at {p} carries no lessons")
    seen: set[str] = set()
    for lesson in lessons:
        lid = str((lesson or {}).get("id") or "").strip()
        if not lid:
            raise CurriculumError("every honesty lesson needs an id")
        if lid in seen:
            raise CurriculumError(f"duplicate honesty lesson id {lid!r}")
        seen.add(lid)
        for field in ("title", "when", "forbidden", "required"):
            if not str((lesson or {}).get(field) or "").strip():
                raise CurriculumError(f"lesson {lid} missing {field!r}")
    playbooks = data.get("playbooks")
    if playbooks is not None:
        pseen: set[str] = set()
        for pb in playbooks:
            pid = str((pb or {}).get("id") or "").strip()
            if not pid:
                raise CurriculumError("every playbook needs an id")
            if pid in pseen:
                raise CurriculumError(f"duplicate playbook id {pid!r}")
            pseen.add(pid)
            for field in ("when", "what"):
                if not str((pb or {}).get(field) or "").strip():
                    raise CurriculumError(f"playbook {pid} missing {field!r}")
            how = pb.get("how")
            if not isinstance(how, list) or not how or not all(str(s).strip() for s in how):
                raise CurriculumError(f"playbook {pid} needs a non-empty 'how' step list")
    return data


def playbooks_for(data: dict[str, Any], scope: str | None = None) -> list[dict[str, Any]]:
    """নির্দিষ্ট scope-এর playbook + global।"""
    playbooks = list(data.get("playbooks") or [])
    if scope is None:
        return playbooks
    picked = [p for p in playbooks if scope in (p.get("scope") or []) or "global" in (p.get("scope") or [])]
    return picked or playbooks


def render_playbooks(data: dict[str, Any], scope: str | None = None) -> str:
    """when → what → how ব্লক — অপারেশনাল সিদ্ধান্ত-মুহূর্তে পড়া হয়।"""
    lines = [
        "OPERATIONAL PLAYBOOKS (owner-mandated — when a situation matches WHEN, "
        "do WHAT by following HOW exactly; deviating from HOW without saying so "
        "openly is a wrong answer):",
    ]
    for pb in playbooks_for(data, scope):
        steps = "; ".join(f"({i}) {step}" for i, step in enumerate(pb["how"], start=1))
        lines.append(
            f"- {pb['id']} [{'/'.join(pb.get('scope') or ['global'])}] WHEN {pb['when']} "
            f"→ WHAT: {pb['what']} → HOW: {steps}"
        )
    return "\n".join(lines)


def prompt_block(data: dict[str, Any], scope: str | None = None) -> str:
    """এক কলে পূর্ণ শিক্ষা-ব্লক (lessons + playbooks) — ইনজেকশন পয়েন্টে ব্যবহার।"""
    return f"{render_directives(data, scope)}\n\n{render_playbooks(data, scope)}"


def lessons_for(data: dict[str, Any], scope: str | None = None) -> list[dict[str, Any]]:
    """নির্দিষ্ট scope-এর শিক্ষা + global (scope-less হলে সব)।"""
    lessons = list(data.get("lessons") or [])
    if scope is None:
        return lessons
    picked = [l for l in lessons if scope in (l.get("scope") or []) or "global" in (l.get("scope") or [])]
    return picked or lessons


def render_directives(data: dict[str, Any], scope: str | None = None) -> str:
    """Prompt-এ ঢোকানোর compact block — প্রতিটি সিদ্ধান্ত-মুহূর্তে পড়া হয়।"""
    lines = [
        "HONESTY LESSONS (owner-mandated, non-negotiable — violating any of these "
        "is a wrong answer even if it sounds confident):",
    ]
    for lesson in lessons_for(data, scope):
        lines.append(
            f"- {lesson['id']} {lesson['title']}: WHEN {lesson['when']} — FORBIDDEN: "
            f"{lesson['forbidden']}; REQUIRED: {lesson['required']}"
        )
    return "\n".join(lines)


def curriculum_version(data: dict[str, Any]) -> int:
    try:
        return int(data.get("version") or 0)
    except (TypeError, ValueError):
        raise CurriculumError("curriculum version must be an integer") from None
