"""Effective (flattened) view of an umbrella workflow split into reusable parts.

বাংলা: umbrella (trigger + preflight + caller + summary) আর `on: workflow_call` অংশগুলো — GitHub এগুলো
একটাই রানে চালায়। টেস্ট আগে এক ফাইল পড়ত; এই loader সেই রানের *কার্যকর* রূপ দেয়:

* `uses: ./.github/workflows/<prefix>*.yml` caller job-এর জায়গায় সেই ফাইলের job-গুলো বসে
  (অন্য prefix-এর reusable call — যেমন `_cd-deploy.yml` — caller হিসেবেই থাকে, তাদের নিজস্ব টেস্ট আছে);
* caller যে input `${{ needs.<job>.outputs.<x> }}` দিয়ে ভরে, ভেতরের `inputs.<name>` আবার সেই
  expression-এ ফেরে (রানটাইমে মান এটাই);
* caller-এর `needs` অংশের root job-গুলোর `needs`-এর শুরুতে যোগ হয়;
* caller-স্তরের `if:` প্রতিটি ভেতরের job-এর `if:`-এর সাথে AND হয় (implicit `success()` মেনে; নীরবে বাদ নয়)।

dispatch input একই নামে pass-through হয়, তাই সেগুলো অপরিবর্তিত থাকে — সেই চুক্তি আলাদা split টেস্ট যাচাই করে।
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# বাংলা: stdlib-only চুক্তি — নাইটলি hygiene-এর bare unittest স্টেপ (যেমন test_issue_lifecycle) কোনো
# প্যাকেজ ইনস্টল ছাড়া চলে; সেখানে pyyaml নেই। তাই yaml এখানে lazy: text-only হেল্পারগুলো
# (workflow_text/job_text/unified_text/nightly_text) yaml ছাড়াই কাজ করে, আর yaml-পার্সিং চাইলে
# default_loader() স্পষ্ট বার্তায় ব্যর্থ হয়।
try:
    import yaml
except ModuleNotFoundError:  # bare stdlib env — দেখুন default_loader()
    yaml = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
LOCAL_CALL = "./.github/workflows/"
_OUTPUT_REF = re.compile(r"\$\{\{\s*(needs\.[\w-]+\.outputs\.\w+)\s*\}\}")
_EXPR = re.compile(r"^\$\{\{\s*(.*?)\s*\}\}$", re.S)


def default_loader() -> Any:
    """PyYAML থাকলে SafeLoader; না থাকলে স্পষ্ট বার্তায় ব্যর্থ (text-only পথে এটি ডাকা হয় না)।"""
    if yaml is None:
        raise RuntimeError(
            "PyYAML অনুপস্থিত: এই পথ yaml-পার্সিং দাবি করে — 'pip install pyyaml' দিন; "
            "text-only হেল্পার (workflow_text/job_text/unified_text/nightly_text) yaml ছাড়াই চলে"
        )
    return yaml.SafeLoader


def load(path: Path, loader: Any | None = None) -> dict[str, Any]:
    # বাংলা: loader আগে resolve — yaml=None হলে default_loader() স্পষ্ট RuntimeError দেয়,
    # `yaml.load` attribute-access তার আগে চলে গিয়ে AttributeError না ছড়ায়।
    resolved = loader or default_loader()
    return yaml.load(path.read_text(encoding="utf-8"), Loader=resolved)  # noqa: S506 — Safe/BaseLoader only


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _is_part(job: dict[str, Any], prefix: str) -> bool:
    return str(job.get("uses", "")).startswith(LOCAL_CALL + prefix)


def called_files(umbrella: str, prefix: str) -> list[Path]:
    """umbrella যে `<prefix>*.yml` অংশগুলো ডাকে — umbrella-র job ক্রমে।"""
    jobs = load(WORKFLOWS / umbrella)["jobs"]
    return [WORKFLOWS / job["uses"][len(LOCAL_CALL):] for job in jobs.values() if _is_part(job, prefix)]


def workflow_files(umbrella: str, prefix: str) -> list[Path]:
    # বাংলা: bare stdlib env (pyyaml নেই) — umbrella-র `uses:` তালিকা পার্স করা যায় না, তাই
    # prefix-glob fallback (alphabetical)। text-only যাচাইগুলো (assertIn/assertNotIn) ক্রম-অসংবেদী,
    # আর yaml থাকলে সবসময় umbrella-job-ক্রমই থাকে (নিচের পথ অপরিবর্তিত)।
    if yaml is None:
        return [WORKFLOWS / umbrella, *sorted(WORKFLOWS.glob(f"{prefix}*.yml"))]
    return [WORKFLOWS / umbrella, *called_files(umbrella, prefix)]


def workflow_text(umbrella: str, prefix: str) -> str:
    """সব ফাইলের কাঁচা টেক্সট (umbrella আগে) — টেক্সট-ভিত্তিক wiring চেকের জন্য।"""
    return "\n".join(p.read_text(encoding="utf-8") for p in workflow_files(umbrella, prefix))


def _bare(expr: Any) -> str:
    text = str(expr).strip()
    found = _EXPR.fullmatch(text)
    return found[1] if found else text


def _top_level_or(expr: str) -> bool:
    """বন্ধনী/কোটের বাইরে `||` আছে কি না (তাহলে `A && B || C` = `(A && B) || C`)।"""
    depth, quote = 0, False
    for i, ch in enumerate(expr):
        if ch == "'":
            quote = not quote
        elif not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
        elif not quote and depth == 0 and expr.startswith("||", i):
            return True
    return False


_STATUS_FN = re.compile(r"\b(success|failure|always|cancelled)\(\)")


def _and_if(caller_if: str, child_if: Any) -> Any:
    """caller `if` AND child `if`, GitHub-এর implicit `success()` মেনে।

    * child-এ status function নেই → রানটাইমে `success() && X`; caller `!cancelled()` হলে success() ⇒
      !cancelled(), তাই child অপরিবর্তিত (না হলে `!cancelled()` জুড়লে implicit success() হারিয়ে যেত);
    * child `A && …` দিয়ে শুরু (top-level `||` নেই) → A && (A && B) ≡ A && B, অপরিবর্তিত;
    * নইলে স্পষ্ট `(A) && (B)`।
    """
    implicit = child_if is None or not _STATUS_FN.search(_bare(child_if))
    if implicit and caller_if.replace(" ", "") == "!cancelled()":
        return child_if
    if child_if is None:
        return f"({caller_if}) && success()"
    child = _bare(child_if)
    if implicit:
        return f"({caller_if}) && success() && ({child})"
    rest = child.strip()[len(caller_if):].lstrip() if child.strip().startswith(caller_if) else None
    if rest is not None and (not rest or (rest.startswith("&&") and not _top_level_or(child))):
        return child_if  # বাংলা: top-level `||` থাকলে precedence বদলায় — তখন নিচে স্পষ্ট AND
    return f"({caller_if}) && ({child})"


def _inline(caller: dict[str, Any], loader: Any) -> dict[str, Any]:
    sub = load(WORKFLOWS / caller["uses"][len(LOCAL_CALL):], loader)
    refs = {key: m[1] for key, value in (caller.get("with") or {}).items()
            if (m := _OUTPUT_REF.fullmatch(str(value).strip()))}
    caller_needs = _as_list(caller.get("needs"))
    caller_if = _bare(caller["if"]) if "if" in caller else None
    out: dict[str, Any] = {}
    for job_id, job in sub["jobs"].items():
        text = json.dumps(job, ensure_ascii=False)
        for key, expr in refs.items():
            text = re.sub(rf"\binputs\.{re.escape(key)}\b", expr, text)
        flat = json.loads(text)
        # বাংলা: অংশের root job সব caller needs পায়; গভীর job transitively পায় (ভেতরের `success()` শুধু অংশের
        # needs দেখে) — শুধু যে caller need-এর output সে পড়ে সেটা (flat রূপে output পড়তে needs লাগে)।
        root = not set(_as_list(flat.get("needs"))) & set(sub["jobs"])
        flat_text = json.dumps(flat, ensure_ascii=False)
        extra = [n for n in caller_needs if root or f"needs.{n}." in flat_text]
        if extra:
            flat["needs"] = extra + [n for n in _as_list(flat.get("needs")) if n not in extra]
        if caller_if is not None:
            merged = _and_if(caller_if, flat.get("if"))
            if merged is not None:
                flat["if"] = merged
        out[job_id] = flat
    return out


def effective_workflow(umbrella: str, prefix: str, loader: Any | None = None) -> dict[str, Any]:
    """umbrella-র top-level + সব job-এর কার্যকর flattened রূপ (`loader=yaml.BaseLoader` → সব scalar স্ট্রিং)।"""
    top = load(WORKFLOWS / umbrella, loader)
    jobs: dict[str, Any] = {}
    members: dict[str, list[str]] = {}  # caller id → অংশের job id-গুলো
    for job_id, job in top["jobs"].items():
        if _is_part(job, prefix):
            inlined = _inline(job, loader)
            clash = set(inlined) & (set(jobs) | set(top["jobs"]))
            assert not clash, f"duplicate job ids across files: {sorted(clash)}"
            jobs.update(inlined)
            members[job_id] = list(inlined)
        else:
            jobs[job_id] = job
    for job in jobs.values():  # বাংলা: caller-কে `needs` করা = তার সব job-কে needs (flat রূপে)
        needs = _as_list(job.get("needs"))
        if set(needs) & set(members):
            text = json.dumps({k: v for k, v in job.items() if k != "needs"})
            used = [c for c in members if f"needs.{c}." in text]
            assert not used, f"per-caller result/output reads are not modelled: {used}"
            job["needs"] = [m for n in needs for m in members.get(n, [n])]
    return {**top, "jobs": jobs}


def job_text(umbrella: str, prefix: str, job_id: str) -> str:
    """একটা job-এর কাঁচা YAML ব্লক (মন্তব্যসহ), যে ফাইলেই থাকুক।"""
    pattern = re.compile(rf"^  {re.escape(job_id)}:\s*$", re.MULTILINE)
    for path in workflow_files(umbrella, prefix):
        text = path.read_text(encoding="utf-8")
        found = pattern.search(text)
        if found:
            nxt = re.compile(r"^  [A-Za-z0-9_-]+:\s*$", re.MULTILINE).search(text, found.end())
            return text[found.start():nxt.start() if nxt else len(text)]
    raise KeyError(job_id)


# বাংলা: SupremeAI Unified CI/CD Pipeline — `_ci-*.yml` অংশ (গেট-গ্রাফ, CodeQL, landing umbrella-তেই)।
UNIFIED, UNIFIED_PREFIX = "unified-pipeline.yml", "_ci-"


def unified_workflow(loader: Any | None = None) -> dict[str, Any]:
    return effective_workflow(UNIFIED, UNIFIED_PREFIX, loader)


def unified_jobs() -> dict[str, Any]:
    return unified_workflow()["jobs"]


def unified_text() -> str:
    return workflow_text(UNIFIED, UNIFIED_PREFIX)


def unified_files() -> list[Path]:
    return workflow_files(UNIFIED, UNIFIED_PREFIX)


def unified_job_text(job_id: str) -> str:
    return job_text(UNIFIED, UNIFIED_PREFIX, job_id)
