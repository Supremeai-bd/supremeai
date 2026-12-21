"""Writer-conflict invariants — doc-driven, green on reality (#2077, C3).

বাংলা: `docs/ownership-table.md` হলো একমাত্র ownership নথি; এই suite সেটিকে
**সত্যের সাথে মেলায়** — (১) label writer-গুলো table-এ classified কি না,
(২) python-version একটাই উৎস (C2 চুক্তি), (৩) তিনটি approval ledger-এর
allowed-callers আসল import scan-এর সাথে মেলে কি না, (৪) env registry
self-consistent + wiring_atlas findings সবুজ + যা আজ লাল হত (fallback-chain
match) সেটি doc-এ TODO হিসেবে লেখা আছে। নতুন registry নেই — শুধু reuse।
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "ownership-table.md"
RUNTIME_GUARD = ROOT / "ops" / "ci" / "runtime_version_guard.py"
WIRING_ATLAS = ROOT / "ops" / "ops" / "wiring_atlas.py"
ENV_REGISTRY = ROOT / "ops" / "ci" / "env_registry.json"

# ── doc parsing ──────────────────────────────────────────────────────────────

_PATH_TOKEN = re.compile(r"`((?:[\w.-]+/)+[\w.-]+\.(?:py|yml|yaml|ts|json))`")


def _doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


def _doc_paths() -> set[str]:
    """সব ব্যাকটিক path-টোকেন doc-এ (classified-এর সমতুল্য)।"""
    return set(_PATH_TOKEN.findall(_doc_text()))


def _ledger_section(ledger_path: str) -> str:
    """### `<ledger_path>` … পরবর্তী ### / ## পর্যন্ত অংশ।"""
    text = _doc_text()
    start = text.find(f"### `{ledger_path}`")
    assert start != -1, f"doc-এ {ledger_path} সেকশন নেই"
    rest = text[start:]
    end = re.search(r"\n#{2,3} ", rest[1:])
    return rest[: end.start() + 1] if end else rest


def _owner_of(section: str) -> str:
    for line in section.splitlines():
        if "Owner" in line and line.lstrip().startswith("-"):
            m = re.search(r"`([^`]+)`", line)
            if m:
                return m.group(1)
    assert False, "সেকশনে owner লেখা নেই"


def _listed_paths(section: str) -> set[str]:
    return set(_PATH_TOKEN.findall(section))


# ── reality scanners ─────────────────────────────────────────────────────────

def _prod_py_files() -> list[Path]:
    out: list[Path] = []
    for root in ("apps/core", "apps/gateway", "ops", "infra"):
        for p in (ROOT / root).rglob("*.py"):
            s = p.relative_to(ROOT).as_posix()
            if "/tests/" in s or "/test_" in s or s.startswith("tests/"):
                continue
            out.append(p)
    return out


def _importers(patterns: tuple[str, ...], extra: tuple[str, ...] = ()) -> set[str]:
    found = set(extra)
    compiled = [re.compile(p) for p in patterns]
    for p in _prod_py_files():
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(c.search(text) for c in compiled):
            found.add(p.relative_to(ROOT).as_posix())
    return found


_LABEL_MUTATION_PATTERNS = tuple(
    re.compile(p)
    for p in (
        r"gh\s+label\s+(edit|create|delete|clone)",
        r"gh\s+api\s+[^\n]*labels",
        r"(remove-label|add-label)",
        r"issues/[^\n]*/labels",
        r"(PUT|PATCH)[^\n]*labels",
        r"removeLabel\(|addLabel\(",
    )
)

#: বাংলা (#2110): একমাত্র অনুমোদিত লেবেল-লেখক। এর **বাইরে** কোনো writer = violation।
#: এতদিন এই তালিকা ছিল শুধু detection — এখন এটাই invariant।
CANONICAL_LABEL_WRITER = "ops/ci/apply_label.py"


