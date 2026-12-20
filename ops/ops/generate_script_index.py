#!/usr/bin/env python3
"""Script Index Generator (SIL-0d) — scripts/ops/_INDEX.md is ALWAYS derived, never hand-maintained.

WHY THIS EXISTS (user problem): "there is many script but all of them aren't
intelligent enough... if we change something in codebase script don't track
them."  The old _INDEX.md was a hand-curated list that rotted: it referenced
deleted scripts (context_snapshot.py, check_env_health.py, migrate.py,
find_dead_code.py at root, ...) and missed ~230 real ones.  This generator
DISCOVERS the live inventory on every run, so a new/renamed/deleted script is
reflected the next time the index is regenerated (and `--check` fails CI when
somebody forgets).

What it does
    1. Discovers every git-TRACKED script under scripts/ (SCAN_ROOT — the
       full tree, fixed by #1812 which caught ops-only discovery; tracked-only
       per the 2026-10-31 phantom-row cure) via the shared auto_discovery
       lib: *.py through discover_py_files (git-aware), plus
       *.sh / *.mjs / *.js / *.dart through discover_files. Untracked
       working-tree strays are structurally excluded so an index regenerated
       on one machine can never reference files absent from the repo.
    2. Extracts a one-line purpose per script WITHOUT importing anything:
       module docstring first line (AST) -> argparse description (AST) ->
       leading comment block (shell/js/dart).  Files with nothing get an
       explicit "(no docstring ...)" marker so the gap is visible, not silent.
    3. Groups by top-level subdirectory (scripts/agents, scripts/ci, ...) and
       emits one Markdown table per group.
    4. Preserves hand-curated knowledge: any section wrapped in
       ``<!-- hand:Name --> ... <!-- /hand:Name -->`` in the target file is
       carried over verbatim.  Hand sections that reference files which no
       longer exist produce a loud warning (stdout) but are never edited.
    5. Writes scripts/ops/_INDEX.md (or --output).  --check regenerates in
       memory and exits 1 when the file on disk is stale -- wired into CI via
       scripts/ci/deploy_preflight_guard.py --step1-syntax (#1630) and the
       scripts/ci/run_all_guards.py roster.

Design rules
    - stdlib only; no subprocess, no git calls of its own (discovery may use
      `git ls-files` through the shared lib), no imports of scanned files.
    - never crashes on unparseable files; bad files are reported in-band.
    - zero-byte files (empty __init__.py and friends) are skipped and counted.

USAGE
    python3 scripts/ops/generate_script_index.py            # regenerate _INDEX.md
    python3 scripts/ops/generate_script_index.py --check    # CI gate, exit 1 if stale
    python3 scripts/ops/generate_script_index.py --output /tmp/idx.md
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
# Anchor on scripts/ (parent), not scripts/ops/ (own dir): `lib` is the
# canonical scripts/lib. Anchoring on scripts/ops made this file depend on a
# duplicate scripts/ops/lib tree, which is exactly the mirror class the
# mirror-drift guard exists to delete.
sys.path.insert(0, str(SCRIPTS_DIR.parent))  # so `lib.auto_discovery` resolves from any cwd

# #1812 ROOT CAUSE: discovery used to pass base=SCRIPTS_DIR (= scripts/ops, the
# generator's own directory) so "every script under scripts/" was a false claim
# — scripts/{agents,bridge,ci,knowledge,tower} and the root validate_schemas.py
# were invisible to the index (live repro 2026-10-28: 265 rows, zero hits for
# security_gate.py / continuous_agent_loop.py despite 20+ live CI guards), and
# the #1630 freshness gate kept passing because it checks staleness, not
# coverage. SCAN_ROOT decouples the scan base (scripts/) from the import/output
# anchor (SCRIPTS_DIR stays for the lib.auto_discovery import, DEFAULT_OUTPUT
# and ops-relative hand-ref resolution). With this fix the generated rows are
# truly relative to scripts/ — the header's "Paths are relative to `scripts/`"
# line becomes true instead of aspirational.
SCAN_ROOT = SCRIPTS_DIR.parent

try:
    from lib.auto_discovery import (  # type: ignore
        discover_files,
        discover_py_files,
        get_layout,
        require,
    )
except ImportError as exc:  # pragma: no cover - only when repo layout is broken
    sys.stderr.write(
        f"generate_script_index: cannot import scripts/lib/auto_discovery.py ({exc}).\n"
        "Run this script from a full checkout (scripts/lib must exist).\n"
    )
    raise SystemExit(2)

REPO_ROOT = get_layout().root
DEFAULT_OUTPUT = SCRIPTS_DIR / "_INDEX.md"
NO_DOCSTRING_MARK = "(no docstring — add one)"
PURPOSE_MAX_LEN = 160
HAND_BLOCK_RE = re.compile(r"<!--\s*hand:(.+?)\s*-->\n(.*?)<!--\s*/hand:\1\s*-->", re.DOTALL)
BACKTICK_REF_RE = re.compile(r"`([\w][\w/\.\-]*\.(?:py|sh|mjs|js|dart|md|yml|yaml|json))`")
TIMESTAMP_RE = re.compile(r"^> Last generated: .*? UTC ·", re.MULTILINE)

PY_EXTS = {".py"}
NONPY_PATTERNS = ("*.sh", "*.mjs", "*.js", "*.dart")


# --------------------------------------------------------------------------- #
# Purpose extraction (AST / comment based — never imports the scanned file)
# --------------------------------------------------------------------------- #

_DECORATIVE_RE = re.compile(r"^[=\-_*~#╔═╦─══\s|+<>·.]+$")
_FILENAME_RE = re.compile(r"^[\w/\.\-]+\.(?:py|sh|mjs|js|dart)$", re.IGNORECASE)


def _is_noise(line: str) -> bool:
    """Banner rules, box-drawing filler or a bare filename — useless as a purpose."""
    s = line.strip()
    return (not s) or _DECORATIVE_RE.match(s) is not None or _FILENAME_RE.match(s) is not None


def _first_useful_line(text: str) -> str:
    """First line that actually says something (skips banners / bare filenames)."""
    for raw in str(text).splitlines():
        line = " ".join(raw.split())
        if _is_noise(line):
            continue
        return line
    return ""


def _clean(text: str) -> str:
    """One flat, table-safe line."""
    line = " ".join(str(text).split())
    if len(line) > PURPOSE_MAX_LEN:
        line = line[: PURPOSE_MAX_LEN - 1].rstrip() + "…"
    return line.replace("|", "/").strip()


def _argparse_description(tree: ast.AST) -> Optional[str]:
    """Trivially extractable argparse description: ArgumentParser(description='...')."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "ArgumentParser":
            continue
        for kw in node.keywords:
            if kw.arg == "description" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
    return None


