"""বাংলা (#2034, P4): trusted landing decision-এর code budget বিচার — overage = admin hold, লাল নয়।

`new_code_budget_guard.py` PR-এর নিজের checkout-এ চলে (PR code), তাই সেটার রায়ে merge-কর্তৃত্ব দেওয়া
যায় না। এখানে trusted base-এর কোড GitHub API-র প্রমাণ (PR files: status/additions/deletions + head
content) থেকে একই SSOT নীতি (`code_budget_policy`) আবার মাপে। ফল `tiny_brain_pr_guard.admin_reasons`-এ
যোগ হয় → `OWNER_REVIEW` → CI + AI review-এর পরে `hold:owner-review` (#2047 flow) → admin AI review পড়ে
Approve দিলে (override) merge। প্রমাণ পড়া না গেলে সেই ফাইল admin hold-এ (নীরব পাস নয়, BLOCK-ও নয়)।

API খরচ কম: নতুন .py ফাইল ফাংশন-সীমার চেয়ে লম্বা হলে, বা বিদ্যমান ফাইলের net growth শ্রেণির
সর্বনিম্ন allowance (floor) ছাড়ালে তবেই head content পড়া হয় — বাকিগুলো additions/deletions-এই নিষ্পত্তি।
"""
from __future__ import annotations

import base64
from typing import Any, Callable
from urllib.parse import quote

try:
    from code_budget_policy import categorize, load_policy, monolith_problem, new_file_problems
    from code_diff_scope import DECLARED_GROWTH, is_tracked_path, line_count, longest_function_lines
except ImportError:
    from scripts.ci.code_budget_policy import categorize, load_policy, monolith_problem, new_file_problems
    from scripts.ci.code_diff_scope import DECLARED_GROWTH, is_tracked_path, line_count, longest_function_lines

Api = Callable[[str], Any]
REASON = "code_budget"
EVIDENCE_UNAVAILABLE = f"{REASON}_evidence_unavailable"


def _head_text(repo: str, path: str, head_sha: str, api: Api) -> str | None:
    try:
        blob = api(f"repos/{repo}/contents/{quote(path)}?ref={head_sha}")
    except Exception:  # noqa: BLE001 — যেকোনো transport ব্যর্থতা = প্রমাণ নেই (admin hold), crash নয়
        return None
    if not isinstance(blob, dict) or blob.get("encoding") != "base64":
        return None
    try:
        content = blob.get("content")
        if not isinstance(content, str):
            return None
        # বাংলা: malformed base64 বা invalid UTF-8-কে আংশিক/প্রতিস্থাপিত কোড ধরে PASS করা যাবে না।
        return base64.b64decode(content, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _file_problems(item: dict, repo: str, head_sha: str, api: Api, policy: dict[str, Any]) -> list[str]:
    path = str(item["filename"])
    status = item.get("status")
    if not is_tracked_path(path):  # বাংলা: removed ফাইলের net ≤ 0 — নিচে floor-এই নিষ্পত্তি
        return []
    category = categorize(path, policy)
    if category == "exempt":
        return []
    limits = policy["categories"][category]
    adds, dels = int(item.get("additions") or 0), int(item.get("deletions") or 0)
    if status == "added":
        if not (path.endswith(".py") and adds > limits["function"]):
            return new_file_problems(path, adds, (0, ""), policy)
        text = _head_text(repo, path, head_sha, api)
        if text is None:
            return [EVIDENCE_UNAVAILABLE]
        return new_file_problems(path, line_count(text), longest_function_lines(text, ".py"), policy)
    net = adds - dels
    if net <= limits["growth_floor"]:
        return []  # বাংলা: allowance কখনো floor-এর নিচে নয় — content না পড়েই নিষ্পত্তি
    text = _head_text(repo, path, head_sha, api)
    if text is None:
        return [EVIDENCE_UNAVAILABLE]
    after = line_count(text)
    problem = monolith_problem(path, after - net, after, policy, DECLARED_GROWTH.get(path))
    return [problem] if problem else []


def budget_reasons(files: list[dict], *, repo: str, head_sha: str, api: Api,
                   policy: dict[str, Any] | None = None) -> list[str]:
    """admin_reasons-এর জন্য `path: code_budget — <problem>`; ফাঁকা = বাজেটের মধ্যে।"""
    policy = policy or load_policy()
    reasons: list[str] = []
    for item in files:
        for problem in _file_problems(item, repo, head_sha, api, policy):
            reasons.append(f"{item['filename']}: {REASON} — {problem}")
    return reasons