def _is_self_test_builder(path: Path) -> bool:
    """একটি ফাইল কি self-test-এর **আগে** fixture লিখছে (অর্থাৎ mutation নকল করছে)?

    বাংলা: `label_read_completeness_guard.py` নিজের self-test-এ একটা নকল workflow
    লেখে (`run: gh pr edit 1 --add-label "retired"`) — সেটা লেবেল লেখে না, লিখতে
    পারত কি না তা **মাপে**। আগে detector একে composer হিসেবে ধরে ownership table-এ
    classify করতে বাধ্য করত; সবাই তখন ওই ফাইলে *একটা* ব্যাখ্যা-লাইন রাখত। এখন
    ফাইল নিজেই দাবি করে `# label-writer-scan: self-test-builder`, আর ভুল-দাবি
    (mutation মূল কোডে আছে) ধরার জন্য নিচের চেক আছে।
    """
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    if "label-writer-scan: self-test-builder" not in text:
        return False
    # বাংলা: দাবিটা শুধু তখনই সত্য যদি ফাইলটি **আসলে কিছু লিখতে পারে** — কোনো
    # `subprocess`/HTTP ক্লায়েন্ট নেই = কোনো mutation-surface নেই (যেমন detector
    # যেটা শুধু workflow-টেক্সট পড়ে আর তার ডিটেকশন-প্যাটার্নে `--add-label` লেখা
    # আছে)। এটাই "নকল লেখা" আর "লেখার ক্ষমতা" আলাদা করার কাঁটাচামচ।
    if not re.search(r"^\s*(import|from)\s+(subprocess|requests|httpx|urllib)", text, re.MULTILINE):
        return True
    # বাংলা: দাবিটা সৎ কি না — mutation-প্যাটার্ন শুধু self-test ফাংশনের ভেতরে থাকতে হবে।
    # নাম ভিন্ন হতে পারে (`self_test`, `run_self_test`, `_self_test`), তাই shape-এ মিলাই।
    marker = re.search(r"^def \w*self_test\w*\(", text, re.MULTILINE)
    if not marker:
        return False
    before = text[: marker.start()]
    return not any(c.search(before) for c in _LABEL_MUTATION_PATTERNS)


def _label_mutators() -> set[str]:
    """Tight mutation-signal scan (guards/fixtures classify, কিন্তু লুকানো যায় না)।"""
    found: set[str] = set()
    skip = ("/tests/", "test_", ".venv", "node_modules")
    for root in ("scripts", ".github", "infrastructure/mcp-control-plane"):
        base = ROOT / root
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.suffix not in {".py", ".yml", ".yaml", ".ts"} or not p.is_file():
                continue
            s = p.relative_to(ROOT).as_posix()
            if any(k in s for k in skip):
                continue
            if _is_self_test_builder(p):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(c.search(text) for c in _LABEL_MUTATION_PATTERNS):
                found.add(s)
    return found


# ── 1. label set: writers ⊆ ownership table ─────────────────────────────────

def test_label_mutators_are_classified_in_ownership_table():
    assert DOC.exists(), "docs/ownership-table.md নেই (#2077)"
    classified = _doc_paths()
    mutators = _label_mutators()
    assert mutators, "scan শূন্য = detector ভাঙা — reality ধরা পড়ছে না"
    unclassified = sorted(mutators - classified)
    assert not unclassified, (
        "label writer পাওয়া গেছে যা ownership table-এ classified নয়: "
        f"{unclassified}"
    )