def purpose_for_py(path: Path) -> Tuple[str, str]:
    """(purpose_line, source_tag) for a python file; never raises."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError as exc:
        return f"(unparseable — syntax error: {exc.msg})", "error"
    except OSError as exc:
        return f"(unreadable: {exc})", "error"

    doc = ast.get_docstring(tree)
    if doc:
        first = _clean(_first_useful_line(doc))
        if first:
            return first, "docstring"

    desc = _argparse_description(tree)
    if desc:
        first = _clean(desc)
        if first:
            return first, "argparse"

    return NO_DOCSTRING_MARK, "missing"


def purpose_for_comment_file(path: Path) -> Tuple[str, str]:
    """Purpose from the leading comment block of .sh/.mjs/.js/.dart files."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:40]
    except OSError as exc:
        return f"(unreadable: {exc})", "error"

    ext = path.suffix
    collected: List[str] = []
    in_block = False
    for raw in lines:
        s = raw.strip()
        if ext == ".sh":
            if s.startswith("#!"):
                continue
            if s.startswith("#"):
                collected.append(s.lstrip("#").strip())
                continue
            if s:
                break  # comment run ended
        elif ext == ".dart":
            if s.startswith("///") or s.startswith("//"):
                collected.append(s.lstrip("/").strip())
                continue
            if s.startswith("/*"):
                in_block = True
                continue
            if in_block:
                if s.endswith("*/"):
                    in_block = False
                continue
            if s:
                break
        else:  # .js / .mjs
            if s.startswith("//"):
                collected.append(s.lstrip("/").strip())
                continue
            if s.startswith("/*"):
                in_block = True
                continue
            if in_block:
                if s.endswith("*/"):
                    in_block = False
                    continue
                collected.append(s.strip("*/").strip())
                continue
            if s:
                break

    for cand in collected:
        if _is_noise(cand):
            continue
        cleaned = _clean(cand)
        if cleaned:
            return cleaned, "comment"
    return NO_DOCSTRING_MARK, "missing"


