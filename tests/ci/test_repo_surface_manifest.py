"""repo_surface_manifest: collect + diff + nightly advisory rendering."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/repo_surface_manifest.py"


def _load():
    spec = importlib.util.spec_from_file_location("repo_surface_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


manifest = _load()


def _fake_root(tmp_path: Path) -> Path:
    wf = tmp_path / ".github/workflows"
    wf.mkdir(parents=True)
    (wf / "nightly.yml").write_text(
        'name: Nightly\non:\n  schedule:\n    - cron: "0 4 * * *"\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    (tmp_path / "ops/ci").mkdir(parents=True)
    (tmp_path / "ops/ci/tool.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "docs/generated").mkdir(parents=True)
    (tmp_path / "docs/generated/thing.json").write_text("{}\n", encoding="utf-8")
    tools = tmp_path / "infra/mcp-control-plane/src/tools"
    tools.mkdir(parents=True)
    (tools / "a.tools.ts").write_text(
        'server.tool("a.b", {}, async () => ({}));\n'
        'server.registerTool("c.d", {}, async () => ({}));\n', encoding="utf-8")
    return tmp_path


def test_collect_surface(tmp_path):
    root = _fake_root(tmp_path)
    surface = manifest.collect_surface(root)
    assert surface["workflows"] == [{"file": "nightly.yml", "name": "Nightly",
                                     "schedules": ["0 4 * * *"]}]
    assert [l["path"] for l in surface["lockfiles"]] == ["package-lock.json"]
    assert surface["ops_ci_scripts"] == ["tool.py"]
    assert surface["generated_artifacts"] == ["docs/generated/thing.json"]
    assert surface["tower_tools"] == {"files": ["a.tools.ts"], "registrations": 2}


def test_diff_no_drift_then_drift(tmp_path):
    root = _fake_root(tmp_path)
    before = manifest.collect_surface(root)
    same = manifest.diff_manifests(before, manifest.collect_surface(root))
    assert same["drift"] is False
    assert "no drift" in manifest.render_markdown(same)

    (root / ".github/workflows/new.yml").write_text("name: New\n", encoding="utf-8")
    (root / "package-lock.json").write_text('{"lockfileVersion": 3, "x": 1}\n', encoding="utf-8")
    tools_file = root / "infra/mcp-control-plane/src/tools/a.tools.ts"
    tools_file.write_text(tools_file.read_text(encoding="utf-8")
                          + 'server.tool("e.f", {}, async () => ({}));\n', encoding="utf-8")
    drift = manifest.diff_manifests(before, manifest.collect_surface(root))
    assert drift["drift"] is True
    assert drift["sections"]["workflows"]["added"] == ["new.yml"]
    assert drift["lockfiles_changed"] == ["package-lock.json"]
    assert drift["tower_registrations"] == {"committed": 2, "current": 3}
    md = manifest.render_markdown(drift)
    assert "new.yml" in md and "package-lock.json" in md


def test_workflow_content_change_detected(tmp_path):
    root = _fake_root(tmp_path)
    before = manifest.collect_surface(root)
    wf = root / ".github/workflows/nightly.yml"
    wf.write_text(wf.read_text(encoding="utf-8").replace("0 4 * * *", "0 5 * * *"),
                  encoding="utf-8")
    drift = manifest.diff_manifests(before, manifest.collect_surface(root))
    assert drift["workflows_changed"] == ["nightly.yml"]


def test_write_check_roundtrip(tmp_path):
    root = _fake_root(tmp_path)
    assert manifest.main(["--root", str(root), "--write"]) == 0
    assert manifest.main(["--root", str(root), "--check"]) == 0
    (root / "ops/ci/another.py").write_text("Y = 2\n", encoding="utf-8")
    assert manifest.main(["--root", str(root), "--check"]) == 1
    # --json stays machine-parseable on stdout even when drifting
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = manifest.main(["--root", str(root), "--check", "--json"])
    assert rc == 1
    assert json.loads(buf.getvalue())["drift"] is True
