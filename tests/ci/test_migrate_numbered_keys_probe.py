"""migrate_numbered_keys probe-before-mutate (C2): dry-run default, --apply writes."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/migrate_numbered_keys.py"


def _load():
    spec = importlib.util.spec_from_file_location("migrate_numbered_keys_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


migrate = _load()

LEGACY = 'import os\n\nkey = os.environ.get("GEMINI_API_KEY")\n'
MIGRATED_IMPORT = "from apps.core.utils.api_key_resolver import resolve_numbered_key"


def _legacy_root(tmp_path: Path) -> Path:
    (tmp_path / "core").mkdir(parents=True)
    (tmp_path / "core/a.py").write_text(LEGACY, encoding="utf-8")
    (tmp_path / "core/clean.py").write_text("X = 1\n", encoding="utf-8")
    return tmp_path


def test_plan_is_pure_and_detects_change(tmp_path):
    root = _legacy_root(tmp_path)
    changed, new_src = migrate.plan_file(root / "core/a.py")
    assert changed is True and 'resolve_numbered_key("GEMINI_API_KEY")' in new_src
    assert MIGRATED_IMPORT in new_src
    # probe লিখে না
    assert (root / "core/a.py").read_text(encoding="utf-8") == LEGACY
    changed_clean, _ = migrate.plan_file(root / "core/clean.py")
    assert changed_clean is False


def test_default_dry_run_and_check_exit(tmp_path, capsys):
    root = _legacy_root(tmp_path)
    assert migrate.main(["--root", str(root)]) == 0
    assert (root / "core/a.py").read_text(encoding="utf-8") == LEGACY  # unchanged
    assert migrate.main(["--root", str(root), "--check"]) == 1
    capsys.readouterr()
    assert migrate.main(["--root", str(root), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "dry-run" and report["would_change"] == ["core/a.py"]
    assert report["files_scanned"] == 2


def test_apply_writes_and_is_idempotent(tmp_path):
    root = _legacy_root(tmp_path)
    assert migrate.main(["--root", str(root), "--apply"]) == 0
    content = (root / "core/a.py").read_text(encoding="utf-8")
    assert 'resolve_numbered_key("GEMINI_API_KEY")' in content
    assert MIGRATED_IMPORT in content
    # দ্বিতীয়বার: আর কিছু বদলায় না, --check পরিষ্কার
    assert migrate.main(["--root", str(root), "--apply"]) == 0
    assert migrate.main(["--root", str(root), "--check"]) == 0
    assert (root / "core/a.py").read_text(encoding="utf-8") == content


def test_migrate_file_backward_compat(tmp_path):
    root = _legacy_root(tmp_path)
    assert migrate.migrate_file(root / "core/a.py") is True
    assert migrate.migrate_file(root / "core/a.py") is False
    assert migrate.migrate_file(root / "core/clean.py") is False
