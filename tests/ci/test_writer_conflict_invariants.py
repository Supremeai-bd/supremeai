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
RUNTIME_GUARD = ROOT / "scripts" / "ci" / "runtime_version_guard.py"
WIRING_ATLAS = ROOT / "scripts" / "ops" / "wiring_atlas.py"
ENV_REGISTRY = ROOT / "scripts" / "ci" / "env_registry.json"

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
    for root in ("core", "gateway", "scripts", "infrastructure"):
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
    "core/models/pending_tasks.py": (
        r"from core\.models\.pending_tasks\b",
        r"from models\.pending_tasks\b",
        r"from core\.models import pending_tasks\b",
        r"from models import pending_tasks\b",
        r"import core\.models\.pending_tasks\b",
        r"import models\.pending_tasks\b",
    ),
    "core/adaptive_engine/_store.py": (
        r"from core\.adaptive_engine\._store\b",
        r"from core\.adaptive_engine import _store\b",
        r"from adaptive_engine\._store\b",
        r"from adaptive_engine import _store\b",
        r"import core\.adaptive_engine\._store\b",
    ),
    "core/services/hitl/hitl_ledger.py": (
        r"from core\.services\.hitl\b",
        r"from services\.hitl\b",
        r"from core\.services import hitl\b",
        r"import core\.services\.hitl\b",
        r"import services\.hitl\b",
    ),
}
# hitl package-এর ভেতরের relative importও jurisdiction-এর অংশ:
_HITL_PACKAGE_FILES = tuple(
    p.relative_to(ROOT).as_posix()
    for p in sorted((ROOT / "core" / "services" / "hitl").glob("*.py"))
    if "/tests/" not in str(p)
)


def test_approval_ledger_jurisdiction_matches_imports():
    for ledger, patterns in _LEDGERS.items():
        extra = _HITL_PACKAGE_FILES if ledger.startswith("core/services/hitl") else ()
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
