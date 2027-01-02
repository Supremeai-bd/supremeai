"""বাংলা (#2034, P4): প্রমাণ-ভিত্তিক, শ্রেণিভেদে নমনীয় code budget — SSOT `rules.yml → code_budget_policy`।

আগে `new_code_budget_guard.py`-এ সব ফাইলের জন্য একই হার্ডকোড সংখ্যা (নতুন ফাইল 700L, monolith +50L)।
এখন:
  * শ্রেণি (source / test / ci / exempt) path থেকে — test suite cohesive রাখতে উঁচু বাজেট, eval/generated বাদ।
  * monolith growth আর স্থির নয়: `clamp(ceil(before × pct%), floor, cap)` — ফাইল যত বড়, ছোট edit-এর
    সহনশীলতা তত বেশি, কিন্তু cap-এর উপরে নয়।
  * সংখ্যাগুলো ৩০০ merged commit-এর মাপা বণ্টন থেকে (`calibrate_code_budgets.py` আবার মাপে)।
  * সীমা পার হলে PR লাল নয় — admin hold (landing decision `admin_reasons`); admin AI review পড়ে override।

PyYAML না থাকলে (trusted landing runner) `DEFAULTS` — যা rules.yml-এর হুবহু কপি (drift টেস্টে বাঁধা)।
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).resolve().parents[2] / ".github" / "constitution" / "rules.yml"

DEFAULTS: dict[str, Any] = {
    "monolith_threshold": 800,
    "categories": {
        "source": {"new_file": 800, "function": 200, "growth_pct": 10, "growth_floor": 50, "growth_cap": 150},
        "test": {"new_file": 1000, "function": 300, "growth_pct": 15, "growth_floor": 80, "growth_cap": 250},
        "ci": {"new_file": 1000, "function": 200, "growth_pct": 10, "growth_floor": 50, "growth_cap": 150},
    },
    "exempt_prefixes": ["src/evals/", "evals/", "tests/fixtures/", "tests/data/"],
    "test_markers": ["tests/", "/tests/", "/test_", ".test.", ".spec.", "conftest.py"],
    "ci_prefixes": ["ops/ci/", ".github/"],
}


def load_policy(path: Path | None = None) -> dict[str, Any]:
    """rules.yml-এর `code_budget_policy` DEFAULTS-এর উপর বসায়; পড়া না গেলে DEFAULTS (কখনো crash নয়)।"""
    policy = {**DEFAULTS, "categories": {k: dict(v) for k, v in DEFAULTS["categories"].items()}}
    try:
        import yaml  # noqa: PLC0415 — trusted landing runner-এ না-ও থাকতে পারে

        data = yaml.safe_load((path or RULES_PATH).read_text(encoding="utf-8")) or {}
    except (ImportError, OSError, ValueError, AttributeError):
        return policy
    block = data.get("code_budget_policy") or {}
    for key, value in block.items():
        if key == "categories" and isinstance(value, dict):
            for cat, limits in value.items():
                policy["categories"].setdefault(cat, {}).update(limits or {})
        elif key in DEFAULTS:
            policy[key] = value
    return policy


def categorize(path: str, policy: dict[str, Any]) -> str:
    """`exempt` | `test` | `ci` | `source` — প্রথম মিল জেতে (exempt সবার আগে)।"""
    clean = path.replace("\\", "/").lower()
    low = "/" + (clean[2:] if clean.startswith("./") else clean.lstrip("/"))  # `.github/` অক্ষত
    if any(low[1:].startswith(p) for p in policy["exempt_prefixes"]):
        return "exempt"
    if low[1:].startswith("tests/") or any(m in low for m in policy["test_markers"] if m != "tests/"):
        return "test"
    if any(low[1:].startswith(p) for p in policy["ci_prefixes"]):
        return "ci"
    return "source"


def growth_allowance(before: int, category: str, policy: dict[str, Any]) -> int:
    """monolith-এ net growth সহনশীলতা: clamp(ceil(before × pct%), floor, cap)।"""
    limits = policy["categories"][category]
    scaled = math.ceil(before * float(limits["growth_pct"]) / 100)
    return int(min(limits["growth_cap"], max(limits["growth_floor"], scaled)))


def new_file_problems(path: str, lines: int, longest: tuple[int, str], policy: dict[str, Any]) -> list[str]:
    category = categorize(path, policy)
    if category == "exempt":
        return []
    limits = policy["categories"][category]
    problems = []
    if lines > limits["new_file"]:
        problems.append(
            f"NEW_FILE_TOO_LARGE: '{path}' is {lines} lines (max {limits['new_file']} for {category}). "
            f"Split it into cohesive modules, or reuse an existing helper instead of starting a new monolith."
        )
    span, name = longest
    if span > limits["function"]:
        problems.append(
            f"NEW_FUNCTION_TOO_LONG: '{path}' {name}() is {span} lines "
            f"(max {limits['function']} for {category}). Extract helpers."
        )
    return problems


def monolith_problem(path: str, before: int, after: int, policy: dict[str, Any],
                     declared: tuple[int, str] | None = None) -> str | None:
    """≥threshold ফাইলের net growth allowance ছাড়ালে বার্তা; ঘোষিত ceiling (DECLARED_GROWTH) মানা হয়।"""
    category = categorize(path, policy)
    if category == "exempt" or before < int(policy["monolith_threshold"]):
        return None
    ceiling = before + growth_allowance(before, category, policy)
    if declared:
        ceiling = max(ceiling, declared[0])
    if after <= ceiling:
        return None
    hint = "Shrink-only: extract a helper and import it."
    if declared:
        hint = (f"A declared growth ceiling of {declared[0]} already exists for this file; "
                f"raise it only with a documented reason, or extract.")
    return (f"MONOLITH_GREW: '{path}' {before} -> {after} lines "
            f"(+{after - before}, allowance {ceiling - before} for {category}). {hint}")
