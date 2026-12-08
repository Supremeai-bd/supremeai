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
    expr = _job_if()
    for label in ("cross-repo-mirror", "possible-duplicate", "queue:rank-2", "hold:needs-fix"):
        for action in ("labeled", "unlabeled"):
            assert _evaluate(expr, _issues(action, label)) is False, (action, label)


def test_synced_label_and_state_events_are_still_relayed():
    expr = _job_if()
    for label in ("status:claimed", "status:unclaimed", "has-pr", "bridge:queued", "P1-high", "area:ci"):
        for action in ("labeled", "unlabeled"):
            assert _evaluate(expr, _issues(action, label)) is True, (action, label)
    for action in ("opened", "edited", "closed", "reopened", "assigned", "unassigned"):
        assert _evaluate(expr, _issues(action)) is True, action


def test_local_and_mirror_echo_comments_are_not_relayed_but_normal_ones_are():
    expr = _job_if()
    assert _evaluate(expr, _comment("<!-- cross-repo-local -->\n⚠️ সম্ভাব্য ডুপ্লিকেট")) is False
    assert _evaluate(expr, _comment("<!-- cross-repo-comment:src=Supremeai-bd/supremeai-public#5/c9 -->\nhi")) is False
    assert _evaluate(expr, _comment("<!-- atomic-claim:issue=7,agent=a -->\nClaimed")) is True
    assert _evaluate(expr, _comment("সাধারণ মন্তব্য")) is True


def test_pull_request_comments_stay_excluded():
    assert _evaluate(_job_if(), _comment("সাধারণ মন্তব্য", on_pr=True)) is False


def test_filter_matches_engine_local_only_contract():
    """বাংলা: ইঞ্জিনের LOCAL_ONLY_LABELS / prefix ও কমেন্ট মার্কারের সঙ্গে সামঞ্জস্য (supremeai-public sync engine)।"""
    expr = _job_if()
    for token in ("'cross-repo-mirror'", "'possible-duplicate'", "'queue:'", "'hold:'",
                  "'<!-- cross-repo-local -->'", "'<!-- cross-repo-comment:src='"):
        assert token in expr, token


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
