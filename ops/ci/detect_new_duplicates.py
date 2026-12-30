#!/usr/bin/env python3
"""Fail a pull request when it introduces genuinely new code clones.

This is a small, dependency-free wrapper around jscpd. It compares the
checkout against the pull request base ref and runs two passes:

* exact token clones, which catch copied blocks;
* AST-similar clones, which catch renamed/reworded implementations.

A clone is reported as *new* only when the two files did **not** already clone
each other in the base ref. This is deliberately *relationship*-aware rather
than *content*-aware: editing a file that already participates in a pre-existing
duplication (for example a hygiene/import-cleanup PR) must not fail the gate,
while introducing duplication between two files that were previously distinct
still does. The base ref's clone set is computed once by scanning a throwaway
``git worktree`` of the base ref.

Typical GitHub Actions usage::

    python scripts/ci/detect_new_duplicates.py \
      --base-ref "origin/${GITHUB_BASE_REF}" \
      --max-new 0

The script exits 1 when the number of genuinely new clone records is greater
than ``--max-new``. It emits GitHub Actions warnings for each new clone when
running inside GitHub Actions and always writes a JSON summary when
``--report-dir`` is provided.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

# বাংলা: standalone ও package import একই bootstrap/শেয়ার্ড extractor ব্যবহার করে।
if __package__ in (None, ""):
    import _repo_bootstrap
else:
    from ops.ci import _repo_bootstrap  # noqa: F401
from ops.ci import jscpd_baseline_cache as baseline_cache
from ops.lib.archive_safety import (
    extract_regular_archive as _extract_source_snapshot,
)

# Technical (non-mirror) ignores: vendored/build/lock/generated trees where
# jscpd similarity is meaningless. INTENTIONAL MIRROR ignores are NOT listed
# here anymore — they are auto-built from scripts/ci/mirror_registry.json
# (Issue #990 Phase 3): every in-repo registry entry contributes its consumer
# glob via build_ignores(), and scripts/ci/mirror_registry_guard.py lints that
# each mirror keeps a reason, an expiry/review date and a proving test/guard.
# Rule 12/13: a mirror without a registry entry is an uncontrolled clone.
DEFAULT_IGNORES = (
    "**/archive/**,"
    "**/node_modules/**,"
    "**/__pycache__/**,"
    "**/.venv/**,"
    "**/venv/**,"
    "**/dist/**,"
    "**/build/**,"
    "**/.next/**,"
    "**/coverage/**,"
    "**/*.min.js,"
    "**/*.min.css,"
    "**/generated/**,"
    "**/.github/workflows/**,"
    # বাংলা: .patches/ = অন্য repo-র জন্য diff (data) — workflow job-ব্লক বারবার থাকে; লক্ষ্য repo-তে
    # apply হওয়ার পর সেখানেই আসল কোড হিসেবে স্ক্যান হয়। এখানে clone গোনা অর্থহীন।
    ".patches/**,"
    "**/package-lock.json,"
    "**/*lock.json,"
    "**/*lock.yaml,"
    "**/*.lock,"
    "**/_verifier-base/**,"
    "docs/**,"
    ".agents/**,"
    "**/*.md,"
    # বাংলা (#2080): committed OpenAPI স্পেক **জেনারেটেড** আর্টিফ্যাক্ট। একটা স্পেকে একই
    # schema/response ব্লক ডজনবার পুনরাবৃত্তি হয় — এটাই OpenAPI-র প্রকৃতি, কপি-পেস্ট নয়।
    # `**/generated/**`-এর মতোই clone-গণনার জন্য অর্থহীন; স্পেকের সত্যতা পাহারায় থাকে
    # `scripts/ci/openapi_spec_parity_guard.py` (দুই স্পেক, দুই ইঞ্জিন)।
    "core/openapi.json,"
    "gateway/openapi.json,"
    "tests/fixtures/**,"
    # বাংলা (#2578): infra/mcp-control-plane = পুনরায় যুক্ত করা বিদ্যমান TS সোর্স (নতুন লেখা কোড নয়);
    # 137টি pre-existing clone (test_*.ts boilerplate, tool handlers) এই PR-এর regression নয়।
    "infra/mcp-control-plane/**,"
    # বাংলা (#2707): অপরিবর্তনীয় (immutable) টাইমস্ট্যাম্পড SQL মাইগ্রেশনগুলোতে পরবর্তী ফাইল আগের
    # CREATE OR REPLACE FUNCTION পুনরায় ঘোষণা করে — এটি ডাটাবেস মাইগ্রেশনের স্বাভাবিক নিয়ম, কোড ক্লোন নয়।
    "infra/supabase/migrations/**"
)

try:
    import mirror_pair_policy as _pair_policy
except ImportError:
    from ops.ci import mirror_pair_policy as _pair_policy

MIRROR_REGISTRY_PATH = Path(__file__).resolve().parent / "mirror_registry.json"


def build_ignores(registry_path: Path | None = None) -> str:
    """jscpd ignore string = technical ignores + registry-driven mirror ignores.

    বাংলা মন্তব্য (#990 Phase 3): নতুন mirror = registry entry + প্রমাণ-গার্ড;
    dup-guard-এর কোড আর এডিট করতে হয় না। registry অনুপস্থিত/ভাঙা হলে
    fail-closed উঠবে — নীরবে মিরর-এক্সেমশন হারানো মানে গার্ড অন্ধ হয়ে যাওয়া।
    """
    path = registry_path or MIRROR_REGISTRY_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"mirror registry unreadable at {path} — refusing to run with "
            "silently-lost mirror exemptions (Issue #990 Phase 3 fail-closed)"
        ) from exc
    mirror_globs: list[str] = []
    for entry in data.get("entries", []):
        if entry.get("kind") != "in-repo":
            continue
        consumer = str(entry.get("consumer", "")).strip()
        if consumer:
            mirror_globs.append(consumer)
    # DEFAULT_IGNORES is one implicitly-concatenated comma-separated string —
    # append mirror globs the same way (never unpack it: it is a str, not a tuple).
    if mirror_globs:
        return DEFAULT_IGNORES + "," + ",".join(mirror_globs)
    return DEFAULT_IGNORES

SOURCE_EXTENSIONS = frozenset({
    ".py",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".mjs",
    ".cjs",
    ".sql",
    ".sh",
    ".bash",
    ".ps1",
    ".html",
    ".css",
    ".scss",
    ".go",
    ".rs",
    ".java",
    ".c",
    ".cpp",
})

# Issue #990 Phase 5 (owner plan point 1.2): test files are mock/fixture-heavy,
# so short clone records that are legitimate test symmetry must not fail the
# gate. A clone only qualifies as test noise when BOTH sides are test files and
# it is shorter than --test-min-lines (default 15). Longer test clones and any
# implementation-side clone are still reported.
TEST_FILE_RE = re.compile(
    r"(^|/)(tests?/|__tests?__/)|(^|/)(test_[^/]*\.py|[^/]*_test\.py|[^/]*\.test\.[jt]sx?)$",
    re.IGNORECASE,
)

# Issue #990 (owner plan point 1.3): a failure must point at the existing
# shared-helper surface instead of bare line numbers. Prefix → hint.
SUGGESTION_BY_PREFIX: list[tuple[str, str]] = [
    ("functions/_lib", "reuse functions/_lib shared modules (e.g. edgeHelpers.ts) instead of copying"),
    ("apps/core/testing", "reuse the shared fakes in core/testing/ (e.g. hitl_fake_store)"),
    ("tests/", "use the shared fixtures/fakes under core/testing/; keep suite headers dissimilar"),
    ("ops/ci/", "extract a shared ops/ci helper module; guards must stay single-path"),
    ("apps/gateway/", "extract to a gateway shared helper or reuse an existing one"),  # বাংলা মন্তব্য (#2631): মৃত gateway/ → লাইভ apps/gateway/
    ("apps/core/", "extract to a core/ shared module — single source of logic (Operator Creed)"),  # বাংলা মন্তব্য (#2631): মৃত core/ → লাইভ apps/core/
    ("src/", "reuse a src/ shared module or extract one beside the consumers"),
]


def _is_test_file(path: str) -> bool:
    return TEST_FILE_RE.search(path.replace("\\", "/")) is not None


def _drop_short_test_clones(clones: list[Clone], min_lines: int) -> list[Clone]:
    """বাংলা: দুই পাশই test ফাইল এবং ছোট হলে সেটি বৈধ test-symmetry — বাদ।"""
    if min_lines <= 0:
        return clones
    return [
        c for c in clones
        if not (_is_test_file(c.file_a) and _is_test_file(c.file_b) and c.lines < min_lines)
    ]


def _hint_for(clone: Clone) -> str:
    for prefix, hint in SUGGESTION_BY_PREFIX:
        if clone.file_a.startswith(prefix) or clone.file_b.startswith(prefix):
            return hint
    return "extract a shared module beside the consumers and import it from both sides"


@dataclass(frozen=True)
class Clone:
    kind: str
    format: str
    lines: int
    tokens: int
    file_a: str
    start_a: int
    end_a: int
    file_b: str
    start_b: int
    end_b: int

    def pair(self) -> tuple[str, str]:
        a, b = self.file_a, self.file_b
        return (a, b) if a <= b else (b, a)


@dataclass(frozen=True)
class PassResult:
    name: str
    clones: list[Clone]
    new_clones: list[Clone]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-ref",
        default=None,
        help=(
            "Git ref used as the baseline. Defaults to origin/$GITHUB_BASE_REF "
            "in Actions, otherwise origin/main."
        ),
    )
    parser.add_argument(
        "--max-new",
        type=int,
        default=None,
        help=(
            "repo scope: maximum genuinely new clone records allowed (default: 0). "
            "cross-repo scope: fail when new pairs exceed N; default (unset): report-only."
        ),
    )
    parser.add_argument(
        "--min-lines", type=int, default=8, help="Minimum clone length; default: 8."
    )
    parser.add_argument(
        "--min-tokens", type=int, default=50, help="Minimum clone tokens; default: 50."
    )
    parser.add_argument(
        "--similarity",
        type=float,
        default=0.90,
        help="AST similarity threshold from 0 to 1; default: 0.90.",
    )
    parser.add_argument("--baseline-cache-dir", type=Path, default=None,
                        help="repo scope: reuse/store baseline scans keyed by base SHA + args (P3)")
    parser.add_argument(
        "--passes",
        choices=("exact", "ast", "both"),
        default="both",
        help="Clone passes to run; default: both.",
    )
    parser.add_argument(
        "--jscpd",
        default=os.environ.get("JSCPD_BIN", "jscpd"),
        help="jscpd executable or command; default: JSCPD_BIN or jscpd.",
    )
    parser.add_argument(
        "--no-npx-fallback",
        action="store_true",
        help="Do not use npx --yes jscpd when jscpd is not on PATH.",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="Persist JSON reports and summary in this directory.",
    )
    parser.add_argument(
        "--test-min-lines",
        type=int,
        default=15,
        help=(
            "Minimum clone length when BOTH sides are test files (mock/fixture "
            "symmetry); 0 disables the exemption. Default: 15."
        ),
    )
    parser.add_argument(
        "--allow-missing-engine",
        action="store_true",
        help=(
            "Local convenience lanes only: when jscpd/npx or the baseline ref is "
            "unavailable, skip LOUDLY with exit 0 instead of erroring. CI lanes "
            "must NOT pass this flag — they stay fail-closed."
        ),
    )
    parser.add_argument(
        "--ignore",
        default=build_ignores(),
        help="Comma-separated jscpd ignore globs (default: technical + mirror-registry driven).",
    )
    # Issue #1090 (DEDUP_DETECT MERGE): একই ইঞ্জিনে দুই স্কোপ — আলাদা
    # detect_cross_repo_duplicates.py-এর সব ক্ষমতা এখানে চলে; পুরনো এন্ট্রিপয়েন্ট
    # একটি deprecation shim (scripts/ci/detect_cross_repo_duplicates.py)।
    parser.add_argument(
        "--scope",
        choices=("repo", "cross-repo", "both", "similarity"),
        default="repo",
        help="repo (same-repo gate, default) | cross-repo (public-peer watcher) | both.",
    )
    parser.add_argument("--scan-root", type=Path, default=Path(__file__).resolve().parents[2],
                        help="similarity scope source root (offline, advisory-only).")
    parser.add_argument("--similarity-changed-only", action="store_true",
                        help="Only pairs/groups touching base-ref changed files; not a new-clone verdict.")
    parser.add_argument("--similarity-basis", choices=("body", "interface"), default="body",
                        help="body: thresholded shingles (default); interface: exact Python declaration only, "
                             "not semantic equivalence or runtime compatibility; body score is not computed.")
    parser.add_argument("--similarity-max-pairs", type=int, default=20000,
                        help="Per-batch comparison budget; exhausted coverage is PARTIAL, never clean.")
    parser.add_argument("--similarity-resume-from", type=Path,
                        help="Resume cumulative local similarity evidence from a previous PARTIAL report; "
                             "source and semantic configuration must match. Not an attested release.")
    parser.add_argument("--similarity-max-posting-hits", type=int, default=None,
                        help="Per-batch prefix-join posting traversal budget (including rejected/repeated hits); "
                             "default from similarity engine, not a whole-scan time/memory limit. Exhaustion is PARTIAL.")
    parser.add_argument(
        "--public-repo",
        default=DEFAULT_PUBLIC_REPO,
        help="cross-repo scope: public peer repo (org-only, Rule 12).",
    )
    parser.add_argument(
        "--public-ref",
        default="",
        help="cross-repo scope: public ref; default = peer default branch.",
    )
    parser.add_argument(
        "--baseline",
        default=DEFAULT_BASELINE,
        type=Path,
        help="cross-repo scope: committed pair baseline JSON.",
    )
    parser.add_argument(
        "--allowlist",
        default=DEFAULT_ALLOWLIST,
        type=Path,
        help="cross-repo scope: expiry-dated pair allowlist JSON.",
    )
    parser.add_argument(
        "--inventory-out",
        type=Path,
        default=None,
        help="cross-repo scope: planner-compatible inventory JSON output path.",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="cross-repo scope: write the current pair set as the new baseline.",
    )
    parser.add_argument(
        "--fail-unexplained",
        action="store_true",
        help=(
            "cross-repo scope: fail when a pair in the baseline has no allowlist entry "
            "(an unexplained duplicate frozen as 'known')."
        ),
    )
    parser.add_argument(
        "--no-online-skip",
        action="store_true",
        help="cross-repo scope: network failure = hard error instead of honest skip.",
    )
    return parser.parse_args(argv)


def default_base_ref() -> str:
    base = os.environ.get("GITHUB_BASE_REF", "").strip()
    if base:
        return f"origin/{base}"
    return "origin/main"


#: Pinned npx fallback — an unpinned `npx --yes jscpd` silently drifted the
#: clone engine (and its report format) between PR runs; bump deliberately.
JSCPD_NPX_SPEC = "jscpd@5.4.3"


def resolve_jscpd(command: str, allow_npx: bool) -> list[str]:
    parts = command.split()
    if parts and (shutil.which(parts[0]) or shutil.which(f"{parts[0]}.cmd")):
        return parts
    npx_bin = shutil.which("npx") or shutil.which("npx.cmd")
    if allow_npx and npx_bin:
        return [npx_bin, "--yes", JSCPD_NPX_SPEC]
    raise RuntimeError(
        "jscpd was not found. Install it with `npm install --save-dev jscpd`, "
        "or make it available on PATH."
    )


def warm_npx_engine(jscpd: list[str]) -> None:
    """বাংলা (২০২৬-১২-১০, প্রমাণিত): exact ও ast pass সমান্তরালে চলে (P3); ঠান্ডা npx cache-এ দুটো `npx --yes jscpd`
    একসাথে একই binary install করে আর অন্যটি তা চালাতে গিয়ে `spawnSync … jscpd ETXTBSY` → JSON report নেই → exit 2।
    CI-তে #2055/#2057/#2014 লাল (স্থানীয়ভাবে ৪-এ ১)। তাই সমান্তরাল শুরুর আগে একবার ক্রমিক install (`--version`)।"""
    if JSCPD_NPX_SPEC not in jscpd:
        return
    # বাংলা: shell শুধু Windows-এ (npm .cmd shim) — run_command-এর একই যুক্তি; argv অভ্যন্তরীণ ও pinned।
    use_shell = sys.platform == "win32"
    result = subprocess.run([*jscpd, "--version"], text=True, capture_output=True, check=False,  # nosec B602 B603 - internal pinned jscpd argv; shell only on Windows for npm .cmd shims
                            timeout=300, shell=use_shell)
    if result.returncode != 0:
        raise RuntimeError(f"pinned jscpd ({JSCPD_NPX_SPEC}) could not be installed via npx (exit {result.returncode})")


def run_command(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    print("[duplicate-regression] $", " ".join(command))
    # বাংলা মন্তব্য: Windows-এ jscpd হলো npm .cmd shim — .cmd ফাইল সরাসরি
    # CreateProcess-এ চালানো যায় না, তাই shell=True অপরিহার্য; command সম্পূর্ণ
    # আভ্যন্তরীণভাবে গঠিত (নিচের _resolve_command, user input নেই)।
    use_shell = sys.platform == "win32"
    return subprocess.run(command, cwd=cwd, text=True, check=False, shell=use_shell)  # nosec B602 - internal jscpd argv; shell=True required for Windows npm .cmd shims


def _norm(path_str: str) -> str:
    """Normalise a jscpd-reported path to a repo-relative, forward-slash path."""
    p = path_str.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def clone_from_json(item: dict[str, Any], kind: str) -> Clone:
    first = item["firstFile"]
    second = item["secondFile"]
    return Clone(
        kind=kind,
        format=str(item.get("format", "unknown")),
        lines=int(item.get("lines", 0)),
        tokens=int(item.get("tokens", 0)),
        file_a=_norm(str(first.get("name", ""))),
        start_a=int(first.get("start", 0)),
        end_a=int(first.get("end", 0)),
        file_b=_norm(str(second.get("name", ""))),
        start_b=int(second.get("start", 0)),
        end_b=int(second.get("end", 0)),
    )


def _git_output(root: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    """বাংলা: existing diff ও advisory inventory একই shell-free Git runner reuse করে।"""
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=text, check=False)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation


def _changed_files_against_base(base_ref: str, root: Path) -> set[str] | None:
    for diff_spec in (f"{base_ref}...HEAD", base_ref):
        res = _git_output(root, "diff", "--name-only", diff_spec)
        if res.returncode == 0:
            return {
                _norm(line.strip())
                for line in res.stdout.splitlines()
                if line.strip()
            }
    return None


def _load_clones(report_path: Path, kind: str) -> list[Clone]:
    if not report_path.exists():
        raise RuntimeError(f"jscpd did not produce its JSON report: {report_path}")
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    return [clone_from_json(item, kind) for item in payload.get("duplicates", [])]


def emit_annotation(clone: Clone, pass_name: str) -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    message = (
        f"new {pass_name} duplicate: {clone.file_a}:{clone.start_a}-{clone.end_a} "
        f"matches {clone.file_b}:{clone.start_b}-{clone.end_b} "
        f"({clone.lines} lines, {clone.tokens} tokens)"
    )
    print(f"::warning file={clone.file_a},line={clone.start_a}::{message}")


def scan_clones(
    *,
    kind: str,
    jscpd: list[str],
    scan_root: Path,
    args: argparse.Namespace,
    output_dir: Path,
    report_name: str,
) -> list[Clone]:
    command = [
        *jscpd,
        str(scan_root),
        "--reporters",
        "json",
        "--output",
        str(output_dir),
        "--report-name",
        report_name,
        "--min-lines",
        str(args.min_lines),
        "--min-tokens",
        str(args.min_tokens),
        "--ignore",
        args.ignore,
        "--kind",
        kind,
        "--similarity",
        str(args.similarity),
    ]
    run_command(command, scan_root)
    return _load_clones(output_dir / f"{report_name}.json", kind)


def _isolated_clone_exists(
    *,
    iso_parent: Path,
    root: Path,
    base_ref: str,
    clone: Clone,
    jscpd: list[str],
    args: argparse.Namespace,
) -> bool:
    """Return True when the two files already clone each other in ``base_ref``.

    jscpd reports clones relative to the whole scanned file set, so two
    independent full scans (working tree vs base worktree) are not always
    directly comparable: a clone can be reported in one scan and absorbed into a
    larger clone group in the other. To decide whether a clone pair is genuinely
    new we therefore re-scan just that pair at the base ref, in isolation, and
    trust only that result.
    """
    # বাংলা মন্তব্য: Git-প্রমাণিত rename-এ পুরনো blob পড়ি; basename অনুমান নয়।
    rename_diff = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "diff", "--name-status", "--find-renames", "--diff-filter=R", "-z", base_ref, "--"],
        cwd=root, capture_output=True, text=True, check=False,
    )
    if rename_diff.returncode != 0:
        raise RuntimeError("cannot verify baseline rename provenance")
    fields = rename_diff.stdout.split("\0")
    renamed_from = dict(zip(fields[2::3], fields[1::3]))
    pair_dir = Path(tempfile.mkdtemp(prefix="pair-", dir=iso_parent))
    try:
        for rel in (clone.file_a, clone.file_b):
            base_path = renamed_from.get(rel, rel)
            res = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
                ["git", "show", f"{base_ref}:{base_path}"],
                cwd=root,
                capture_output=True,
                check=False,
            )
            if res.returncode != 0:
                # File does not exist at the base ref -> cannot be a pre-existing clone.
                return False
            dest = pair_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(res.stdout)
        out_dir = Path(tempfile.mkdtemp(prefix="out-", dir=iso_parent))
        report = out_dir / "iso.json"
        command = [
            *jscpd,
            str(pair_dir),
            "--reporters",
            "json",
            "--output",
            str(out_dir),
            "--report-name",
            "iso",
            "--min-lines",
            str(args.min_lines),
            "--min-tokens",
            str(args.min_tokens),
            "--ignore",
            args.ignore,
            "--kind",
            clone.kind,
            "--similarity",
            str(args.similarity),
        ]
        run_command(command, pair_dir)
        return len(_load_clones(report, clone.kind)) > 0
    finally:
        shutil.rmtree(pair_dir, ignore_errors=True)