def test_workflows_never_mutate_labels_inline():
    """#2110: `.github/workflows/*.yml`-এ raw লেবেল লেখা = দুই writer, নীরব ব্যর্থতা।

    মাপা ক্ষতি (PR #2143, step `Release the owner-review hold…`):
        `gh api -X DELETE .../labels/hold:owner-review || true` → 403, step সবুজ,
    লেবেল থেকে গেল; "Owner Review Hold" আলাদা ইনলাইন POST-এ 403 খেয়ে PR-এ
    `hold:ci-failed` বসাল — অর্থাৎ লেবেল-বাগ "CI ব্যর্থ" নাম নিল। একটাই পথ
    (`ops/ci/apply_label.py`) এবং শূন্য `|| true` — এটাই চুক্তি।
    """
    offenders: list[str] = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text(encoding="utf-8", errors="ignore")
        for pattern in _LABEL_MUTATION_PATTERNS:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                offenders.append(f"{wf.name}:{line}: {match.group(0)}")
    assert not offenders, (
        "workflow-এ ইনলাইন লেবেল লেখা (#2110 bypass) — "
        f"`python3 ops/ci/apply_label.py` ব্যবহার করুন: {offenders}"
    )


_SILENT_FAILURE = re.compile(r"\|\|\s*true|2>\s*/dev/null\s*(;|$|\|)")

#: বাংলা (#2110): যে লেভেলে *নীরব* ব্যর্থতা মানেই ভুল লেবেল-অবস্থা। এখানে ডিফল্ট
#: `check=False` থাকলে বুঝতে হবে call-site তাতে সম্মত (আগেই fail-closed করছে বা
#: স্কিপ-ই কাঙ্ক্ষিত), নাহলে সেটা invariant ভাঙে।
_LABEL_WRITER_FILES = (
    "ops/ci/owner_approval.py",
    "ops/ci/sync_pr_queue_labels.py",
    "ops/ci/label_github_io.py",
    "ops/ci/apply_label.py",
)


def test_label_writes_never_fail_silently():
    """#2110: `|| true`/`2>/dev/null`/ব্যাখ্যাহীন `check=False` = লেবেল-বাগ লুকানো।

    মাপা (PR #2143): hold-release ধাপ 403 খেয়ে `|| true`-তে সবুজ, লেবেল থেকে
    গেল, পরে অন্যখানে `hold:ci-failed` — অর্থাৎ "লেবেল লেখা যায়নি" আসলে
    "CI fail" নামে বেরিয়েছে। এই টেস্টেই সেই শ্রেণিটি লক থাকবে।
    """
    offenders: list[str] = []
    for rel in _LABEL_WRITER_FILES:
        path = ROOT / rel
        assert path.is_file(), f"{rel} নেই — তালিকা বাসি"
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            if not _LABEL_MUTATION_PATTERNS[0].search(line) and "labels" not in line:
                continue
            if _SILENT_FAILURE.search(line):
                offenders.append(f"{rel}:{line_no}: {line.strip()[:90]}")
    assert not offenders, (
        "লেবেল-লেখায় নীরব ব্যর্থতা (#2110): "
        f"`|| true`/`2>/dev/null` সরান, ব্যর্থতা লাল হোক — {offenders}"
    )


