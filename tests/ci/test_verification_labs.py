"""verification_labs: run-mode JSON contract + scan-mode flag detection."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/verification_labs.py"


def _load():
    spec = importlib.util.spec_from_file_location("verification_labs_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


labs = _load()

GOOD = (
    "import json, sys\n"
    "if '--json' in sys.argv:\n"
    "    print(json.dumps({'ok': True, 'n': 3}))\n"
)
BAD = "print('not json')\n"
SCAN_OK = "# tool with --json flag\nX = 1\n"
SCAN_BAD = "X = 1  # no json support\n"


def _fake_root(tmp_path: Path) -> Path:
    d = tmp_path / "ops/ci"
    d.mkdir(parents=True)
    (d / "good.py").write_text(GOOD, encoding="utf-8")
    (d / "bad.py").write_text(BAD, encoding="utf-8")
    (d / "scan_ok.py").write_text(SCAN_OK, encoding="utf-8")
    (d / "scan_bad.py").write_text(SCAN_BAD, encoding="utf-8")
    return tmp_path


FAKE_LABS = [
    ("good", "ops/ci/good.py", "run", ["--json"]),
    ("bad", "ops/ci/bad.py", "run", ["--json"]),
    ("scan_ok", "ops/ci/scan_ok.py", "scan", []),
    ("scan_bad", "ops/ci/scan_bad.py", "scan", []),
    ("ghost", "ops/ci/ghost.py", "run", ["--json"]),
]


def test_run_lab_pass_and_fail(tmp_path):
    root = _fake_root(tmp_path)
    good = labs.run_lab(root, *FAKE_LABS[0])
    assert good["status"] == "pass" and good["json_contract"] is True
    assert good["exit_code"] == 0 and "ok" in good["summary"]
    bad = labs.run_lab(root, *FAKE_LABS[1])
    assert bad["status"] == "fail" and bad["json_contract"] is False


def test_scan_lab_detects_flag(tmp_path):
    root = _fake_root(tmp_path)
    assert labs.run_lab(root, *FAKE_LABS[2])["status"] == "pass"
    assert labs.run_lab(root, *FAKE_LABS[3])["status"] == "fail"
    assert labs.run_lab(root, *FAKE_LABS[4])["status"] == "missing"


def test_run_all_summary_counts(tmp_path):
    root = _fake_root(tmp_path)
    report = labs.run_all_labs(root, FAKE_LABS)
    assert report["summary"] == {"total": 5, "pass": 2, "fail": 2,
                                 "missing": 1, "json_capable": 2}
    md = labs.render_markdown(report)
    assert "2 pass / 2 fail / 1 missing" in md


def test_main_json_pure_and_fail_flag(tmp_path, capsys):
    root = _fake_root(tmp_path)
    # monkeypatch LABS pamamagitanে fake সেট (main ডিফল্ট তালিকা ব্যবহার করে)
    original = labs.LABS
    labs.LABS = FAKE_LABS
    try:
        assert labs.main(["--root", str(root), "--json"]) == 0
        parsed = json.loads(capsys.readouterr().out)
        assert parsed["summary"]["pass"] == 2
        assert labs.main(["--root", str(root), "--fail-on-lab-failure"]) == 1
    finally:
        labs.LABS = original
