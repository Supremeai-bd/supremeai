"""Shared loader for the split "🔧 Nightly Ops & Maintenance" workflow.

বাংলা: `ops-maintenance.yml` এখন শুধু umbrella (trigger + preflight + caller job + summary);
আর্ম-গুলো `_nightly-*.yml` reusable ফাইলে (on: workflow_call)। টেস্টগুলো আগে এক ফাইল পড়ত —
এখন এই loader GitHub যেভাবে রান করে সেই *কার্যকর* (flattened) রূপ দেয়:

* umbrella-র প্রতিটি `uses: ./.github/workflows/<file>` caller job-এর জায়গায় সেই ফাইলের job-গুলো বসে;
* caller যে input `${{ needs.<job>.outputs.<x> }}` দিয়ে ভরে, ভেতরের `inputs.<name>` আবার সেই
  expression-এ ফেরে (রানটাইমে মান এটাই);
* caller-এর `needs` প্রতিটি ভেতরের job-এর `needs`-এর শুরুতে যোগ হয় (রানটাইমে এরা caller-এর পরে চলে)।

dispatch toggles একই নামে pass-through হয় (`run_x: ${{ inputs.run_x == true }}`), তাই সেগুলো
অপরিবর্তিত থাকে — সেই চুক্তি `test_nightly_ops_split.py` আলাদাভাবে যাচাই করে।
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
UMBRELLA = WORKFLOWS / "ops-maintenance.yml"
LOCAL_CALL = "./.github/workflows/"
_OUTPUT_REF = re.compile(r"\$\{\{\s*(needs\.[\w-]+\.outputs\.\w+)\s*\}\}")


def _load(path: Path, loader: Any = yaml.SafeLoader) -> dict[str, Any]:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)  # noqa: S506 — Safe/BaseLoader only


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def called_files() -> list[Path]:
    """umbrella যে reusable ফাইলগুলো ডাকে — umbrella-র job ক্রমে।"""
    jobs = _load(UMBRELLA)["jobs"]
    return [WORKFLOWS / job["uses"][len(LOCAL_CALL):] for job in jobs.values()
            if str(job.get("uses", "")).startswith(LOCAL_CALL)]


def nightly_files() -> list[Path]:
    return [UMBRELLA, *called_files()]


def nightly_text() -> str:
    """সব nightly ফাইলের কাঁচা টেক্সট (umbrella আগে) — টেক্সট-ভিত্তিক wiring চেকের জন্য।"""
    return "\n".join(p.read_text(encoding="utf-8") for p in nightly_files())


def _inline(caller: dict[str, Any], loader: Any) -> dict[str, Any]:
    if "if" in caller:  # বাংলা: caller-স্তরের শর্ত এখনো নেই; এলে এখানে AND করতে হবে — নীরবে বাদ নয়।
        raise NotImplementedError("caller-level `if:` on a nightly reusable call is not modelled")
    sub = _load(WORKFLOWS / caller["uses"][len(LOCAL_CALL):], loader)
    refs = {key: m[1] for key, value in (caller.get("with") or {}).items()
            if (m := _OUTPUT_REF.fullmatch(str(value).strip()))}
    caller_needs = _as_list(caller.get("needs"))
    out: dict[str, Any] = {}
    for job_id, job in sub["jobs"].items():
        text = json.dumps(job, ensure_ascii=False)
        for key, expr in refs.items():
            text = re.sub(rf"\binputs\.{re.escape(key)}\b", expr, text)
        flat = json.loads(text)
        if caller_needs:
            flat["needs"] = caller_needs + [n for n in _as_list(flat.get("needs")) if n not in caller_needs]
        out[job_id] = flat
    return out


def nightly_workflow(loader: Any = yaml.SafeLoader) -> dict[str, Any]:
    """umbrella-র top-level (on/permissions/concurrency/env) + সব job-এর কার্যকর flattened রূপ।

    `loader=yaml.BaseLoader` দিলে সব scalar স্ট্রিং থাকে (যেমন retention-days == "30") — যে টেস্ট
    GitHub-এর কাঁচা মান যাচাই করে তার জন্য।
    """
    umbrella = _load(UMBRELLA, loader)
    jobs: dict[str, Any] = {}
    for job_id, job in umbrella["jobs"].items():
        if str(job.get("uses", "")).startswith(LOCAL_CALL):
            inlined = _inline(job, loader)
            clash = set(inlined) & set(jobs)
            assert not clash, f"duplicate nightly job ids across files: {sorted(clash)}"
            jobs.update(inlined)
        else:
            jobs[job_id] = job
    return {**umbrella, "jobs": jobs}


def nightly_jobs() -> dict[str, Any]:
    return nightly_workflow()["jobs"]


def nightly_job_text(job_id: str) -> str:
    """একটা job-এর কাঁচা YAML ব্লক (মন্তব্যসহ), যে ফাইলেই থাকুক।"""
    pattern = re.compile(rf"^  {re.escape(job_id)}:\s*$", re.MULTILINE)
    for path in nightly_files():
        text = path.read_text(encoding="utf-8")
        found = pattern.search(text)
        if found:
            nxt = re.compile(r"^  [A-Za-z0-9_-]+:\s*$", re.MULTILINE).search(text, found.end())
            return text[found.start():nxt.start() if nxt else len(text)]
    raise KeyError(job_id)
