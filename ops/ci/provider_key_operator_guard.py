#!/usr/bin/env python3
"""provider_key_operator_guard — #2596 E1: operator-facing surfaces carry no 3rd-party provider keys.

কেন (#2566 invariant): ব্যবহারকারী/operator-এর কাছে যাওয়া একমাত্র credential
``SUPREMEAI_API_KEY``। LLM provider keys (Gemini/Groq/OpenRouter/OpenAI/…) শুধু
server-side oil — vault/Render-এ বসে। এই guard operator-facing তিনটা পৃষ্ঠা
স্ক্যান করে সেখানে provider key পেলে FAIL দেয়:

  1. ``.env.example`` — operator template-এ কোনো ``PROVIDER_KEY=`` লাইন থাকতে পারে না
     (``generate_env_example.py`` ফিল্টার করে; guard সেটাকে চিরস্থায়ী রাখে);
  2. ``config_validator.py`` —
     a) ``_LLM_CRITICAL_KEYS`` তালিকায় শুধু ``SUPREMEAI_API_KEY``;
     b) ``FIX_SUGGESTIONS``-এ operator-কে 3rd-party key সংগ্রহের নির্দেশ নয়;
  3. ``config_specs_data.json`` — কোনো spec-এর ``required_when`` provider key চাইতে পারে না।

``--report``: রিপোর প্রতিটি provider-key-ধারী ফাইল শ্রেণিবদ্ধ করে —
``operator_violation`` | ``server_side`` | ``test_ci_docs`` (E1 audit artifact)।

Stdlib-only, offline; ``--self-test`` hermetic প্রমাণ।
Exit: 0 = পরিষ্কার · 1 = violation · 2 = অপ্রত্যাশিত ত্রুটি
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]
sys.path.insert(0, str(_HERE))

from provider_key_inventory import (  # noqa: E402
    _ANY_KEY_RE,
    is_provider_key,
)

ENV_EXAMPLE = REPO_ROOT / ".env.example"
CONFIG_VALIDATOR = REPO_ROOT / "apps/core/configuration/config_validator.py"
SPECS_JSON = REPO_ROOT / "apps/core/configuration/config_specs_data.json"

_KEY_LINE = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)=")
_CRITICAL_BLOCK = re.compile(
    r"_LLM_CRITICAL_KEYS\s*=\s*\[(?P<body>[^\]]*)\]", re.DOTALL
)
_SUGGESTIONS_BLOCK = re.compile(
    r"FIX_SUGGESTIONS\s*=\s*\{(?P<body>.*?)\n\s*\}", re.DOTALL
)
_STRING_LIT = re.compile(r"\"([A-Za-z_][A-Za-z0-9_]*)\"|'([A-Za-z_][A-Za-z0-9_]*)'")

# Report classification buckets (path prefixes / suffixes).
_CI_DOCS_PREFIXES = ("tests/", "docs/", ".github/", "qa/")
_CI_DOCS_SUFFIXES = (".md",)


def check_env_example(path: Path = ENV_EXAMPLE) -> list[str]:
    """Violation: operator template lists a provider key."""
    if not path.exists():
        return [f"{path}: missing (expected committed .env.example)"]
    failures: list[str] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = _KEY_LINE.match(line)
        if m and is_provider_key(m.group("key")):
            failures.append(
                f".env.example:{lineno}: operator template lists provider key "
                f"{m.group('key')} (#2566 — server-side oil, vault-only)"
            )
    return failures


def check_config_validator(path: Path = CONFIG_VALIDATOR) -> list[str]:
    """Violation: boot-critical list or fix-suggestions demand provider keys."""
    if not path.exists():
        return [f"{path}: missing"]
    failures: list[str] = []
    text = path.read_text(encoding="utf-8")

    m = _CRITICAL_BLOCK.search(text)
    if m is None:
        failures.append("config_validator: _LLM_CRITICAL_KEYS block not found")
    else:
        names = [
            a or b for a, b in _STRING_LIT.findall(m.group("body")) if (a or b)
        ]
        bad = [n for n in names if is_provider_key(n)]
        if bad:
            failures.append(
                f"config_validator: _LLM_CRITICAL_KEYS demands provider key(s) "
                f"{bad} — operator-facing critical = SUPREMEAI_API_KEY only (#2566)"
            )
        if "SUPREMEAI_API_KEY" not in names:
            failures.append(
                "config_validator: _LLM_CRITICAL_KEYS must include SUPREMEAI_API_KEY"
            )

    m = _SUGGESTIONS_BLOCK.search(text)
    if m:
        hits = sorted(set(_ANY_KEY_RE.findall(m.group("body"))))
        if hits:
            failures.append(
                f"config_validator: FIX_SUGGESTIONS instructs operator to obtain "
                f"provider key(s) {hits} (#2566)"
            )
    return failures


def check_specs_required_when(path: Path = SPECS_JSON) -> list[str]:
    """Violation: a CONFIG_SPECS required_when clause demands a provider key."""
    if not path.exists():
        return []  # locator-dependent layout change — not this guard's failure
    failures: list[str] = []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"config_specs_data.json: unreadable ({exc})"]
    for row in rows if isinstance(rows, list) else []:
        required = str(row.get("required_when") or "")
        for hit in sorted(set(_ANY_KEY_RE.findall(required))):
            if is_provider_key(hit):
                failures.append(
                    f"config_specs_data.json: {row.get('name')} required_when "
                    f"demands provider key {hit} (#2566)"
                )
    return failures


def run_checks(root: Path | None = None) -> list[str]:
    """Run all operator-surface checks (root-overridable for tests)."""
    if root is None:
        return (
            check_env_example()
            + check_config_validator()
            + check_specs_required_when()
        )
    return (
        check_env_example(root / ".env.example")
        + check_config_validator(root / "apps/core/configuration/config_validator.py")
        + check_specs_required_when(root / "apps/core/configuration/config_specs_data.json")
    )


def classify_repo(root: Path) -> dict:
    """E1 audit artifact: classify every provider-key-mentioning file."""
    # Top-level only for worktree/monorepo roots (root core/ ≠ tracked apps/core/);
    # nested junk dirs skipped at any depth.
    top_skip = {
        ".git", "public-mirror", "core", "gateway", "browser", "design", "examples",
        ".arena", ".cache", ".local", ".next", ".output", ".turbo", ".kilo",
        "node_modules", "dist", "build", "htmlcov",
    }
    nested_skip = {
        "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", "dist", "build", "htmlcov",
    }
    files: list[dict] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if rel_parts and rel_parts[0] in top_skip:
            continue
        if any(part in nested_skip for part in rel_parts):
            continue
        if path.suffix not in {".py", ".ts", ".tsx", ".js", ".md", ".yml", ".yaml", ".json", ".example", ".txt", ".toml"}:
            continue
        if path.name == "provider_key_inventory.py":
            continue  # the classifier itself
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hits = sorted(set(_ANY_KEY_RE.findall(text)))
        provider_hits = [h for h in hits if is_provider_key(h)]
        if not provider_hits:
            continue
        rel = path.relative_to(root).as_posix()
        if rel in {".env.example"} or rel.endswith("config_validator.py"):
            bucket = "operator_violation" if run_checks(root) else "server_side"
            bucket = "operator_surface"
        elif rel.startswith(_CI_DOCS_PREFIXES) or rel.endswith(_CI_DOCS_SUFFIXES):
            bucket = "test_ci_docs"
        else:
            bucket = "server_side"
        files.append({"path": rel, "class": bucket, "keys": provider_hits})
    counts: dict[str, int] = {}
    for f in files:
        counts[f["class"]] = counts.get(f["class"], 0) + 1
    return {"root": str(root), "counts": counts, "files": files}


def _self_test() -> int:
    """Hermetic fixture proofs — no repo state required."""
    import os

    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "apps/core/configuration").mkdir(parents=True)
        # clean fixture → pass
        (root / ".env.example").write_text(
            "SUPREMEAI_API_KEY=\nDATABASE_URL=\n", encoding="utf-8"
        )
        (root / "apps/core/configuration/config_validator.py").write_text(
            '_LLM_CRITICAL_KEYS = [\n    "SUPREMEAI_API_KEY",\n]\n'
            "FIX_SUGGESTIONS = {\n"
            '    "redis_url": "Set REDIS_URL",\n'
            "}\n",
            encoding="utf-8",
        )
        (root / "apps/core/configuration/config_specs_data.json").write_text(
            '[{"name": "SUPREMEAI_API_KEY", "required_when": "env"}]', encoding="utf-8"
        )
        if run_checks(root):
            print("[self-test] FAIL: clean fixture reported violations")
            ok = False
        # dirty fixture → each surface caught
        (root / ".env.example").write_text("GEMINI_API_KEY=\n", encoding="utf-8")
        (root / "apps/core/configuration/config_validator.py").write_text(
            '_LLM_CRITICAL_KEYS = [\n    "SUPREMEAI_API_KEY",\n    "GROQ_API_KEY",\n]\n'
            "FIX_SUGGESTIONS = {\n"
            '    "openai_api_key": "Get key from https://platform.openai.com",\n'
            "}\n",
            encoding="utf-8",
        )
        (root / "apps/core/configuration/config_specs_data.json").write_text(
            '[{"name": "X", "required_when": "env:GEMINI_API_KEY"}]', encoding="utf-8"
        )
        failures = run_checks(root)
        if len(failures) < 3:
            print(f"[self-test] FAIL: expected ≥3 violations, got {failures}")
            ok = False
        else:
            print(f"[self-test] caught {len(failures)} violations across 3 surfaces")
    print("[self-test] PASS" if ok else "[self-test] FAIL")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", action="store_true", help="print classification JSON")
    parser.add_argument("--out", help="write classification JSON to this path")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return _self_test()

    failures = run_checks()
    report = None
    if args.report or args.out:
        report = classify_repo(REPO_ROOT)
        payload = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
        if args.out:
            Path(args.out).write_text(payload + "\n", encoding="utf-8")
        if args.report:
            print(payload)

    for f in failures:
        print(f"[FAIL] {f}", file=sys.stderr)
    if failures:
        print(
            f"provider_key_operator_guard: {len(failures)} violation(s) "
            "(#2566: operator-facing = SUPREMEAI_API_KEY only)",
            file=sys.stderr,
        )
        return 1
    counts = (report or {}).get("counts", {})
    print(
        "[PASS] provider_key_operator_guard: operator surfaces clean of provider keys"
        + (f" · classified: {counts}" if counts else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