# --------------------------------------------------------------------------- #
# Discovery + grouping
# --------------------------------------------------------------------------- #


def discover_scripts() -> Tuple[List[Tuple[Path, str]], int]:
    """[(absolute_path, scripts_relative_posix_path)], plus empty-file count."""
    # #1812: scan the WHOLE scripts/ tree (SCAN_ROOT), not just scripts/ops.
    # Phantom-row cure (2026-10-31 live defect): discovery MUST be tracked-only.
    # The old untracked-inclusive scan let a stray working-tree script on the
    # regenerating machine (ops/download_all_pr_diffs.py — never in git
    # history) enter the committed index, so every clean checkout read the
    # index as stale and the #1630 gate went red on main. The index describes
    # REPO content, never a machine's untracked strays.
    py_files = discover_py_files(base=SCAN_ROOT, env="", tracked_only=True)
    other_files = discover_files(SCAN_ROOT, NONPY_PATTERNS, tracked_only=True)

    entries: List[Tuple[Path, str]] = []
    skipped_empty = 0
    seen: set = set()
    for p in sorted(set(py_files) | set(other_files)):
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        try:
            if p.stat().st_size == 0:
                skipped_empty += 1
                continue
        except OSError:
            continue
        rel = p.relative_to(SCAN_ROOT).as_posix()
        entries.append((p, rel))
    return entries, skipped_empty


def group_of(rel_path: str) -> str:
    return rel_path.split("/", 1)[0] if "/" in rel_path else "(root)"


# --------------------------------------------------------------------------- #
# Markdown composition
# --------------------------------------------------------------------------- #


def compose_markdown(
    entries: List[Tuple[Path, str]], skipped_empty: int, hand_blocks: List[Tuple[str, str]]
) -> Tuple[str, List[Dict[str, str]]]:
    rows_by_group: Dict[str, List[Tuple[str, str]]] = {}
    stats = {"py": 0, "sh": 0, "js": 0, "other": 0, "missing_docstring": 0}
    notes: List[Dict[str, str]] = []

    for path, rel in entries:
        if path.suffix == ".py":
            purpose, source = purpose_for_py(path)
            stats["py"] += 1
        elif path.suffix == ".sh":
            purpose, source = purpose_for_comment_file(path)
            stats["sh"] += 1
        elif path.suffix in (".js", ".mjs"):
            purpose, source = purpose_for_comment_file(path)
            stats["js"] += 1
        else:
            purpose, source = purpose_for_comment_file(path)
            stats["other"] += 1
        if source == "missing":
            stats["missing_docstring"] += 1
        rows_by_group.setdefault(group_of(rel), []).append((rel, purpose))

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    total = len(entries)
    lines: List[str] = [
        "# scripts/ — Script Index (AUTO-GENERATED)",
        "",
        "> **AUTO-GENERATED by `scripts/ops/generate_script_index.py` — DO NOT EDIT BY HAND.**",
        "> Regenerate: `python3 scripts/ops/generate_script_index.py` · CI gate: `--check` (exit 1 when stale)",
        f"> Last generated: {now} · **{total} scripts** "
        f"({stats['py']} py · {stats['sh']} sh · {stats['js']} js/mjs · {stats['other']} other) "
        f"across {len(rows_by_group)} groups · {skipped_empty} empty files skipped · "
        f"{stats['missing_docstring']} missing docstrings.",
        "> AI: পুরো ফোল্ডার স্ক্যান না করে এই index পড়ুন। Paths are relative to `scripts/`.",
        "",
        "Hand-curated sections live inside `<!-- hand:Name -->` … `<!-- /hand:Name -->` blocks",
        "at the bottom — the generator preserves them verbatim on every regeneration.",
        "",
    ]

    for group in sorted(rows_by_group, key=lambda g: (g != "(root)", g)):
        rows = sorted(rows_by_group[group])
        label = "scripts/" if group == "(root)" else f"scripts/{group}/"
        lines.append(f"## {label}  ({len(rows)} scripts)")
        lines.append("")
        lines.append("| File | Purpose |")
        lines.append("|---|---|")
        for rel, purpose in rows:
            lines.append(f"| `{rel}` | {purpose} |")
        lines.append("")

    if hand_blocks:
        lines.append("---")
        lines.append("")
        lines.append("## Hand-curated sections (manual — preserved verbatim)")
        lines.append("")
        for name, body in hand_blocks:
            lines.append(f"<!-- hand:{name} -->")
            lines.append(body.rstrip())
            lines.append(f"<!-- /hand:{name} -->")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n", notes


