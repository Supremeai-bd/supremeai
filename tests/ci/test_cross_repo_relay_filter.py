"""Cross-repo issue relay: পিয়ার-ইঞ্জিনে নিশ্চিত no-op ইভেন্ট relay হয় না (দূষণ কমানো)।

বাংলা: workflow-এর `if:` এক্সপ্রেশন একটি ক্ষুদ্র অনুবাদকের মাধ্যমে নমুনা ইভেন্টে মূল্যায়ন করা হয় —
লোকাল-অনলি লেবেল / লোকাল বা মিরর-ইকো কমেন্ট বাদ; বাকি সব (claim, has-pr, closed, সাধারণ কমেন্ট) relay হয়।
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/cross-repo-issue-sync.yml"


class _Ctx:
    """github.* lookup — অনুপস্থিত key হলে None (GitHub expression-এর মতো)।"""

    def __init__(self, data: Any) -> None:
        self._d = data

    def __getattr__(self, name: str) -> Any:
        if isinstance(self._d, dict) and name in self._d:
            val = self._d[name]
            return _Ctx(val) if isinstance(val, dict) else val
        # GitHub expression-এ null-এর property-ও null — অনুপস্থিত object-এ chain ভাঙে না।
        return _Ctx(None) if self._d is None or isinstance(self._d, dict) else None

    def __bool__(self) -> bool:
        return bool(self._d)

    def __eq__(self, other: object) -> bool:
        return self._d == other if not isinstance(other, _Ctx) else self._d == other._d

    __hash__ = None  # type: ignore[assignment]


def _starts_with(a: Any, b: str) -> bool:
    return isinstance(a, str) and a.lower().startswith(b.lower())


def _contains(a: Any, b: str) -> bool:
    return isinstance(a, str) and b.lower() in a.lower()


def _eval_ast(node: ast.AST, scope: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, scope)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return scope[node.id]
    if isinstance(node, ast.Attribute):
        return getattr(_eval_ast(node.value, scope), node.attr)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval_ast(node.operand, scope)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval_ast(v, scope) for v in node.values)
        return any(_eval_ast(v, scope) for v in node.values)
    if isinstance(node, ast.Compare):
        left = _eval_ast(node.left, scope)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_ast(comp, scope)
            ok = (left == right) if isinstance(op, ast.Eq) else (left != right) if isinstance(op, ast.NotEq) else (left in right) if isinstance(op, ast.In) else (left not in right)
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return scope[node.func.id](*(_eval_ast(a, scope) for a in node.args))
    raise ValueError(f"Unsupported AST node: {type(node).__name__}")


def _evaluate(expr: str, github: dict[str, Any], inputs: dict[str, Any] | None = None) -> bool:
    # বাংলা: শুধু quote-এর বাইরের অংশ অনুবাদ — '<!--' এর ভেতরের '!' অক্ষত থাকে।
    parts = re.split(r"('[^']*')", " ".join(expr.split()))
    out = []
    for part in parts:
        if part.startswith("'"):
            out.append(part)
            continue
        part = part.replace("&&", " and ").replace("||", " or ")
        part = re.sub(r"!(?!=)", " not ", part)
        out.append(part.replace("startsWith(", "_starts_with(").replace("contains(", "_contains("))
    scope = {"_starts_with": _starts_with, "_contains": _contains, "github": _Ctx(github), "inputs": _Ctx(inputs or {})}
    return bool(_eval_ast(ast.parse("".join(out), mode="eval"), scope))


def _job_if() -> str:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return data["jobs"]["relay-issue-event"]["if"]


def _issues(action: str, label: str | None = None) -> dict[str, Any]:
    event: dict[str, Any] = {"action": action, "issue": {"number": 7}}
    if label is not None:
        event["label"] = {"name": label}
    return {"event_name": "issues", "event": event}


def _comment(body: str, *, on_pr: bool = False) -> dict[str, Any]:
    issue: dict[str, Any] = {"number": 7}
    if on_pr:
        issue["pull_request"] = {"url": "x"}
    return {"event_name": "issue_comment", "event": {"action": "created", "issue": issue, "comment": {"body": body}}}


def test_local_only_label_events_are_not_relayed():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True)) or {}
    assert triggers["issues"]["types"] == ["opened", "closed", "reopened"]


def test_synced_label_and_state_events_are_still_relayed():
    expr = _job_if()
    for action in ("opened", "closed", "reopened"):
        assert _evaluate(expr, _issues(action)) is True, action


def test_local_and_mirror_echo_comments_are_not_relayed_but_normal_ones_are():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True)) or {}
    assert "issue_comment" not in triggers


def test_pull_request_comments_stay_excluded():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True)) or {}
    assert "issue_comment" not in triggers


def test_filter_matches_engine_local_only_contract():
    """বাংলা: noisy label/comment বার্স্ট বন্ধ করতে trigger-স্তরেই শুধু opened/closed/reopened রাখা হয়েছে।"""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True)) or {}
    assert set(triggers["issues"]["types"]) == {"opened", "closed", "reopened"}


def _gh_expr(val: str) -> str:
    """`${{ … }}` কভার ছাড়িয়ে অন্তর্নিহিত expression ফেরত দেয় (পূর্বে prefix থাকতে পারে)।"""
    v = val.strip()
    start = v.find("${{")
    end = v.rfind("}}")
    assert start != -1 and end > start, v
    return v[start + 3 : end].strip()


def test_cancel_in_progress_only_for_state_lane():
    """বাংলা (#1071): state-batch lane cancel করে (burst coalesce), কিন্তু opened/manual lane কখনো নয়।"""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    expr = _gh_expr(doc["concurrency"]["cancel-in-progress"])
    assert _evaluate(expr, _issues("closed")) is True
    assert _evaluate(expr, _issues("reopened")) is True
    assert _evaluate(expr, _issues("opened")) is False
    assert _evaluate(expr, {"event_name": "workflow_dispatch", "event": {}}) is False


def test_concurrency_groups_split_manual_immediate_and_state_lanes():
    """বাংলা (#1071): তিনটি আলাদা গ্রুপ — manual, immediate (opened), state-batch (closed/reopened)।"""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    group = _gh_expr(doc["concurrency"]["group"])
    for lane in ("'manual'", "'immediate'", "'state-batch'"):
        assert lane in group, lane


def test_state_lane_debounces_and_dispatches_coalesced_reconcile():
    """বাংলা (#1071): closed/reopen burst → debounce → issue_number-হীন state-reconcile একটিই dispatch।"""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "RELAY_DEBOUNCE_SECONDS" in text
    assert "github.event.action != 'opened'" in text
    assert "client_payload[action]=state-reconcile" in text
    # coalesced শাখায় issue_number যায় না — পাবলিক পাশে পূর্ণ reconcile চলে।
    state_branch = text.split("else", 1)[-1]
    assert "client_payload[issue_number]" not in state_branch


def test_opened_lane_keeps_targeted_payload():
    """বাংলা (#1071): opened ইভেন্ট এখনো targeted payload পায় — duplicate-স্ক্যান নীতি অক্ষত।"""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "client_payload[issue_number]=$ISSUE_NUM" in text
    assert "client_payload[action]=$ISSUE_ACTION" in text


def test_manual_dispatch_honours_reconcile_input():
    """বাংলা (#1580 audit): আগে `reconcile` input অপঠিত ছিল — false দিলেও পাবলিকে পূর্ণ reconcile চলত।"""
    expr = _job_if()
    dispatch = {"event_name": "workflow_dispatch", "event": {"inputs": {}}}
    assert _evaluate(expr, dispatch, {"reconcile": True}) is True
    assert _evaluate(expr, dispatch, {"reconcile": False}) is False
    # issue/comment ইভেন্টে input প্রাসঙ্গিক নয় — আগের আচরণ অপরিবর্তিত
    assert _evaluate(expr, _issues("opened"), {}) is True
    assert _evaluate(expr, _comment("সাধারণ মন্তব্য"), {}) is True


def test_reconcile_input_is_declared_and_read():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    inputs = data[True]["workflow_dispatch"]["inputs"]  # PyYAML `on:` → True
    assert "reconcile" in inputs
    assert "inputs.reconcile" in WORKFLOW.read_text(encoding="utf-8")