def run_pass(
    *,
    name: str,
    kind: str,
    jscpd: list[str],
    root: Path,
    base_ref: str,
    baseline_root: Path,
    changed_files: set[str] | None,
    args: argparse.Namespace,
    output_dir: Path,
    cached_baseline: list[Clone] | None = None,
    baseline_sink: Any = None,
) -> PassResult:
    current = scan_clones(
        kind=kind,
        jscpd=jscpd,
        scan_root=root,
        args=args,
        output_dir=output_dir,
        report_name=f"jscpd-{name}",
    )
    baseline = cached_baseline
    if baseline is None:
        baseline = scan_clones(kind=kind, jscpd=jscpd, scan_root=baseline_root, args=args,
                               output_dir=output_dir, report_name=f"jscpd-{name}-baseline")
        if baseline_sink is not None:
            baseline_sink(baseline)
    # Issue #990 Phase 5: test-file threshold exemption applies to BOTH scans —
    # the baseline must be filtered identically or a pre-existing short test
    # clone would surface as "new" the moment either file is touched.
    current = _drop_short_test_clones(current, args.test_min_lines)
    baseline = _drop_short_test_clones(baseline, args.test_min_lines)
    baseline_pairs = {clone.pair() for clone in baseline}

    iso_parent = Path(tempfile.mkdtemp(prefix="jscpd-iso-"))
    new_clones: list[Clone] = []
    try:
        for clone in current:
            if clone.pair() in baseline_pairs:
                continue
            if changed_files is not None and (
                clone.file_a not in changed_files and clone.file_b not in changed_files
            ):
                continue
            # Confirm against the base ref in isolation to avoid the whole-set
            # grouping false positive described in _isolated_clone_exists.
            if _isolated_clone_exists(
                iso_parent=iso_parent,
                root=root,
                base_ref=base_ref,
                clone=clone,
                jscpd=jscpd,
                args=args,
            ):
                continue
            new_clones.append(clone)
    finally:
        shutil.rmtree(iso_parent, ignore_errors=True)

    for clone in new_clones:
        emit_annotation(clone, name)
    return PassResult(name=name, clones=current, new_clones=new_clones)


