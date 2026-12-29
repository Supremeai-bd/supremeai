#!/usr/bin/env python3
"""Finding -> guard-test draft generator (Decepticon vaccine loop, lite).

বাংলা: Decepticon-এর Attack -> Defend -> Verify loop-এর lite adaptation।
সরাসরি exploit/patch স্বয়ংক্রিয় করা নয় — একটি finding (security audit,
sentinel alert, অথবা manual report) থেকে একটি *draft* guard test তৈরি
করা, যা human review করে আলাদা PR হিসেবে land করবে। Generator কখনো
code commit/push করে না এবং target code execute করে না; generated test
stdlib-only এবং compilable হতে হবে — সেটাই এই টুলের contract।

GuardTestGenFinding input (JSON, দুটি shape গৃহীত):
  1. Canonical: {"schema": "supremeai-finding/1", "id": ..., "title": ...,
     "category": "forbidden-pattern"|"import-ban"|"required-symbol"|
                 "metric-anomaly"|"custom", "severity": ...,
     "location": {"path": ...}, "pattern": ..., "module": ...,
     "symbol": ..., "metric": ..., "evidence": ..., "invariant": ...}
  2. Sentinel Alert (apps/core/agents/sentinel_agent.Alert asdict):
     {"service", "severity", "message", "details": {"anomalies": [...]},
      "triggered_at"} -> metric-anomaly finding-এ map হয়।

Usage:
  python3 ops/ops/guard_test_gen.py --finding finding.json [--out DIR]
  python3 ops/ops/guard_test_gen.py --finding finding.json --stdout
  python3 ops/ops/guard_test_gen.py --self-test
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "supremeai-finding/1"
CATEGORIES = (
    "forbidden-pattern",
    "import-ban",
    "required-symbol",
    "metric-anomaly",
    "custom",
)


@dataclass(frozen=True)
class GuardTestGenFinding:
    finding_id: str
    title: str
    category: str
    severity: str = "medium"
    path: str = ""  # repo-relative target file/dir (scan templates)
    pattern: str = ""  # regex (forbidden-pattern)
    module: str = ""  # banned module; "" => star-import ban (import-ban)
    symbol: str = ""  # required symbol tail match (required-symbol)
    metric: str = ""  # metric name (metric-anomaly)
    service: str = ""
    evidence: str = ""
    invariant: str = ""


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)[:60].strip("_")
    return slug or "finding"


def _severity_text(value: object) -> str:
    if isinstance(value, Mapping) and "value" in value:
        value = value["value"]
    raw = getattr(value, "value", value)
    text = str(raw).strip().lower() if raw is not None else ""
    return text or "medium"


def _alert_to_finding(raw: Mapping) -> GuardTestGenFinding:
    details = raw.get("details") if isinstance(raw.get("details"), Mapping) else {}
    anomalies = details.get("anomalies") if isinstance(details, Mapping) else None
    metric = "latency"
    if isinstance(anomalies, list) and anomalies and isinstance(anomalies[0], Mapping):
        candidate = anomalies[0].get("metric")
        if isinstance(candidate, str) and candidate:
            metric = candidate
    service = str(raw.get("service") or "unknown")
    score = details.get("health_score") if isinstance(details, Mapping) else None
    evidence_parts = [f"sentinel alert for service {service}"]
    if score is not None:
        evidence_parts.append(f"health_score={score}")
    if isinstance(anomalies, list) and anomalies:
        evidence_parts.append(f"anomalies={anomalies[:3]}")
    return GuardTestGenFinding(
        finding_id=f"SENTINEL-{slugify(service)}-{slugify(str(raw.get('message') or 'alert'))[:24]}",
        title=str(raw.get("message") or f"Sentinel alert: {service}"),
        category="metric-anomaly",
        severity=_severity_text(raw.get("severity")),
        metric=metric,
        service=service,
        evidence="; ".join(evidence_parts),
        invariant=(
            "SentinelAnomalyDetector.detect flags a synthetic spike "
            "(z > 2.0) and stays quiet for an in-control value."
        ),
    )


def normalize_finding(raw: object) -> GuardTestGenFinding:
    """Canonical finding JSON or sentinel Alert dict -> Finding.

    Raises ValueError with a human-actionable message on any other shape —
    a wrong-template draft is worse than no draft.
    """
    if not isinstance(raw, Mapping):
        raise ValueError("finding must be a JSON object")
    if raw.get("schema") == SCHEMA or "category" in raw or "title" in raw:
        category = str(raw.get("category") or "custom").strip().lower()
        if category not in CATEGORIES:
            raise ValueError(
                f"unknown category {category!r}; expected one of {', '.join(CATEGORIES)}"
            )
        title = str(raw.get("title") or "").strip()
        finding_id = str(raw.get("id") or slugify(title) or "finding").strip()
        location = raw.get("location") if isinstance(raw.get("location"), Mapping) else {}
        path = str(raw.get("path") or location.get("path") or "")
        if category in ("forbidden-pattern", "import-ban", "required-symbol") and not path:
            raise ValueError(f"category {category!r} requires location.path")
        if category == "forbidden-pattern" and not str(raw.get("pattern") or ""):
            raise ValueError("category 'forbidden-pattern' requires a regex 'pattern'")
        if category == "required-symbol" and not str(raw.get("symbol") or ""):
            raise ValueError("category 'required-symbol' requires 'symbol'")
        return GuardTestGenFinding(
            finding_id=finding_id,
            title=title or finding_id,
            category=category,
            severity=_severity_text(raw.get("severity")),
            path=path,
            pattern=str(raw.get("pattern") or ""),
            module=str(raw.get("module") or ""),
            symbol=str(raw.get("symbol") or ""),
            metric=str(raw.get("metric") or ""),
            service=str(raw.get("service") or ""),
            evidence=str(raw.get("evidence") or ""),
            invariant=str(raw.get("invariant") or ""),
        )
    if {"service", "severity", "message"} <= set(raw):
        return _alert_to_finding(raw)
    raise ValueError(
        "unrecognized finding shape: expected schema "
        f"{SCHEMA!r} (with title/category) or a sentinel Alert "
        "{service, severity, message, details}"
    )


_PROLOGUE_ROOT = '''

def _repo_root() -> Path:
    """Locate the repo root (env override, else walk up to .git/pyproject)."""
    import os

    override = os.environ.get("SUPREMEAI_REPO_ROOT")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists() or (parent / "pyproject.toml").exists():
            return parent
    return here.parents[1]


def _targets() -> list[Path]:
    target = _repo_root() / __PATH_REPR__
    if target.is_dir():
        return sorted(target.rglob("*.py"))
    return [target]


def _read(path: Path) -> str:
    assert path.is_file(), f"finding target missing (stale path?): {path}"
    return path.read_text(encoding="utf-8", errors="replace")
'''

_BODY_FORBIDDEN = '''

def test_no_forbidden_pattern():
    pattern = re.compile(__PATTERN_REPR__)
    hits: list[str] = []
    for path in _targets():
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            if pattern.search(line):
                rel = path.relative_to(_repo_root())
                hits.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    assert not hits, (
        "Guard regression for __FINDING_ID__: forbidden pattern present:\\n"
        + "\\n".join(hits[:20])
    )
'''

_BODY_IMPORT_BAN = '''

def test_no_banned_imports():
    banned = __MODULE_REPR__
    hits: list[str] = []
    for path in _targets():
        rel = path.relative_to(_repo_root())
        try:
            tree = ast.parse(_read(path), filename=str(path))
        except SyntaxError as exc:
            hits.append(f"{rel}: unparseable ({exc})")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if banned and (alias.name == banned or alias.name.startswith(banned + ".")):
                        hits.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if banned and (module == banned or module.startswith(banned + ".")):
                    hits.append(f"{rel}:{node.lineno}: from {module} import ...")
                if not banned and any(a.name == "*" for a in node.names):
                    hits.append(f"{rel}:{node.lineno}: from {module} import *")
    assert not hits, (
        "Guard regression for __FINDING_ID__: banned import present:\\n"
        + "\\n".join(hits[:20])
    )
'''

_BODY_REQUIRED = '''

def test_required_symbol_present():
    tail = __SYMBOL_REPR__.rsplit(".", 1)[-1]
    for path in _targets():
        try:
            tree = ast.parse(_read(path), filename=str(path))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == tail:
                return
            if isinstance(node, ast.Attribute) and node.attr == tail:
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name == tail:
                    return
    raise AssertionError(
        f"Guard regression for __FINDING_ID__: required symbol "
        f"{__SYMBOL_REPR__!r} not found under {__PATH_REPR__!r} "
        "(tighten this draft if a name match is too loose)"
    )
'''

_BODY_METRIC = '''

def test_detector_flags_synthetic_spike():
    sentinel = pytest.importorskip(
        "core.agents.sentinel_agent",
        reason="sentinel module unavailable in this environment",
    )
    baseline = [10.0, 11.0, 9.0, 10.0, 11.0, 9.0, 10.0, 11.0, 9.0, 10.0]
    is_anomaly, z_score = sentinel.SentinelAnomalyDetector.detect(
        __METRIC_REPR__, 25.0, baseline
    )
    assert is_anomaly and z_score > 2.0


def test_detector_quiet_in_control():
    sentinel = pytest.importorskip(
        "core.agents.sentinel_agent",
        reason="sentinel module unavailable in this environment",
    )
    baseline = [10.0, 11.0, 9.0, 10.0, 11.0, 9.0, 10.0, 11.0, 9.0, 10.0]
    is_anomaly, _z = sentinel.SentinelAnomalyDetector.detect(
        __METRIC_REPR__, 10.2, baseline
    )
    assert not is_anomaly
'''

_BODY_CUSTOM = '''

def test_guard_stub():
    pytest.skip(
        "DRAFT STUB for __FINDING_ID__: encode the invariant in a real "
        "assertion before landing this test"
    )
'''

_BODIES = {
    "forbidden-pattern": _BODY_FORBIDDEN,
    "import-ban": _BODY_IMPORT_BAN,
    "required-symbol": _BODY_REQUIRED,
    "metric-anomaly": _BODY_METRIC,
    "custom": _BODY_CUSTOM,
}


def _one_line(text: str) -> str:
    return " ".join(str(text).split())[:200]


def render_guard_test(finding: GuardTestGenFinding) -> tuple[str, str]:
    """(filename, source) for the draft guard test. Source always compiles."""
    filename = f"test_guard_{slugify(finding.finding_id)}.py"
    needs_path = finding.category in ("forbidden-pattern", "import-ban", "required-symbol")
    imports = ["from __future__ import annotations", ""]
    if finding.category in ("import-ban", "required-symbol"):
        imports.append("import ast")
    if finding.category == "forbidden-pattern":
        imports.append("import re")
    if finding.category == "metric-anomaly" or finding.category == "custom":
        imports.append("import pytest")
    if needs_path:
        imports.append("from pathlib import Path")
    header = "\n".join(
        [
            "# AUTO-GENERATED DRAFT — review and tighten before landing.",
            f"# GuardTestGenFinding: {finding.finding_id} (severity: {finding.severity}, "
            f"category: {finding.category})",
            f"# Title: {_one_line(finding.title)}",
            f"# Evidence: {_one_line(finding.evidence) or '(none supplied)'}",
            f"# Invariant: {_one_line(finding.invariant) or '(none supplied)'}",
            "# Generated by ops/ops/guard_test_gen.py — Decepticon vaccine "
            "loop (lite): Attack -> Defend -> Verify.",
            "",
        ]
    )
    source = header + "\n".join(imports) + "\n"
    if needs_path:
        source += _PROLOGUE_ROOT
    source += _BODIES[finding.category]
    replacements = {
        "__FINDING_ID__": finding.finding_id,
        "__PATH_REPR__": repr(finding.path),
        "__PATTERN_REPR__": repr(finding.pattern),
        "__MODULE_REPR__": repr(finding.module),
        "__SYMBOL_REPR__": repr(finding.symbol),
        "__METRIC_REPR__": repr(finding.metric or "latency"),
    }
    for token, value in replacements.items():
        source = source.replace(token, value)
    return filename, source


def render_summary(finding: GuardTestGenFinding) -> str:
    """Markdown Attack/Defend/Verify note that travels with the draft."""
    filename = f"test_guard_{slugify(finding.finding_id)}.py"
    target = finding.path or finding.service or "(no target)"
    return (
        f"# Guard-test draft — {finding.finding_id}: {finding.title}\n\n"
        f"- Severity: {finding.severity} · Category: `{finding.category}` · "
        f"Target: `{target}`\n"
        f"- Invariant: {finding.invariant or '(none supplied — fill in before landing)'}\n\n"
        "## Attack (the finding)\n\n"
        f"{finding.evidence or '(no evidence supplied)'}\n\n"
        "## Defend (the generated guard)\n\n"
        f"`{filename}` asserts the invariant above. Review it like any other "
        "test: tighten locators (paths, patterns, symbol matches) to the "
        "real regression you fear, and delete lucky-but-loose matches.\n\n"
        "## Verify\n\n"
        "1. Run it against the current tree — it must PASS:\n"
        f"   `python3 -m pytest tests/{filename} -q`\n"
        "2. Mutation check: temporarily reintroduce the bad pattern/commit "
        "the violation in a scratch copy — the guard must FAIL. Restore.\n"
        "3. Run the neighbouring suite you touched and confirm no regressions.\n\n"
        "## Landing\n\n"
        "- Move the draft under `tests/` (or the owning suite), rename if "
        "needed, and open a normal PR referencing this finding id.\n"
        "- This generator never commits, pushes, or opens PRs — landing is "
        "always a human decision.\n"
    )


def _self_test() -> bool:
    samples = [
        GuardTestGenFinding("T-1", "bad pattern", "forbidden-pattern", path="apps/x.py",
                pattern=r"eval\(", evidence="e", invariant="no eval"),
        GuardTestGenFinding("T-2", "star imports", "import-ban", path="apps/core"),
        GuardTestGenFinding("T-3", "banned module", "import-ban", path="a.py", module="os.path"),
        GuardTestGenFinding("T-4", "must exist", "required-symbol", path="a.py",
                symbol="resolve_ingest_url"),
        GuardTestGenFinding("T-5", "spike", "metric-anomaly", metric="latency", service="brain"),
        GuardTestGenFinding("T-6", "stub", "custom"),
    ]
    ok = True
    for finding in samples:
        filename, source = render_guard_test(finding)
        try:
            compile(source, filename, "exec")
        except SyntaxError as exc:  # pragma: no cover - self-test guards this
            print(f"SELF-TEST FAIL {finding.finding_id}: {exc}")
            ok = False
    slug_ok = slugify("Weird ID/with spaces!") == "weird_id_with_spaces"
    print("SELF-TEST " + ("ALL PASS" if ok and slug_ok else "FAIL"))
    return ok and slug_ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a draft guard test from a finding JSON "
        "(Decepticon vaccine loop, lite)."
    )
    parser.add_argument("--finding", help="Path to finding JSON (canonical or sentinel Alert)")
    parser.add_argument("--out", default="guard_drafts", help="Output directory (default: guard_drafts)")
    parser.add_argument("--stdout", action="store_true", help="Print the test source; write nothing")
    parser.add_argument("--force", action="store_true", help="Overwrite existing outputs")
    parser.add_argument("--self-test", action="store_true", help="Run contract verification self-test")
    args = parser.parse_args(argv)

    if args.self_test:
        return 0 if _self_test() else 1
    if not args.finding:
        parser.error("--finding is required (or use --self-test)")

    try:
        raw = json.loads(Path(args.finding).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"guard_test_gen: cannot read finding: {exc}", file=sys.stderr)
        return 2
    try:
        finding = normalize_finding(raw)
    except ValueError as exc:
        print(f"guard_test_gen: {exc}", file=sys.stderr)
        return 2

    filename, source = render_guard_test(finding)
    if args.stdout:
        print(source)
        return 0

    out_dir = Path(args.out)
    summary_name = f"FINDING-{slugify(finding.finding_id).upper()}.md"
    outputs = {filename: source, summary_name: render_summary(finding)}
    if not args.force:
        for name in outputs:
            if (out_dir / name).exists():
                print(
                    f"guard_test_gen: refusing to overwrite {out_dir / name} (use --force)",
                    file=sys.stderr,
                )
                return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        (out_dir / name).write_text(content, encoding="utf-8")
        print(f"wrote {out_dir / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
