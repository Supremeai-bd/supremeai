"""mcp_boundary_guard — Contract 5 must catch TS/JS imports that reach core/."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import mcp_boundary_guard as g


# --------------------------------------------------------------------------- #
# Detector: every import form that can cross the boundary
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "line",
    [
        "import { S } from '../../core/security/prompt_injection';",
        "import type { T } from '../../core/types';",
        "import b from '@core/bus';",
        "const c = require('../../../core/config');",
        "const m = await import('core/models/agent');",
        "export { T } from '../../core/types';",
        "import { x } from 'core/x';",
    ],
)
def test_every_import_form_reaching_core_is_caught(line: str):
    assert g._specs(line), f"import form not recognized at all: {line}"
    assert any(g._targets_core(spec) for spec in g._specs(line)), line


@pytest.mark.parametrize(
    "line",
    [
        "import fs from 'node:fs';",
        "import { u } from '@core-utils/helpers';",
        "import { c } from './correlation';",
        "import { r } from '../core-utils/registry';",
    ],
)
def test_lookalikes_are_not_leftovers_of_a_naive_substring_match(line: str):
    """`@core-utils` and `correlation` contain 'core' but are different modules."""
    assert not any(g._targets_core(spec) for spec in g._specs(line)), line


# --------------------------------------------------------------------------- #
# Comments must not make the guard red, strings must not make it blind
# --------------------------------------------------------------------------- #
def test_commented_out_imports_do_not_count():
    body = (
        "// do not import from '../../core/x'\n"
        "/* neither from core/y */\n"
        "import fs from 'node:fs';\n"
    )
    assert not any(g._targets_core(s) for s in g._specs(body))


def test_url_string_containing_slashes_is_not_mistaken_for_a_comment():
    """A naive `//` stripper would eat the rest of this line and hide a real import."""
    body = "const url = 'https://example.com/core/z';\nimport { a } from '../../core/a';\n"
    specs = g._specs(body)
    assert any(g._targets_core(s) for s in specs), "the real import after a URL was lost"
    assert not any(s.startswith("https") for s in specs)


def test_scan_reports_path_and_line_number(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    target = src / "bad.ts"
    target.write_text("import fs from 'node:fs';\nimport { S } from '../../core/security/x';\n", encoding="utf-8")
    found = g.scan(src)
    assert len(found) == 1
    path, line, spec = found[0]
    assert path.endswith("bad.ts")
    assert line == 2, f"line number should be the real one, got {line}"
    assert spec == "../../core/security/x"


def test_scan_ignores_non_source_files(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "notes.md").write_text("import { x } from '../../core/x';\n", encoding="utf-8")
    (src / "data.json").write_text('{"p": "../../core/x"}\n', encoding="utf-8")
    assert g.scan(src) == []


# --------------------------------------------------------------------------- #
# The guard as a whole: self-test passes, and a planted violation fails --check
# --------------------------------------------------------------------------- #
def test_self_test_passes():
    assert g.main(["--self-test"]) == 0


def test_check_fails_when_a_real_violation_is_planted(monkeypatch, tmp_path: Path):
    """The proof that matters: a live violation must be rc=1, not a warning."""
    src = tmp_path / "infrastructure" / "mcp-control-plane" / "src"
    src.mkdir(parents=True)
    (src / "leak.ts").write_text("import { c } from '../../core/config';\n", encoding="utf-8")
    monkeypatch.setattr(g, "MCP_SRC", src)
    assert g.main(["--check"]) == 1


def test_check_passes_on_a_clean_tree(monkeypatch, tmp_path: Path):
    src = tmp_path / "infrastructure" / "mcp-control-plane" / "src"
    src.mkdir(parents=True)
    (src / "ok.ts").write_text("import { x } from './local';\n", encoding="utf-8")
    monkeypatch.setattr(g, "MCP_SRC", src)
    assert g.main(["--check"]) == 0