def extract_hand_blocks(target: Path) -> List[Tuple[str, str]]:
    """Pull `<!-- hand:... -->` blocks out of the existing index (if any)."""
    if not target.exists():
        return []
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [(name.strip(), body) for name, body in HAND_BLOCK_RE.findall(text)]


def warn_stale_hand_refs(hand_blocks: List[Tuple[str, str]], target: Path) -> List[str]:
    """Hand sections are never edited by the generator — but rot in them must be loud."""
    warnings: List[str] = []
    for name, body in hand_blocks:
        refs = BACKTICK_REF_RE.findall(body)
        stale = []
        for ref in refs:
            if ref.startswith("scripts/") and (REPO_ROOT / ref).exists():
                continue
            if (SCAN_ROOT / ref).exists():
                continue
            if (SCRIPTS_DIR / ref).exists():
                continue
            stale.append(ref)
        if stale:
            warnings.append(
                f"hand section '{name}' references {len(stale)} path(s) that no longer "
                f"exist: {', '.join('`' + s + '`' for s in stale)} — fix the hand block in {target.name}"
            )
    return warnings


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _index_matches(current: str, content: str) -> bool:
    """Compare modulo the generation timestamp (shared by --check/--check-committed)."""
    return TIMESTAMP_RE.sub("> Last generated: <TS> ·", current) == TIMESTAMP_RE.sub(
        "> Last generated: <TS> ·", content
    )


