from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import codeql_scope as cs  # noqa: E402


def test_python_only():
    assert cs.classify_languages(["core/foo.py", "scripts/ci/x.py"]) == ["python"]


def test_js_only():
    assert cs.classify_languages(["infrastructure/edge-gateway/src/a.ts"]) == ["javascript-typescript"]


def test_both_when_mixed():
    assert cs.classify_languages(["core/foo.py", "public-mirror/app.js"]) == ["javascript-typescript", "python"]


def test_docs_only_skips():
    assert cs.classify_languages(["README.md", "docs/guide.md"]) == []


def test_control_file_forces_both():
    assert cs.classify_languages([".github/workflows/unified-pipeline.yml"]) == ["javascript-typescript", "python"]


def test_unknown_api_fail_closed():
    # classify_languages gets None? no, caller handles None. classify_languages([]) => both
    assert cs.classify_languages([]) == ["javascript-typescript", "python"]


def test_build_files_trigger_lang():
    assert cs.classify_languages(["package-lock.json"]) == ["javascript-typescript"]
    assert cs.classify_languages(["requirements-dev.txt"]) == ["python"]
