"""catalog_metadata (C4 overlay): version + test-coverage metadata per ops script."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/catalog_metadata.py"


def _load():
    spec = importlib.util.spec_from_file_location("catalog_metadata_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


meta = _load()


def _fake_root(tmp_path: Path) -> Path:
    (tmp_path / "ops/ci").mkdir(parents=True)
    (tmp_path / "ops/ci/versioned.py").write_text(
        '"""Versioned tool."""\n__version__ = "1.2.3"\ndef main():\n    pass\n',
        encoding="utf-8")
    (tmp_path / "ops/ci/plain.py").write_text(
        '"""Plain tool."""\nX = 1\n', encoding="utf-8")
    (tmp_path / "tests/ci").mkdir(parents=True)
    (tmp_path / "tests/ci/test_versioned.py").write_text(
        "# covers ops/ci/versioned.py\n", encoding="utf-8")
    (tmp_path / "tests/ci/test_other.py").write_text(
        "# mentions plain.py in a comment\n", encoding="utf-8")
    return tmp_path


def test_metadata_version_and_coverage(tmp_path):
    root = _fake_root(tmp_path)
    data = meta.build_metadata(root)
    by_path = {t["path"]: t for t in data["tools"]}
    v = by_path["ops/ci/versioned.py"]
    assert v["version"] == "1.2.3" and v["has_main"] is True
    assert v["test_status"] == "covered"
    assert "tests/ci/test_versioned.py" in v["covered_by"]
    p = by_path["ops/ci/plain.py"]
    assert p["version"] is None and p["has_main"] is False
    # content mention counts as coverage too
    assert p["test_status"] == "covered"
    assert data["counts"] == {"scripts": 2, "versioned": 1, "tested": 2, "with_main": 1}


def test_metadata_no_test_detected(tmp_path):
    root = _fake_root(tmp_path)
    (root / "tests/ci/test_other.py").unlink()
    data = meta.build_metadata(root)
    plain = next(t for t in data["tools"] if t["path"].endswith("plain.py"))
    assert plain["test_status"] == "no-test" and plain["covered_by"] == []


def test_metadata_write_check_roundtrip(tmp_path):
    root = _fake_root(tmp_path)
    assert meta.main(["--root", str(root), "--write"]) == 0
    assert (root / "docs/generated/tool_metadata.json").exists()
    assert meta.main(["--root", str(root), "--check"]) == 0
    (root / "ops/ci/versioned.py").write_text(
        '"""Versioned tool."""\n__version__ = "9.9.9"\ndef main():\n    pass\n',
        encoding="utf-8")
    assert meta.main(["--root", str(root), "--check"]) == 1