def _load_committed_index() -> Optional[str]:
    """#4471: HEAD blob of scripts/ops/_INDEX.md, or None when unverifiable.

    Reads the committed blob instead of the workspace file so the comparison
    is immune to workspace mutations (e.g. a regen-first CI step that
    self-heals the runner copy before any gate reads it). None means the
    committed basis does not exist here (no HEAD, foreign mirror, git
    unavailable) — the caller then skips; the workspace --check layer
    still covers that context.
    """
    try:
        result = subprocess.run(  # nosec B603 B607 - subprocess.run with static list-argv tool invocation (repo-owned tools, no user input)
            ["git", "-C", str(REPO_ROOT), "show", "HEAD:./scripts/ops/_INDEX.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


# বাংলা: PR branch-এ index commit করলে timestamp-header প্রতিটি PR-কে একে অপরের সাথে conflict করায় (2026-12-09)।
# বাংলা (অডিট ২০২৬-১২-০৯, ফেজ-পরবর্তী ঠিক): আগের বার্তাটি বলত "PR শাখায় index commit
# করবেন না" — অথচ `run_all_guards.py` (যা প্রতি Tier-1-এ চলে) `--check` ডাকে,
# অর্থাৎ workspace-পর্যায়ের freshness সেখানে **সবসময়** যাচাই হয়। ফলে নতুন স্ক্রিপ্ট
# যোগ করা যে কোনো PR-এ ওই গার্ড লাল হত, আর বার্তাটি ভুল পরামর্শ দিত। এখন সত্য:
# index regenerate করে commit করতে হয় (2026-12-10-এ main-এ ঠিক এভাবেই হয়েছে),
# আর PR-লেনে `--check-committed` স্কিপ হয় (কারণ HEAD-blob কমিট-ভিত্তিক)।
PR_BRANCH_HINT = (
    "Regenerate and commit scripts/ops/_INDEX.md with your change "
    "(python3 scripts/ops/generate_script_index.py) — run_all_guards.py runs "
    "--check on every PR, so a new script makes the index stale. "
    "(--check-committed is the layer PR CI skips; it is main/HEAD-based.) To fix:"
)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Auto-generate scripts/ops/_INDEX.md from the live scripts/ inventory "
        "(docstring/argparse/comment purposes, grouped by subdirectory, "
        "hand-curated sections preserved).",
    )
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help=f"output path (default: {DEFAULT_OUTPUT})")
    parser.add_argument(
        "--check", action="store_true", help="do not write; exit 1 if the output file is out of date (CI gate)"
    )
    parser.add_argument(
        "--check-committed",
        action="store_true",
        help="do not write; exit 1 if the COMMITTED index at git HEAD is "
        "out of date (#4471: immune to workspace mutations such as a "
        "regen-first CI step); skips when no committed basis exists",
    )
    args = parser.parse_args(argv)
    target = Path(args.output).resolve()

    entries, skipped_empty = discover_scripts()
    require(entries, "scripts under scripts/ -- the scan root is wrong or the tree is empty")

    hand_blocks = extract_hand_blocks(target)
    content, _ = compose_markdown(entries, skipped_empty, hand_blocks)

    stale_hand = warn_stale_hand_refs(hand_blocks, target)
    for warning in stale_hand:
        print(f"⚠️  STALE HAND SECTION: {warning}", file=sys.stderr)

    # Fail-closed class-kill (2026-11-02, prune-wave residue): a purge can
    # regenerate the auto sections and still leave hand blocks pointing at
    # pruned paths — the preserved-verbatim design keeps the stale blocks in
    # every future regen, so the rot passes every match check and was only
    # visible as this advisory. Check modes are the enforcement surface:
    # dead hand refs now fail them, so a purge lands green only when the
    # hand sections are true (the guard layer in deploy_preflight_guard.py
    # Step 1 inherits the failure via --check/--check-committed).
    if (args.check or args.check_committed) and stale_hand:
        mode = "--check" if args.check else "--check-committed"
        print(
            f"FAIL ({mode}): {len(stale_hand)} hand section(s) reference paths that "
            f"no longer exist — fix the hand blocks in {target.name}."
        )
        return 1

    if args.check:
        try:
            current = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            print(f"STALE: {target} does not exist. Run: python3 scripts/ops/generate_script_index.py")
            return 1
        # the generation timestamp obviously differs between runs — compare modulo it
        if _index_matches(current, content):
            print(f"OK: {target} is up to date ({len(entries)} scripts, {len(hand_blocks)} hand sections).")
            return 0
        print(
            f"STALE: {target} differs from the regenerated index "
            f"({len(entries)} live scripts found). "
            f"{PR_BRANCH_HINT} python3 scripts/ops/generate_script_index.py"
        )
        return 1

    if args.check_committed:
        committed = _load_committed_index()
        if committed is None:
            print(
                "SKIP: no committed scripts/ops/_INDEX.md at HEAD (fresh/foreign checkout) — "
                "the workspace --check layer remains active."
            )
            return 0
        if _index_matches(committed, content):
            print(
                f"OK: committed scripts/ops/_INDEX.md matches the regenerated index "
                f"({len(entries)} scripts, {len(hand_blocks)} hand sections)."
            )
            return 0
        print(
            f"STALE: committed scripts/ops/_INDEX.md at HEAD differs from the regenerated "
            f"index ({len(entries)} live scripts found). "
            f"{PR_BRANCH_HINT} python3 scripts/ops/generate_script_index.py && git add scripts/ops/_INDEX.md"
        )
        return 1

    target.write_text(content, encoding="utf-8", newline="\n")
    groups = len({group_of(rel) for _, rel in entries})
    print(
        f"Wrote {target} — {len(entries)} scripts across {groups} groups, "
        f"{skipped_empty} empty skipped, {len(hand_blocks)} hand section(s) preserved."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
