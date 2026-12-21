"""code_diff_scope.py — which code files did this change touch?

বাংলা (কেন আলাদা):
  `new_code_budget_guard.py` ৩০০-লাইন সীমা ছাড়িয়ে যাচ্ছিল — অর্থাৎ যে গার্ডটা
  bloat ধরতে এসেছে, সে নিজেই bloat হয়ে দাঁড়াচ্ছিল। তাই "কোন ফাইল বদলেছে"
  বের করার দায়িত্বটা (git diff + untracked + scope/exclusion) এখানে সরানো হলো।
  guard-টা শুধু নীতি (সীমা) আর রিপোর্টিং রাখে।
"""

from __future__ import annotations

import ast
import os
import subprocess  # nosec B404 - static git argv only
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

#: generated / historical / vendored — ratchet-এর বাইরে, কারণ এগুলো হাতে লেখা নয়
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}

EXCLUDED_PREFIXES = (
    "apps/core/alembic_migrations/",
    "public-mirror/",
    "docs/generated/",
    "node_modules/",
    "dist/",
    "build/",
)
EXCLUDED_SUFFIX_MARKERS = (".min.js", ".min.css", "_pb2.py", "_generated.py", ".d.ts")

#: monolith-এ **ঘোষিত** বৃদ্ধি — (path, নতুন সীমা, কারণ)।
#:
#: কেন দরকার: একটা hard cap যেটা আপসহীন, সেটা লঙ্ঘন করতে শেখায় (bypass বা
#: noqa-জাতীয় ফাঁক)। তাই বৈধ feature-এর জন্য একটা ঘোষিত দরজা রাখা হলো —
#: কিন্তু ঘোষণাটাই review-এ দৃশ্যমান, আর সীমা সংখ্যাটা একটা ratchet (নিচে নামানো
#: যায়, উপরে নয়)। কারণ ছাড়া এখানে কিছু যোগ করা যায় না — ফাঁকা কারণ হলে
#: self-test fail করে।
#:
#: নিয়ম: **ঐ PR-এ একই ফাইল shrink করার চেষ্টা করা হয়নি** — অর্থাৎ extraction
#: প্রথম চেষ্টা। এখানে ওঠা মানে "এই কাজটা এই ফাইলের দায়িত্ব, আর ভাঙলে বেশি
#: ঝুঁকি"। ভবিষ্যতে ফাইল ছোট হলে সীমাটাও নামাতে হবে (stale check)।
DECLARED_GROWTH: dict[str, tuple[int, str]] = {
    "ops/ci/architecture_gap_guardian.py": (
        2139,
        (
            "Cycle detection (Batch 2) is a real feature of this tool, not sprawl: "
            "the SCC algorithm moved to import_cycles.py (123 lines removed here) and "
            "the remaining +60 is delegation + baseline policy + --check wiring. "
            "Splitting the guardian further is Batch 5 work with its own risk review. "
            "#1969 cycle-fix then raised the ceiling 2103 -> 2139 (+36): TYPE_CHECKING "
            "edge kind and the stdlib-alias guard (resolve_module) are audit logic "
            "that has to sit beside the extractor they change."
        ),
    ),
}


