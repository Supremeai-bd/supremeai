"""generate_agent_catalog: ops AST + Tower registrations + manual registry → catalog."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/generate_agent_catalog.py"


def _load():
    spec = importlib.util.spec_from_file_location("gen_agent_catalog_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gen = _load()


def _fake_root(tmp_path: Path) -> Path:
    (tmp_path / "ops/ci").mkdir(parents=True)
    (tmp_path / "ops/ci/a.py").write_text(
        '"""Alpha tool does alpha things."""\n'
        "import argparse\n"
        "def main():\n"
        "    p = argparse.ArgumentParser()\n"
        "    p.add_argument('--json', action='store_true')\n"
        "    p.add_argument('--check', action='store_true')\n"
        "main()\n", encoding="utf-8")
    (tmp_path / "ops/ci/b.py").write_text("# helper, no CLI\nX = 1\n", encoding="utf-8")
    tools = tmp_path / "infra/mcp-control-plane/src/tools"
    tools.mkdir(parents=True)
    (tools / "x.tools.ts").write_text(
        'server.tool(\n  "github.push_file",\n  "Push a file via Contents API.",\n'
        '  { path: z.string() },\n  async () => ({}));\n'
        'server.registerTool(\n  "memory.search",\n'
        '  { description: "Search memory facts.", inputSchema: {} },\n'
        "  async () => ({}));\n", encoding="utf-8")
    (tmp_path / "docs/runbooks").mkdir(parents=True)
    (tmp_path / "docs/runbooks/manual_tools.yml").write_text(
        "tools:\n"
        "  - path: ops/ci/a.py\n"
        "    category: ops\n"
        "    purpose: Alpha\n"
        "    when: manual\n"
        "    command: python3 ops/ci/a.py --json\n"
        "    help_safe: true\n", encoding="utf-8")
    return tmp_path


def test_build_catalog_merges_three_sources(tmp_path):
    root = _fake_root(tmp_path)
    catalog = gen.build_catalog(root)
    assert catalog["counts"] == {"ops_cli": 2, "tower_tools": 2, "manual_tools": 1,
                                 "manual_missing_on_disk": 0}
    a = next(e for e in catalog["ops_cli"] if e["path"] == "ops/ci/a.py")
    assert a["purpose"].startswith("Alpha tool")
    assert a["has_main"] is True and a["supports_json"] is True
    assert a["manual"]["category"] == "ops" and a["manual"]["help_safe"] is True
    b = next(e for e in catalog["ops_cli"] if e["path"] == "ops/ci/b.py")
    assert b["has_main"] is False and b["manual"] is None
    tools = {t["name"]: t for t in catalog["tower_tools"]}
    assert tools["github.push_file"]["wire_name"] == "github_push_file"
    assert tools["github.push_file"]["domain"] == "github"
    assert "Contents API" in tools["github.push_file"]["description"]
    assert tools["memory.search"]["description"] == "Search memory facts."


def test_diff_detects_added_script(tmp_path):
    root = _fake_root(tmp_path)
    before = gen.build_catalog(root)
    (root / "ops/ci/c.py").write_text('"""Gamma."""\n', encoding="utf-8")
    after = gen.build_catalog(root)
    report = gen.diff_catalogs(before, after)
    assert report["drift"] is True
    assert report["ops_added"] == ["ops/ci/c.py"]
    assert report["tower_added"] == []


def test_manual_missing_on_disk_reported(tmp_path):
    root = _fake_root(tmp_path)
    (root / "docs/runbooks/manual_tools.yml").write_text(
        "tools:\n  - path: ops/ci/ghost.py\n    category: ops\n    purpose: G\n"
        "    when: manual\n    command: python3 ops/ci/ghost.py\n    help_safe: true\n",
        encoding="utf-8")
    catalog = gen.build_catalog(root)
    assert catalog["manual_missing_on_disk"] == ["ops/ci/ghost.py"]


def test_write_then_check_roundtrip(tmp_path, capsys):
    root = _fake_root(tmp_path)
    assert gen.main(["--root", str(root), "--write"]) == 0
    assert (root / "docs/generated/agent_catalog.json").exists()
    assert (root / "docs/generated/agent_catalog.md").exists()
    assert gen.main(["--root", str(root), "--check"]) == 0
    (root / "ops/ci/c.py").write_text('"""Gamma."""\n', encoding="utf-8")
    assert gen.main(["--root", str(root), "--check"]) == 1


def test_json_stdout_is_pure(tmp_path, capsys):
    root = _fake_root(tmp_path)
    assert gen.main(["--root", str(root), "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["counts"]["ops_cli"] == 2