def write_summary(path: Path, base_ref: str, results: Iterable[PassResult]) -> None:
    result_list = [asdict(result) for result in results]
    payload = {
        "base_ref": base_ref,
        "new_clone_count": sum(len(result.new_clones) for result in results),
        "passes": result_list,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _add_baseline_worktree(base_ref: str, root: Path) -> Path:
    parent = Path(tempfile.mkdtemp(prefix="jscpd-baseline-"))
    wt_path = parent / "wt"
    res = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "worktree", "add", "--detach", str(wt_path), base_ref],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        shutil.rmtree(parent, ignore_errors=True)
        raise RuntimeError(
            f"git worktree add failed for {base_ref!r}: {res.stderr.strip()}"
        )
    return wt_path


def _remove_baseline_worktree(wt_path: Path, root: Path) -> None:
    subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
        ["git", "worktree", "remove", "--force", str(wt_path)],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    shutil.rmtree(wt_path.parent, ignore_errors=True)


def _baseline_cache_plan(args: argparse.Namespace, base_ref: str, root: Path, jscpd: list[str],
                         kinds: list[str]) -> dict[str, tuple[str, list[Clone] | None]]:
    """বাংলা (P3): kind → (cache key, cached baseline বা None); cache বন্ধ/অসমর্থিত হলে খালি।"""
    sha = baseline_cache.resolve_commit(base_ref, root) if args.baseline_cache_dir else None
    if sha is None:
        return {}
    engine, plan = baseline_cache.engine_fingerprint(), {}
    for kind in kinds:
        key = baseline_cache.cache_key(base_sha=sha, kind=kind, args=args, jscpd=jscpd,
                                       pinned_spec=JSCPD_NPX_SPEC, engine=engine)
        if key is None:
            return {}
        raw = baseline_cache.load(args.baseline_cache_dir, kind, key)
        plan[kind] = (key, None if raw is None else [Clone(**item) for item in raw])
    hits = sorted(kind for kind, (_, cached) in plan.items() if cached is not None)
    print(f"[duplicate-regression] baseline cache @{sha[:12]}: hit={hits} miss={sorted(set(plan) - set(hits))}")
    return plan