def git(*args: str, root: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    """Run a read-only git command. `root` is injectable so the behaviour above
    can be tested in a throwaway repo instead of against the live checkout."""
    return subprocess.run(  # nosec B603 B607 - static argv, no shell; `git` resolved from PATH like every CI git helper
        ["git", *args], cwd=str(root), capture_output=True, text=True, check=False
    )


def default_base_ref() -> str:
    base = os.environ.get("GITHUB_BASE_REF", "").strip()
    return f"origin/{base}" if base else "origin/main"


def _norm(path: str) -> str:
    # বাংলা (P4): আগে `lstrip("./")` — অক্ষর-সেট strip, তাই `.github/x.py` → `github/x.py` হয়ে ফাইল
    # খুঁজে পেত না (0 লাইন = নীরব পাস)। এখন শুধু সামনের `./` উপসর্গ বাদ।
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def is_tracked_path(path: str) -> bool:
    low = path.lower()
    if any(low.startswith(p) for p in EXCLUDED_PREFIXES):
        return False
    if any(low.endswith(s) for s in EXCLUDED_SUFFIX_MARKERS):
        return False
    return Path(low).suffix in CODE_SUFFIXES


def line_count(text: str) -> int:
    return len(text.splitlines())


def longest_function_lines(text: str, suffix: str) -> tuple[int, str]:
    """নতুন ফাইলে সবচেয়ে বড় função-এর (লাইন, নাম)। Python-এ AST, বাকিতে regex-free.

    TS/JS-এ নির্ভরযোগ্য ব্লক-সীমা বের করতে full parser লাগে, যা এই গার্ডের
    আওতার বাইরে (কোনো নতুন dependency নয়)। তাই বাকি ভাষায় এই চেক **skip** —
    silently pass নয়, `--json`/আউটপুটে স্পষ্টভাবে skipped দেখায়।
    """
    if suffix != ".py":
        return (0, "")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return (0, "")
    worst = (0, "")
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            span = (node.end_lineno or node.lineno) - node.lineno + 1
            if span > worst[0]:
                worst = (span, node.name)
    return worst


def _read_at(rev: str, path: str, root: Path = REPO_ROOT) -> str | None:
    res = git("show", f"{rev}:{path}", root=root)
    return res.stdout if res.returncode == 0 else None


def collect(
    base_ref: str, root: Path = REPO_ROOT
) -> tuple[list[str], list[str], dict[str, int], dict[str, int]]:
    """Return (added, modified, base_sizes, head_sizes) for code files in scope."""
    added: list[str] = []
    modified: list[str] = []
    base_sizes: dict[str, int] = {}
    head_sizes: dict[str, int] = {}

    # `...` (merge-base) form: a PR branch that merged main does not look like it
    # touched every file main changed.
    res = git("diff", "--name-status", f"{base_ref}...HEAD", root=root)
    if res.returncode != 0:
        res = git("diff", "--name-status", base_ref, root=root)
    if res.returncode != 0:
        raise RuntimeError(f"cannot diff against {base_ref}: {res.stderr.strip()}")

    seen: set[str] = set()
    for raw in res.stdout.splitlines():
        parts = raw.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0], parts[-1]
        path = _norm(path)
        seen.add(path)
        if not is_tracked_path(path):
            continue
        if status.startswith(("A", "M")):
            target = root / path
            try:
                head_text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
            except OSError as exc:
                raise RuntimeError(f"cannot read head evidence for {path}: {exc}") from exc
            if head_text is None:
                raise RuntimeError(f"missing head evidence for {path}")
        if status.startswith("A"):
            added.append(path)
            head_sizes[path] = line_count(head_text)
        elif status.startswith("M"):
            base_text = _read_at(base_ref, path, root=root)
            if base_text is None:
                raise RuntimeError(f"missing base evidence for {path} at {base_ref}")
            modified.append(path)
            base_sizes[path] = line_count(base_text)
            head_sizes[path] = line_count(head_text)

    # Untracked files are brand-new code that is not committed yet. CI never
    # sees them (it checks out the commit), but a local/agent run must not be
    # fooled into reporting PASS while a 400-line file sits on disk unwritten
    # to git — that is precisely the "10 lines of work, 100 lines of code"
    # moment this guard exists to catch.
    res_untracked = git("ls-files", "--others", "--exclude-standard", root=root)
    if res_untracked.returncode == 0:
        for raw in res_untracked.stdout.splitlines():
            path = _norm(raw.strip())
            if not path or path in seen or not is_tracked_path(path):
                continue
            target = root / path
            if target.is_file():
                added.append(path)
                head_sizes[path] = line_count(target.read_text(encoding="utf-8", errors="replace"))
    return added, modified, base_sizes, head_sizes