def test_the_canonical_label_writer_exists_and_self_tests():
    """একমাত্র writer থাকলে তার নিজের চুক্তি-পরীক্ষাও থাকতে হবে (offline)।"""
    writer = ROOT / CANONICAL_LABEL_WRITER
    assert writer.is_file(), f"{CANONICAL_LABEL_WRITER} নেই — #2110-এর একমাত্র পথ"
    result = subprocess.run(  # nosec B603 - static pytest-run argv
        [sys.executable, str(writer), "self-test"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_every_path_in_the_table_exists():
    missing = sorted(p for p in _doc_paths() if not (ROOT / p).exists())
    assert not missing, f"ownership table-এ অনুপস্থিত path: {missing}"


# ── 2. python version: single source (reuse runtime_version_guard) ──────────

def test_python_version_single_source_holds():
    result = subprocess.run(
        [sys.executable, str(RUNTIME_GUARD)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout

    offenders: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            if "PYTHON_VERSION" in line or "python-setup" in line:
                continue
            if "python-version" in line:
                offenders.append(f"{path.name}:{lineno}: {line.strip()}")
    assert offenders == [], f"inline python-version copies returned: {offenders}"
    assert (ROOT / ".python-version").exists(), "CI single source নেই"


# ── 3. approval ledgers: doc mapping ↔ imports ──────────────────────────────

_LEDGERS: dict[str, tuple[str, ...]] = {
    "apps/core/models/pending_tasks.py": (
        r"from (?:apps\.)?core\.models\.pending_tasks\b",
        r"from models\.pending_tasks\b",
        r"from (?:apps\.)?core\.models import pending_tasks\b",
        r"from models import pending_tasks\b",
        r"import (?:apps\.)?core\.models\.pending_tasks\b",
        r"import models\.pending_tasks\b",
    ),
    "apps/core/adaptive_engine/_store.py": (
        r"from (?:apps\.)?core\.adaptive_engine\._store\b",
        r"from (?:apps\.)?core\.adaptive_engine import _store\b",
        r"from adaptive_engine\._store\b",
        r"from adaptive_engine import _store\b",
        r"import (?:apps\.)?core\.adaptive_engine\._store\b",
    ),
    "apps/core/services/hitl/hitl_ledger.py": (
        r"from (?:apps\.)?core\.services\.hitl\b",
        r"from services\.hitl\b",
        r"from (?:apps\.)?core\.services import hitl\b",
        r"import (?:apps\.)?core\.services\.hitl\b",
        r"import services\.hitl\b",
    ),
}
# hitl package-এর ভেতরের relative importও jurisdiction-এর অংশ:
_HITL_PACKAGE_FILES = tuple(
    p.relative_to(ROOT).as_posix()
    for p in sorted((ROOT / "apps" / "core" / "services" / "hitl").glob("*.py"))
    if "/tests/" not in str(p)
)


def test_approval_ledger_jurisdiction_matches_imports():
    for ledger, patterns in _LEDGERS.items():
        extra = _HITL_PACKAGE_FILES if ledger.startswith("apps/core/services/hitl") else ()
        importers = _importers(patterns, extra=extra)
        section = _ledger_section(ledger)
        listed = _listed_paths(section)
        owner = _owner_of(section)

        unlisted = sorted(importers - listed)
        assert not unlisted, f"{ledger}: import করে কিন্তু doc-এ নেই: {unlisted}"
        assert owner in importers, (
            f"{ledger}: doc owner `{owner}` আসল importer নয় — jurisdiction মিথ্যা"
        )
        assert owner in listed


def test_ledger_sections_cover_the_three_ledgers():
    text = _doc_text()
    for ledger in _LEDGERS:
        assert f"### `{ledger}`" in text, f"doc-এ সেকশন নেই: {ledger}"


# ── 4. env: registry self-consistency + atlas findings + documented TODO ────

def test_env_registry_is_self_consistent():
    reg = json.loads(ENV_REGISTRY.read_text(encoding="utf-8"))
    violations: list[str] = []
    for name, meta in reg.items():
        if not isinstance(meta, dict):
            continue
        if meta.get("is_alias"):
            canonical = meta.get("canonical")
            if canonical not in reg:
                violations.append(f"{name} → {canonical} (canonical অনুপস্থিত)")
        elif meta.get("canonical") not in (None, name):
            violations.append(f"{name} → {meta.get('canonical')} (non-alias canonical)")
    assert not violations, violations


def test_wiring_atlas_findings_are_green():
    result = subprocess.run(
        [sys.executable, str(WIRING_ATLAS), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_env_fallback_chain_gap_is_documented_as_todo():
    """যা আজ লাল হত — সেটি doc-এ TODO (assert করা হয় না, #2077 চুক্তি)।"""
    text = _doc_text()
    assert "TODO (would fail today" in text, (
        "fallback-chain মিলানো assertion আজ লাল হবে — সেটি doc-এ TODO হিসেবে "
        "থাকতে হবে, suite-এ নয়"
    )
    assert "env_registry.json" in text
