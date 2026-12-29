"""# বাংলা মন্তব্য (অডিট ২০২৬-১২-৩০, round-2): ratchet/guard টেস্টগুলোর ROOTS
tuple স্ক্যান-করা পথ আসলেই আছে কি না — সব test-ফাইলে AST-স্তরে সাধারণীকৃত
liveness যাচাই। #2567-মতো reorg-এর পর দুটি গার্ড নীরবে মেহে গিয়েছিল
(vacuous green); এই মেটা-গার্ড এখন সে-শ্রেণির মৃত্যু আটকাবে — কোনো
ratchet টেস্ট ROOTS-এ অস্তিত্বহীন পথ রাখলেই লাল।
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# বাংলা: অনুমোদিত অস্তিত্বহীন ROOTS — সচেতন নির্বাচন, কারণসহ (খালি রাখা ভুল নয়):
#   "core": apps/core-এর পুরনো নাম — test_no_new_handrolled_retry-এর লিগ্যাসি স্ট্রিং
#   রেফারেন্স, স্ক্যান-নয় (শুধু docstring/কমেন্টে উল্লেখ থাকতে পারে)।
ALLOWLIST: dict[str, str] = {
    "core": "legacy string reference in comments/docstrings, not a scan root",
}


def _roots_tuples(py_file: Path) -> list[tuple[str, tuple[str, ...]]]:
    """test-ফাইলের module-level `ROOTS = ("a", "b")` string-tuple গুলো বের করা।"""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return []
    found: list[tuple[str, tuple[str, ...]]] = []
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "ROOTS" for t in node.targets)
            and isinstance(node.value, ast.Tuple)
        ):
            vals = tuple(
                e.value for e in node.value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            )
            if vals:
                found.append((py_file.as_posix(), vals))
    return found


def test_every_ratchet_roots_dir_exists() -> None:
    offenders: list[str] = []
    checked = 0
    for py in list(REPO_ROOT.rglob("test_*.py")):
        s = str(py)
        if "node_modules" in s or "public-mirror" in s or ".venv" in s:
            continue
        for fname, roots in _roots_tuples(py):
            checked += 1
            for r in roots:
                if not (REPO_ROOT / r).is_dir() and r not in ALLOWLIST:
                    offenders.append(f"{fname}: ROOTS-এ মৃত পথ {r!r}")
    assert checked > 0, "কোনো ROOTS-tuple পাওয়াই যায়নি — স্ক্যানার নিজেই মৃত হয়েছে"
    assert not offenders, "ratchet ROOTS মৃত পথ স্ক্যান করছে (vacuous green):\n" + "\n".join(offenders)