def _run_repo_scope(args: argparse.Namespace) -> int:
    """বাংলা (#1090): same-repo গেট — পুরনো main()-এর নির্ভিক্ত বহন (default max-new 0)।"""
    max_new = 0 if args.max_new is None else args.max_new
    if max_new < 0:
        print("--max-new must be >= 0", file=sys.stderr)
        return 2
    if not 0 < args.similarity <= 1:
        print("--similarity must be > 0 and <= 1", file=sys.stderr)
        return 2

    root = Path.cwd().resolve()
    base_ref = args.base_ref or default_base_ref()

    changed_files = _changed_files_against_base(base_ref, root)
    if changed_files is not None and not any(
        Path(f).suffix.lower() in SOURCE_EXTENSIONS for f in changed_files
    ):
        print(
            f"[duplicate-regression] No source code files modified against {base_ref}; "
            "skipping jscpd scan."
        )
        print(f"[duplicate-regression] base={base_ref} new_clones=0 allowed={max_new}")
        print("[duplicate-regression] PASS")
        return 0

    try:
        jscpd = resolve_jscpd(args.jscpd, not args.no_npx_fallback)
        warm_npx_engine(jscpd)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        if args.allow_missing_engine:
            print(f"[duplicate-regression] SKIP (loud): {exc} — --allow-missing-engine lane")
            return 0
        print(f"[duplicate-regression] ERROR: {exc}", file=sys.stderr)
        return 2

    # বাংলা মন্তব্য: দুই worktree-র cwd আলাদা, তাই report root একক absolute path।
    report_dir = args.report_dir.resolve() if args.report_dir is not None else None
    temporary = None
    if report_dir is None:
        temporary = tempfile.TemporaryDirectory(prefix="jscpd-duplicate-regression-")
        report_dir = Path(temporary.name)
    report_dir.mkdir(parents=True, exist_ok=True)

    pass_specs = []
    if args.passes in ("exact", "both"):
        pass_specs.append(("exact", "exact"))
    if args.passes in ("ast", "both"):
        pass_specs.append(("ast", "ast"))

    results: list[PassResult] = []
    baseline_root: Path | None = None
    plan = _baseline_cache_plan(args, base_ref, root, jscpd, [kind for _, kind in pass_specs])
    try:
        # বাংলা (P3): সব pass-এর baseline cache-এ থাকলে base worktree-ও লাগে না।
        if any(plan.get(kind, ("", None))[1] is None for _, kind in pass_specs):
            baseline_root = _add_baseline_worktree(base_ref, root)
    except RuntimeError as exc:
        if args.allow_missing_engine:
            print(f"[duplicate-regression] SKIP (loud): baseline ref unavailable — {exc} — --allow-missing-engine lane")
            return 0
        print(f"[duplicate-regression] ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        # বাংলা (P3): exact ও ast pass পরস্পর-স্বাধীন (আলাদা report-name, আলাদা temp dir) — সমান্তরালে চালালে
        # PR gate-এর wall-clock প্রায় অর্ধেক; ফলাফলের ক্রম pass_specs-এর ক্রমেই থাকে।
        with ThreadPoolExecutor(max_workers=max(1, len(pass_specs))) as pool:
            futures = [
                pool.submit(
                    run_pass,
                    name=name,
                    kind=kind,
                    jscpd=jscpd,
                    root=root,
                    base_ref=base_ref,
                    baseline_root=baseline_root,
                    changed_files=changed_files,
                    args=args,
                    output_dir=report_dir,
                    cached_baseline=plan.get(kind, ("", None))[1],
                    baseline_sink=(lambda found, kind=kind: baseline_cache.save(
                        args.baseline_cache_dir, kind, plan[kind][0], [asdict(c) for c in found]))
                    if kind in plan else None,
                )
                for name, kind in pass_specs
            ]
            results.extend(future.result() for future in futures)
    except (OSError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"[duplicate-regression] ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        if baseline_root is not None:
            _remove_baseline_worktree(baseline_root, root)
        if temporary is not None and args.report_dir is None:
            # Reports are intentionally temporary unless --report-dir is supplied.
            temporary.cleanup()

    total_new = sum(len(result.new_clones) for result in results)
    if args.report_dir is not None:
        write_summary(args.report_dir / "duplicate-regression-summary.json", base_ref, results)
    print(
        f"[duplicate-regression] base={base_ref} "
        f"new_clones={total_new} allowed={max_new}"
    )
    if total_new > max_new:
        print(
            "[duplicate-regression] FAILED: remove the duplicate, reuse the existing "
            "implementation, or document why the clone is an intentional mirror.",
            file=sys.stderr,
        )
        # Issue #990 (owner plan point 1.3): bare line numbers are not actionable —
        # point the coder at the existing shared-helper surface and the planner.
        for result in results:
            for clone in result.new_clones:
                print(
                    f"  hint: {clone.file_a}:{clone.start_a}-{clone.end_a} ↔ "
                    f"{clone.file_b}:{clone.start_b}-{clone.end_b} → {_hint_for(clone)}"
                )
        print(
            "  hint: python scripts/ci/plan_duplicate_refactors.py --inventory <inventory.json> "
            "turns the inventory into a reviewable refactor plan",
            file=sys.stderr,
        )
        return 1
    print("[duplicate-regression] PASS")
    return 0


# ==========================================================================
# Cross-repo clone watch — merged engine section (Issue #1090, DEDUP_DETECT).
#
# বাংলা মন্তব্য (#1090): detect_cross_repo_duplicates.py-এর পুরো ইঞ্জিন এখানে
# এক-ইঞ্জিন চুক্তিতে বহন করা হয়েছে — থ্রেশহোল্ড/baseline ড্রিফট ঝুঁকি বন্ধ।
# ভাগ করা: jscpd wrapper (resolve_jscpd) ও _norm; স্কোপ-নির্দিষ্ট: worktree
# সোর্স (anonymous public tarball + git archive) ও রেপো-জোড়া শনাক্তকরণ।
# পুরনো এন্ট্রিপয়েন্ট detect_cross_repo_duplicates.py এখন deprecation shim।
# ==========================================================================

#: cross-repo scope: peer repo (শুধু নিজের org — Rule 12 source legitimacy)
DEFAULT_PUBLIC_REPO = "Supremeai-bd/supremeai-public"
DEFAULT_BASELINE = "ops/ci/cross_repo_clone_baseline.json"
DEFAULT_ALLOWLIST = "ops/ci/cross_repo_clone_allowlist.json"
XR_DEFAULT_IGNORES = (
    "**/archive/**,**/node_modules/**,**/__pycache__/**,**/.venv/**,**/venv/**,"
    "**/dist/**,**/build/**,**/.next/**,**/coverage/**,**/*.min.js,**/*.min.css,"
    "**/generated/**,**/.github/**,**/package-lock.json,**/*lock*,**/*.lock,"
    "**/*.md,**/*.json,**/knowledge-share/**,**/_verifier-base/**,"
    # বাংলা: public-mirror/ হলো supremeai-public-এর ইচ্ছাকৃত হুবহু কপি (public_mirror_sync.py) —
    # এর "clone" নকশাগত, ঋণ নয়; না বাদ দিলে প্রতি রাতে ~১০টা ভুয়া NEW pair warning আসে।
    "**/public-mirror/**"
)
_ORG_RE = re.compile(r"^Supremeai-bd/[A-Za-z0-9_.\-]+$")


def _date_today() -> str:
    return date.today().isoformat()


def load_allowlist(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """বাংলা: allowlist entries + মেয়াদোত্তীর্ণ entry-র সতর্কতা-তালিকা।"""
    if not path.exists():
        return [], []
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = [e for e in (data.get("allowlist") or []) if isinstance(e, dict)]
    today = _date_today()
    expired = [
        f"{e.get('glob')}: expiry {e.get('expiry')} passed ({today})"
        for e in entries
        if str(e.get("expiry") or "") < today
    ]
    return entries, expired


def pair_allowed(entries: list[dict[str, Any]], repo_a: str, path_a: str, repo_b: str, path_b: str) -> bool:
    """glob জোড়া-ম্যাচ: entry.glob দুই পাশের যে-কোনো 'repo:path' ম্যাচ করলে allowed।

    মেয়াদোত্তীর্ণ (expiry < আজ) entry আর রক্ষা করে না — Rule 12: কারণ ছাড়া/মেয়াদ
    পেরোনো mirror নিষিদ্ধ; load_allowlist আলাদা warning দেয়।
    """
    sides = (f"{repo_a}:{path_a}", f"{repo_b}:{path_b}")
    today = _date_today()
    for entry in entries:
        glob = str(entry.get("glob") or "")
        if not glob:
            continue
        if str(entry.get("expiry") or "") < today:
            continue
        if any(fnmatch.fnmatch(side, glob) for side in sides):
            return True
    return False


def _clone_from_jscpd(item: dict[str, Any], kind: str) -> dict[str, Any]:
    first, second = item["firstFile"], item["secondFile"]
    return {
        "kind": kind,
        "format": str(item.get("format", "unknown")),
        "lines": int(item.get("lines", 0)),
        "tokens": int(item.get("tokens", 0)),
        "file_a": _norm(str(first.get("name", ""))),
        "start_a": int(first.get("start", 0)),
        "end_a": int(first.get("end", 0)),
        "file_b": _norm(str(second.get("name", ""))),
        "start_b": int(second.get("start", 0)),
        "end_b": int(second.get("end", 0)),
    }


def _repo_and_rel(snapshot_dir: str, work_path: str) -> tuple[str, str] | None:
    """'public/<rest>' / 'main/<rest>' → ('supremeai-public'|'supremeai', relpath)।"""
    prefix = f"{snapshot_dir}/"
    if not work_path.startswith(prefix):
        return None
    return snapshot_dir, work_path[len(prefix):]


def classify_pairs(clones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """jscpd clone (workdir-ঘেঁষা path) → cross-repo pair তালিকা (sorted, deduped)।"""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for c in clones:
        a = _repo_and_rel("public", c["file_a"])
        b = _repo_and_rel("main", c["file_b"])
        if a and b:
            repo_a, path_a = ("supremeai-public", a[1])
            repo_b, path_b = ("supremeai", b[1])
        else:
            a2 = _repo_and_rel("main", c["file_a"])
            b2 = _repo_and_rel("public", c["file_b"])
            if not (a2 and b2):
                continue  # same-repo pair — same-repo গার্ডের এখতিয়ার
            repo_a, path_a = ("supremeai", a2[1])
            repo_b, path_b = ("supremeai-public", b2[1])
        if (repo_a, path_a) > (repo_b, path_b):
            repo_a, path_a, repo_b, path_b = repo_b, path_b, repo_a, path_a
            c = {**c, "start_a": c["start_b"], "end_a": c["end_b"], "start_b": c["start_a"], "end_b": c["end_a"]}
        key = (repo_a, path_a, repo_b, path_b, c["kind"])
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "repo_a": repo_a,
                "path_a": path_a,
                "start_a": c["start_a"],
                "end_a": c["end_a"],
                "repo_b": repo_b,
                "path_b": path_b,
                "start_b": c["start_b"],
                "end_b": c["end_b"],
                "kind": c["kind"],
                "lines": c["lines"],
                "tokens": c["tokens"],
            }
        )
    out.sort(key=lambda p: (-p["lines"], p["path_a"], p["path_b"]))
    return out


def diff_baseline(baseline: dict[str, Any], pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """বাংলা: baseline-এ না থাকা pair-ই নতুন (path-জোড়া+kind মিললেই পুরনো — line drift নিরর্থক)।"""
    known = {
        (p.get("repo_a"), p.get("path_a"), p.get("repo_b"), p.get("path_b"), p.get("kind"))
        for p in (baseline.get("pairs") or [])
    }
    return [p for p in pairs if (p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) not in known]




# Policy/reporting helpers live in mirror_pair_policy.py: this module is already a
# 1,470-line monolith and the new_code_budget_guard flags growth here.
domain_of_pair = _pair_policy.domain_of_pair
summarize_per_domain = _pair_policy.summarize_per_domain
build_inventory = _pair_policy.build_inventory


def classify_baseline(
    baseline: dict[str, Any], entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Verdict per baseline pair. Policy lives in mirror_pair_policy.py."""
    return _pair_policy.classify_baseline(baseline, entries, _date_today())


def unexplained_pairs(
    baseline: dict[str, Any], entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Only the pairs nothing justifies — the caller fails on these."""
    return _pair_policy.unexplained_pairs(baseline, entries, _date_today())


def _raw_cross_repo_reports(out_dir: Path) -> list[Path]:
    return [out_dir / f"xr-{kind}.json" for kind in ("exact", "ast")]


def _invalidate_scan_artifacts(paths: list[Path]) -> None:
    """বাংলা মন্তব্য (#1627): কেবল ঘোষিত output unlink; directory/অন্য ফাইল নয়।"""
    error: OSError | None = None
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            error = exc
    if error is not None:
        raise error  # cleanup ব্যর্থ হলে report-only PASS-ও গ্রহণযোগ্য নয়।


def _validate_scan_artifacts(outputs: list[Path], inputs: list[Path]) -> None:
    """বাংলা মন্তব্য: cleanup-এর আগেই input/output alias ও file-parent conflict রোধ।"""
    for i, output in enumerate(outputs):
        if output.is_symlink() or output.is_dir():
            raise ValueError(f"Artifact must be a regular file path: {output}")
        resolved = output.resolve()
        for other in [*inputs, *outputs[:i]]:
            target = other.resolve()
            if (resolved == target or resolved in target.parents or target in resolved.parents
                    or (output.exists() and other.exists() and output.samefile(other))):
                raise ValueError(f"Conflicting artifact/input paths: {output} and {other}")


def run_jscpd(scan_root: Path, out_dir: Path, min_lines: int, min_tokens: int, similarity: float) -> list[dict[str, Any]]:
    """বাংলা: shared resolver; প্রতিবার fresh দুই report, ব্যর্থ হলে কোনোটিই evidence নয়।"""
    # বাংলা: subprocess scan_root-এ চলে; relative output যেন সেখানে হারিয়ে না যায়।
    out_dir = out_dir.absolute()
    reports = _raw_cross_repo_reports(out_dir)
    complete = False
    try:
        _invalidate_scan_artifacts(reports)
        command_prefix = resolve_jscpd("jscpd", allow_npx=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        clones: list[dict[str, Any]] = []
        for kind, report in zip(("exact", "ast"), reports, strict=True):
            # বাংলা: আগের pass ভুলে অন্য pass-এর report লিখলেও তা fresh নয়।
            report.unlink(missing_ok=True)
            command = [
                *command_prefix,
                str(scan_root),
                "--reporters", "json",
                "--output", str(out_dir),
                "--report-name", f"xr-{kind}",
                "--min-lines", str(min_lines),
                "--min-tokens", str(min_tokens),
                "--ignore", XR_DEFAULT_IGNORES,
                "--kind", kind,
                "--similarity", str(similarity),
            ]
            result = subprocess.run(command, cwd=str(scan_root), check=False, capture_output=True, text=True)  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
            # বাংলা: 1 = clone threshold; 2+/signal fatal, JSON থাকলেও valid scan নয়।
            if result.returncode not in (0, 1) or not report.is_file():
                raise RuntimeError(f"jscpd failed to produce fresh {report.name} (exit {result.returncode})")
            try:
                payload = json.loads(report.read_text(encoding="utf-8"))
                if not isinstance(payload, dict) or not isinstance(payload.get("duplicates"), list):
                    raise ValueError("expected a duplicates array")
                clones.extend(_clone_from_jscpd(item, kind) for item in payload["duplicates"])
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise RuntimeError(f"Invalid jscpd report {report.name}: {exc}") from exc
        complete = True
        return clones
    finally:
        if not complete:
            _invalidate_scan_artifacts(reports)


def fetch_public_snapshot(repo: str, ref: str, workdir: Path) -> tuple[str, Path]:
    """Anonymous GitHub metadata + codeload tarball → workdir/public/। (সৎ ব্যর্থতায় exception)।"""
    # বাংলা মন্তব্য (#1615): explicit ref আগে; branch/tag API-তে এক path segment।
    selected_ref = ref
    if not selected_ref:
        meta = _get_json(f"https://api.github.com/repos/{repo}")
        if not isinstance(meta, dict):
            raise RuntimeError(f"public default branch metadata unavailable for {repo}")
        selected_ref = str(meta.get("default_branch") or "main")
    encoded_ref = urllib.parse.quote(selected_ref, safe="")
    head = _get_json(f"https://api.github.com/repos/{repo}/commits/{encoded_ref}")
    sha = head.get("sha") if isinstance(head, dict) else None
    # বাংলা মন্তব্য: GitHub commit API-র full SHA-1 object id; short ref নয়।
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        raise RuntimeError(f"public commit SHA unavailable or invalid for {repo}")
    # বাংলা মন্তব্য: metadata lookup-এর পরে branch নড়লেও একই commit download/report।
    tar_url = f"https://codeload.github.com/{repo}/tar.gz/{sha}"
    dest = workdir / "public-src.tar.gz"
    public_tree = workdir / "scan" / "public"
    try:
        with urllib.request.urlopen(tar_url, timeout=60) as resp, dest.open("wb") as fh:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            shutil.copyfileobj(resp, fh)
        with tarfile.open(dest, "r:gz") as archive:
            _extract_source_snapshot(archive, public_tree, strip_root=True)
    finally:
        dest.unlink(missing_ok=True)
    return sha, public_tree


def _get_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=30) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
        return json.loads(resp.read().decode("utf-8"))


def snapshot_private(root: Path, workdir: Path) -> Path:
    """`git archive HEAD` → workdir/scan/main/ (working-copy নয় — deterministic)।"""
    dest = workdir / "main-src.tar"
    main_tree = workdir / "scan" / "main"
    try:
        res = subprocess.run(["git", "archive", "HEAD", "-o", str(dest)], cwd=str(root), capture_output=True, text=True, check=False)  # nosec B607 B603 - argv resolved from repo layout/env-owned config, not raw user input  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
        if res.returncode != 0:
            raise RuntimeError(f"git archive failed: {res.stderr.strip()}")
        with tarfile.open(dest, "r") as archive:
            _extract_source_snapshot(archive, main_tree)
    finally:
        dest.unlink(missing_ok=True)
    return main_tree





def render_summary_markdown(
    public_repo: str,
    public_sha: str,
    cross: list[dict[str, Any]],
    new_pairs: list[dict[str, Any]],
    allowed_count: int,
    per_domain: dict[str, dict[str, int]] | None = None,
) -> str:
    lines = [
        "## 🧬 Cross-Repo Clone Watch (report-only)",
        f"- public snapshot: `{public_repo}@{public_sha[:12]}`",
        f"- cross-repo pairs: **{len(cross)}** | new since baseline: **{len(new_pairs)}** | allowlisted: {allowed_count}",
        "",
        "| Lines | Kind | supremeai | | supremeai-public | |",
        "|---:|---|---|---:|---|---:|",
    ]
    for p in cross[:25]:
        marker = " 🆕" if p in new_pairs else ""
        lines.append(
            f"| {p['lines']} | {p['kind']}{marker} | `{p['path_a']}` | {p['start_a']}-{p['end_a']} | `{p['path_b']}` | {p['start_b']}-{p['end_b']} |"
        )
    if len(cross) > 25:
        lines.append(f"| … | | {len(cross) - 25} more pairs in JSON report | | | |")
    if per_domain:
        lines += [
            "",
            "### ডোমেইন-ভিত্তিক breakdown (P1.1 ওয়েভ W1–W7 প্রগ্রেস মেট্রিক)",
            "",
            "| ডোমেইন | pairs | dup লাইন | allowlisted |",
            "|---|---:|---:|---:|",
        ]
        for dom, st in per_domain.items():
            lines.append(f"| {dom} | {st['pairs']} | {st['lines']} | {st['allowlisted']} |")
    return "\n".join(lines) + "\n"


def _run_cross_repo_scope(args: argparse.Namespace) -> int:
    """বাংলা (#1090): cross-repo স্কোপ — পুরনো detect_cross_repo_duplicates.main()-এর
    নির্ভিক্ত বহন; report-only default (--max-new unset) অক্ষত।"""
    root = Path.cwd().resolve()
    report_dir = args.report_dir or Path(tempfile.mkdtemp(prefix="xr-clones-"))
    artifacts = [report_dir / "cross-repo-clone-summary.json", *_raw_cross_repo_reports(report_dir)]
    if args.inventory_out:
        artifacts.append(args.inventory_out)
    try:
        _validate_scan_artifacts(artifacts, [args.baseline, args.allowlist])
    except (ValueError, OSError) as exc:
        print(f"::error::[cross-repo-clones] {exc}", file=sys.stderr)
        return 2

    complete = False
    workdir: Path | None = None
    try:
        _invalidate_scan_artifacts(artifacts)
        if not _ORG_RE.match(args.public_repo):
            print(f"::error::Refusing non-organization repo: {args.public_repo}", file=sys.stderr)
            return 2
        if not 0 < args.similarity <= 1:
            print("--similarity must be > 0 and <= 1", file=sys.stderr)
            return 2
        report_dir.mkdir(parents=True, exist_ok=True)
        baseline: dict[str, Any] = {"pairs": []}
        if args.baseline.exists():
            baseline = json.loads(args.baseline.read_text(encoding="utf-8"))

        entries, expired = load_allowlist(args.allowlist)
        for warning in expired:
            print(f"::warning::[cross-repo-clones] allowlist entry EXPIRED — treat as disallowed: {warning}", file=sys.stderr)

        workdir = Path(tempfile.mkdtemp(prefix="xr-work-"))
        try:
            public_sha, _public_tree = fetch_public_snapshot(args.public_repo, args.public_ref, workdir)
            snapshot_private(root, workdir)
            scan_root = workdir / "scan"
            scan_root.mkdir(exist_ok=True)
            clones = run_jscpd(scan_root, report_dir, args.min_lines, args.min_tokens, args.similarity)
        except (urllib.error.URLError, RuntimeError, OSError, tarfile.TarError) as exc:
            print(f"::warning::[cross-repo-clones] SKIPPED — source unavailable: {exc}", file=sys.stderr)
            print(f"[cross-repo-clones] SKIPPED (source unavailable): {exc}")
            return 0 if not args.no_online_skip else 1

        cross = classify_pairs(clones)
        allowed = [p for p in cross if pair_allowed(entries, p["repo_a"], p["path_a"], p["repo_b"], p["path_b"])]
        allowed_keys = {(p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) for p in allowed}
        candidate_new = [p for p in diff_baseline(baseline, cross) if (p["repo_a"], p["path_a"], p["repo_b"], p["path_b"], p["kind"]) not in allowed_keys]

        per_domain = summarize_per_domain(cross, allowed_keys)
        summary = {
            "generated_at": datetime.now(UTC).isoformat(),
            "public_repo": args.public_repo,
            "public_head_sha": public_sha,
            "baseline_ref": str(args.baseline),
            "cross_pair_count": len(cross),
            "allowlisted_pair_count": len(allowed),
            "new_pair_count": len(candidate_new),
            "new_pairs": candidate_new,
            "baseline_classification": classify_baseline(baseline, entries),
            "unexplained_baseline_pairs": unexplained_pairs(baseline, entries),
            "pairs": cross,
            "per_domain": per_domain,
        }
        if args.update_baseline:
            # বাংলা: baseline-regen লেন — বর্তমান pair-সেটই নতুন স্বাভাবিক-ভিত্তি।
            args.baseline.parent.mkdir(parents=True, exist_ok=True)
            args.baseline.write_text(
                json.dumps(
                    {
                        "schema": "cross-repo-clone-baseline/1",
                        "generated_at": summary["generated_at"],
                        "public_repo": args.public_repo,
                        "public_head_sha": public_sha,
                        "pair_count": len(cross),
                        "pairs": cross,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            print(f"[cross-repo-clones] baseline updated: {args.baseline} ({len(cross)} pairs)")
        (report_dir / "cross-repo-clone-summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.inventory_out:
            args.inventory_out.write_text(json.dumps(build_inventory(cross), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(step_summary).open("a", encoding="utf-8") as fh:
                fh.write(
                    render_summary_markdown(args.public_repo, public_sha, cross, candidate_new, len(allowed), per_domain)
                )

        print(
            f"[cross-repo-clones] public={args.public_repo}@{public_sha[:12]} pairs={len(cross)} "
            f"allowlisted={len(allowed)} new={len(candidate_new)}"
        )
        for p in candidate_new[:10]:
            print(f"  NEW {p['kind']} {p['lines']}L: {p['repo_a']}:{p['path_a']} ↔ {p['repo_b']}:{p['path_b']}")
            print(f"::warning file={p['path_a']},line={p['start_a']}::new cross-repo clone with {p['repo_b']}:{p['path_b']} ({p['lines']} lines)")

        # বাংলা মন্তব্য (#1627): verified threshold failure-ও fresh evidence রাখে।
        complete = True
        if args.max_new is not None and len(candidate_new) > args.max_new:
            print(
                "[cross-repo-clones] FAILED: new cross-repo clone pairs exceed --max-new; "
                "reuse the owning side or add an expiry-dated allowlist entry with a reason.",
                file=sys.stderr,
            )
            return 1
        # বাংলা (Batch 3a): baseline-এ থাকা = গ্রহণযোগ্য নয়। একটা pair চিরকাল
        # baseline-এ পড়ে থাকতে পারে যদি না কেউ জিজ্ঞেস করে "এর প্রহরী কে?"।
        # --fail-unexplained দিলে ব্যাখ্যাহীন pair-ই লাল করে, ঠিক .importlinter-এর
        # ignore_imports-এর মতো: ব্যতিক্রম ঘোষিত হতে হবে, চুপচাপ সহ্য নয়।
        if args.fail_unexplained:
            unexplained = unexplained_pairs(baseline, entries)
            if unexplained:
                total = sum(int(p.get("lines") or 0) for p in unexplained)
                print(
                    f"::error::[cross-repo-clones] {len(unexplained)} baseline pair(s) have no "
                    f"guard: {total} duplicated line(s) with no allowlist entry and no owner.",
                    file=sys.stderr,
                )
                for pair in unexplained[:10]:
                    print(f"  - {pair['path_a']} <-> {pair['path_b']} ({pair['lines']}L)", file=sys.stderr)
                print(
                    "  Fix: add an expiry-dated allowlist entry with a reason, or make one "
                    "side import the other.",
                    file=sys.stderr,
                )
                return 1
        print("[cross-repo-clones] report-only PASS" if args.max_new is None else "[cross-repo-clones] PASS")
        return 0
    finally:
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)
        if not complete:
            _invalidate_scan_artifacts(artifacts)


def build_similarity_report(root: Path, *, min_lines: int = 8, threshold: float = 0.9,
                            max_pairs: int = 20000, changed: set[str] | None = None,
                            registry: dict | None = None,
                            max_posting_hits: int | None = None, resume: dict | None = None,
                            basis: str = "body") -> dict:
    """বাংলা: existing Python AST + exact-file producer reuse; scores কখনো delete authority নয়।"""
    from ops.advanced_analysis import duplicate_logic_detector as logic
    from ops.quality import self_audit_scan as audit

    # বাংলা (#1102): default engine-এর একক উৎসে; repo/cross-repo CLI-তে AST engine import নয়।
    if max_posting_hits is None:
        max_posting_hits = logic.DEFAULT_MAX_POSTING_HITS
    if (not root.is_dir() or min_lines < 1 or not 0 < threshold <= 1
            or max_pairs < 1 or max_posting_hits < 1 or basis not in ("body", "interface")):
        raise ValueError("invalid similarity scan configuration")
    if registry is not None and not isinstance(registry, dict):
        raise ValueError("invalid mirror registry")
    entries = (registry or {}).get("entries", [])
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("invalid mirror registry")
    errors, funcs, normalized = [], [], defaultdict(list)
    imports = {}
    structural_needed = changed is None or any(
        path.endswith(".py") and not logic.is_test_file(path) for path in changed
    )
    files = list(audit.iter_files(root, (".py",), errors=errors)) if structural_needed else []
    for path in files:
        if logic.is_test_file(str(path.relative_to(root))):
            continue
        info = {}
        extracted, _ = logic.extract_functions_from_file(str(path), min_lines, errors=errors,
                                                        module_info=info)
        rel = path.relative_to(root).as_posix()
        imports[rel] = set(info.get("imports", []))
        if info.get("normalized_hash"):
            normalized[info["normalized_hash"]].append(rel)
        for func in extracted:
            func.file = rel
        funcs.extend(extracted)
    inventory = {}
    exact = [] if changed == set() else audit.scan_duplicates(root, errors=errors, inventory=inventory)
    # বাংলা (#1102): raw source/config/producer বদলালে cumulative checkpoint reuse নয়।
    identity = {"inventory": inventory, "min_lines": min_lines, "registry": registry or {},
                "review_date_basis": _date_today(),
                "producer": hashlib.sha256(Path(__file__).read_bytes() + Path(audit.__file__).read_bytes()).hexdigest()}
    input_identity = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    edges, stats = logic.indexed_similarity_pairs(
        funcs, threshold, max_pairs=max_pairs, max_posting_hits=max_posting_hits, changed=changed,
        resume=resume, input_identity=input_identity, basis=basis,
    )
    candidates = []
    for i, j, score in edges:
        a, b = funcs[i], funcs[j]
        reasons = ["human_review_required", "binding_normalization_not_behavior_proof"]
        if basis == "interface":
            reasons.append("same_declaration_not_runtime_compatibility")
        if Path(a.file).parent != Path(b.file).parent:
            reasons.append("different_contexts")
        if any(part in {"auth", "security", "authentication", "authorization"}
               for path in (a.file, b.file) for part in Path(path).parts):
            reasons.append("security_boundary_review")
        matches = []
        for entry in entries:
            consumer, source = entry.get("consumer", ""), entry.get("source_ssot", "")
            if (entry.get("kind") == "in-repo" and consumer and source
                and any(fnmatch.fnmatchcase(x, consumer) and fnmatch.fnmatchcase(y, source)
                        for x, y in ((a.file, b.file), (b.file, a.file)))):
                date = entry.get("review_date", "")
                matches.append({"id": entry.get("id"), "reason": entry.get("reason"),
                                "review_date": date, "review_overdue": not date or date < _date_today()})
        ia, ib = imports.get(a.file, set()), imports.get(b.file, set())
        candidates.append({
            "a": {"path": a.file, "name": a.qname, "line": a.line, "end_line": a.end_line},
            "b": {"path": b.file, "name": b.qname, "line": b.line, "end_line": b.end_line},
            "structural_fingerprint_equal": a.structural_hash == b.structural_hash,
            "dimensions": {"ordered_shingle_weighted_jaccard": round(score, 6) if basis == "body" else None,
                           "python_declared_interface_equal": bool(a.interface_hash and a.interface_hash == b.interface_hash),
                           "module_import_jaccard": len(ia & ib) / len(ia | ib) if ia | ib else None,
                           "semantic": None, "behavior": None},
            "intentional_registry": matches, "review_reasons": reasons,
            "action": "review_only", "automatic_consolidation_allowed": False,
        })
    candidates.sort(key=lambda c: (-(c["dimensions"]["ordered_shingle_weighted_jaccard"] or 0),
                                   c["a"]["path"], c["a"]["line"], c["b"]["path"], c["b"]["line"]))
    def relevant(group):
        return len(group) > 1 and (changed is None or bool(set(group) & changed))
    for error in errors:
        path = Path(error["path"])
        error["path"] = path.relative_to(root).as_posix()
    return {
        "schema": "similarity-advisory/1", "advisory_only": True,
        "source": "working_tree_not_attested_release",
        "checkpoint_trust": "local_corruption_checksum_not_authentication",
        "result_basis": "cumulative_same_input_batches",
        "languages": {"structural": ["Python"], "exact": list(audit.SRC_EXTS)},
        "scan_status": "PARTIAL" if errors or stats["budget_exhausted"] else "COMPLETE",
        "scope": "touching_changed_files" if changed is not None else "full_source",
        "change_verdict": "candidate_only_not_new_regression",
        "ranking_scope": "compared_pairs_only_not_global_top",
        "coverage": {"python_files_discovered": len(files), **stats, "errors": errors,
                     "lexical_scopes": "nested scopes kept literal (conservative false negatives)",
                     "interface_limits": "same name and declaration AST only; direct functions/methods; "
                                         "no type-comment resolution, import/base-class or generator behavior proof",
                     "excluded": "tests for structural; caches/build/vendor/symlinks for all"},
        "parameters": {"min_lines": min_lines, "threshold": threshold, "basis": basis,
                       "interface_matching": "exact_syntactic_declaration_not_runtime_compatibility",
                       "threshold_applies_to": "body_shingles_only",
                       "exact_file_min_bytes": 50, "threshold_calibrated": False},
        "semantic_analysis": {"status": "NOT_COMPUTED", "reason": "Offline structural/declaration evidence only; no semantic or behavior evaluation"},
        "exact_files": [group for group in exact if relevant(group)],
        "normalized_python_files": [group for group in normalized.values() if relevant(group)],
        "candidates": candidates,
    }


def _similarity_changed_files(base_ref: str, root: Path) -> set[str] | None:
    """বাংলা: working-tree evidence-এ committed/staged/unstaged/untracked সব পরিবর্তন।"""
    def git(*args):
        return _git_output(root, *args, text=False)

    top = git("rev-parse", "--show-toplevel")
    if top.returncode:
        return None
    repo = Path(os.fsdecode(top.stdout.rstrip(b"\r\n"))).resolve()
    committed = git("diff", "--no-relative", "--name-only", "-z", f"{base_ref}...HEAD", "--")
    if committed.returncode:
        committed = git("diff", "--no-relative", "--name-only", "-z", base_ref, "--")
    worktree = git("diff", "--no-relative", "--name-only", "-z", "HEAD", "--")
    untracked = git("ls-files", "--full-name", "--others", "--exclude-standard", "-z")
    if any(result.returncode for result in (committed, worktree, untracked)):
        return None
    changed = set()
    for result in (committed, worktree, untracked):
        for raw in result.stdout.split(b"\0"):
            if raw:
                try:
                    relative = (repo / os.fsdecode(raw)).relative_to(root)
                except ValueError:
                    continue
                changed.add(relative.as_posix())
    return changed


def _run_similarity_scope(args: argparse.Namespace) -> int:
    # বাংলা: owned report আগে invalidate; config/git/scan failure stale PASS রাখে না।
    output = (args.report_dir or Path(".cache/similarity-advisory")) / "similarity-summary.json"
    try:
        # বাংলা (#1102): same-file resume হলে bytes আগে পড়ি; ব্যর্থ load-তেও stale output মুছি।
        try:
            previous = json.loads(args.similarity_resume_from.read_text(encoding="utf-8")) if args.similarity_resume_from else None
        finally:
            output.unlink(missing_ok=True)
        resume = None
        if args.similarity_resume_from:
            if (not isinstance(previous, dict) or previous.get("schema") != "similarity-advisory/1"
                    or not isinstance(previous.get("coverage"), dict)):
                raise ValueError("invalid similarity checkpoint report")
            resume = previous["coverage"].get("checkpoint")
            if not isinstance(resume, dict):
                raise ValueError("similarity report has no resumable checkpoint")
        root = args.scan_root.resolve()
        changed = None
        if args.similarity_changed_only:
            changed = _similarity_changed_files(args.base_ref or default_base_ref(), root)
            if changed is None:
                raise ValueError("changed-file evidence unavailable")
        report = build_similarity_report(
            root, min_lines=args.min_lines, threshold=args.similarity, max_pairs=args.similarity_max_pairs,
            max_posting_hits=args.similarity_max_posting_hits, changed=changed,
            registry=json.loads(MIRROR_REGISTRY_PATH.read_text(encoding="utf-8")), resume=resume,
            basis=args.similarity_basis,
        )
        if changed is not None:
            report["coverage"]["changed_file_basis"] = "committed_staged_unstaged_untracked"
            report["coverage"]["changed_paths"] = len(changed)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[similarity-advisory] {report['scan_status']}: {len(report['candidates'])} candidate pairs; "
              f"semantic=NOT_COMPUTED; report={output}")
        return 2 if report["scan_status"] == "PARTIAL" else 0
    except (OSError, ValueError) as exc:
        print(f"[similarity-advisory] ERROR: {type(exc).__name__}; no complete evidence", file=sys.stderr)
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    """Scope dispatcher (#1090): এক ইঞ্জিন, দুই স্কোপ।

    repo (default) = same-repo duplicate-regression গেট; cross-repo =
    public-peer clone watch; both = দুটোই চালিয়ে সর্বোচ্চ exit code।
    """
    args = parse_args(argv)
    if args.scope == "similarity":
        return _run_similarity_scope(args)
    if not 0 < args.similarity <= 1:
        # বাংলা: cross-repo config rejection-ও পুরনো owned evidence invalidate করে।
        if args.scope in ("cross-repo", "both"):
            return _run_cross_repo_scope(args)
        print("--similarity must be > 0 and <= 1", file=sys.stderr)
        return 2
    rc = 0
    if args.scope in ("repo", "both"):
        rc = max(rc, _run_repo_scope(args))
    if args.scope in ("cross-repo", "both"):
        rc = max(rc, _run_cross_repo_scope(args))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())