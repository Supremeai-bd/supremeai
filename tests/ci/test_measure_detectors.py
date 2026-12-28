"""measure_detectors (B7): known-bad fixture দিয়ে detector catch-rate মাপা।"""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/measure_detectors.py"


def _load():
    spec = importlib.util.spec_from_file_location("measure_detectors_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


measure = _load()


def test_real_tree_all_detectors_pass():
    report = measure.run_measurements(ROOT)
    by_name = {d["name"]: d for d in report["detectors"]}
    assert by_name["triage_gate"]["passed"] == by_name["triage_gate"]["cases"] == 6
    assert by_name["surface_routing"]["passed"] == 4
    assert by_name["registry_check"]["passed"] == 2
    assert by_name["artifact_preview"]["passed"] == 3
    assert report["summary"]["pass_rate_pct"] == 100.0
    assert report["summary"]["skipped_detectors"] == 0


def test_missing_detectors_are_skipped_not_failed(tmp_path):
    report = measure.run_measurements(tmp_path)
    assert all(d["status"] == "skipped" for d in report["detectors"])
    assert report["summary"]["cases"] == 0
    assert "skipped (not present" in measure.render_markdown(report)


def test_broken_detector_reported_not_raised(tmp_path):
    def boom(root):
        raise RuntimeError("kaboom")

    report = measure.run_measurements(tmp_path, detectors=[("boom", boom)])
    d = report["detectors"][0]
    assert d["status"] == "measured" and d["passed"] == 0
    assert "kaboom" in d["details"][0]["case"]


def test_main_fail_under_and_json_purity(capsys):
    assert measure.main(["--root", str(ROOT), "--fail-under", "100"]) == 0
    assert measure.main(["--root", str(ROOT), "--fail-under", "101"]) == 1
    capsys.readouterr()
    assert measure.main(["--root", str(ROOT), "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["summary"]["pass_rate_pct"] == 100.0
    md = measure.render_markdown(parsed)
    assert "15/15" in md
