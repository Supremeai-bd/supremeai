"""#1506 B9: the env orphan detector must run on the post-rename tree.

বাংলা: আগে টুলটা শুধু REPO_ROOT/"backend" খুঁজত (rename-এর পর আর নেই), তাই প্রতিবার
"Backend directory not found" দিয়ে exit 2 করত। ফলে dead-secret খোঁজার (B7) কোনো tooling ছিল না।
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/advanced_analysis/env_var_reconciler.py"


def _load():
    spec = importlib.util.spec_from_file_location("env_var_reconciler_1506", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_scan_dirs_exist_and_backend_is_gone():
    mod = _load()
    assert not hasattr(mod, "BACKEND_DIR")
    assert any(d.is_dir() for d in mod.SCAN_DIRS)
    assert (REPO / "core") in mod.SCAN_DIRS


def test_config_classification_is_a_declaration_source():
    mod = _load()
    names = mod.extract_config_classification_vars()
    assert len(names) > 100
    assert "SUPREMEAI_RELAY_HEDGE_AFTER_S" in names


def test_config_classification_parser_reads_aliases(tmp_path):
    mod = _load()
    f = tmp_path / "cc.py"
    f.write_text(
        'X = (ConfigSpec("CANON", a, b, c, aliases=("OLD_A", "OLD_B")), '
        'ConfigSpec("SECOND", a, b, c), other("NOPE"))\n',
        encoding="utf-8",
    )
    assert mod.extract_config_classification_vars(f) == {"CANON", "OLD_A", "OLD_B", "SECOND"}


def test_test_files_do_not_count_as_consumers(tmp_path, monkeypatch):
    mod = _load()
    pkg = tmp_path / "core"
    (pkg / "tests").mkdir(parents=True)
    (pkg / "app.py").write_text('import os\nos.getenv("REAL_RUNTIME_VAR")\n', encoding="utf-8")
    (pkg / "tests" / "helper.py").write_text('import os\nos.getenv("ONLY_IN_TESTS_DIR")\n', encoding="utf-8")
    (pkg / "test_x.py").write_text('import os\nos.getenv("ONLY_IN_TEST_FILE")\n', encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "SCAN_DIRS", [pkg])
    found = mod.scan_backend_code()
    assert "REAL_RUNTIME_VAR" in found
    assert "ONLY_IN_TESTS_DIR" not in found
    assert "ONLY_IN_TEST_FILE" not in found


def test_cli_runs_and_fail_on_critical_is_green():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--fail-on-critical"],
        capture_output=True, text=True, timeout=120, cwd=REPO,
    )
    assert "Backend directory not found" not in proc.stderr
    assert proc.returncode == 0, proc.stderr[-2000:]
