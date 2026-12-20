"""import_time_ratchet guard — cold-start ceiling চুক্তি (#1872 Phase 0)।

বাংলা: গেট-যুক্তি (median/verdict/bootstrap/fail-closed) ও subprocess-নিরাপত্তা
(argv স্ট্যাটিক, shell=False) লক করে; বেসলাইন ফাইল রিপো-তে বিদ্যমান ও টার্গেট-সেট
সম্পূর্ণ তা নিশ্চিত করে।
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from nightly_ops_support import nightly_text  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "import_time_ratchet.py"
BASELINE = ROOT / "config" / "ci" / "import-time-baseline.json"
# Bangla (issue #2436): edge-gateway/typecheck/vitest gates moved from the old
# unified-pipeline layout to ci-pr.yml's `edge-gateway` job — the pre-push guard
# must assert against the live workflow that still runs them.
OPS = ROOT / ".github" / "workflows" / "ci-pr.yml"


def _load_module():
    spec = importlib.util.spec_from_file_location("import_time_ratchet", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("import_time_ratchet", module)
    spec.loader.exec_module(module)
    return module


def test_median_and_verdict_contract() -> None:
    m = _load_module()
    assert m.median_of([5]) == 5
    assert m.median_of([3, 9]) == 6
    assert m.median_of([30, 10, 20]) == 20
    try:
        m.median_of([])
        raise AssertionError("খালি sample অবশ্যই ValueError দেবে")
    except ValueError:
        pass
    assert m.verdict(100, 100) is True
    assert m.verdict(101, 100) is False


def test_baseline_file_exists_targets_complete_and_positive() -> None:
    m = _load_module()
    ceilings = m.load_baseline(BASELINE)
    # বাংলা: cold-start-সংবেদনশীল তিনটি এন্ট্রি-পয়েন্টই র‍্যাচেটের আওতায় থাকতে হবে।
    assert set(m.DEFAULT_TARGETS) <= set(ceilings)
    assert all(ceiling > 0 for ceiling in ceilings.values())


def test_write_baseline_uses_update_margin_and_roundtrips(tmp_path) -> None:
    m = _load_module()
    path = tmp_path / "baseline.json"
    written = m.write_baseline(path, {"demo.mod": 100.0, "z.mod": 40.4}, m.UPDATE_MARGIN)
    assert written == {"demo.mod": 250, "z.mod": 101}
    assert m.load_baseline(path) == written
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["_meta"]["unit"] == "cpu-ms"


def test_update_baseline_bootstraps_without_existing_file(tmp_path) -> None:
    m = _load_module()
    path = tmp_path / "fresh.json"
    measured = {"demo.mod": 10.0}
    m.write_baseline(path, measured, m.UPDATE_MARGIN)
    assert path.is_file()


def test_cli_self_test_is_hermetic_and_green() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--self-test"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0
    assert "self-test OK" in proc.stdout


def test_cli_gate_fails_closed_on_missing_baseline(tmp_path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--baseline", str(tmp_path / "none.json")],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 2
    assert "fail-closed" in (proc.stderr + proc.stdout)


def test_measure_runs_target_via_argv_not_shell(monkeypatch) -> None:
    """বাংলা: টার্গেট নাম shell-এ যাবে না — argv[1] হিসেবেই যাবে (কমান্ড-ইনজেকশন বন্ধ)।"""
    m = _load_module()
    seen: dict = {}

    class _FakeProc:
        returncode = 0
        stdout = "42\n"

    def _fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["shell"] = kwargs.get("shell")
        return _FakeProc()

    monkeypatch.setattr(m.subprocess, "run", _fake_run)
    samples = m.measure_target_ms("evil; rm -rf /", trials=1)
    assert samples == [42]
    assert seen["shell"] in (None, False)
    assert seen["cmd"][0] == sys.executable
    assert seen["cmd"][-1] == "evil; rm -rf /"  # হুমকিমূলক টার্গেটও নিরীহ argv-টোকেন


def test_ratchet_is_wired_in_heavy_battery_and_nightly() -> None:
    raw = OPS.read_text(encoding="utf-8")
    assert "import_time_ratchet.py" in raw, "heavy battery-তে import-time র‍্যাচেট ধাপ থাকতে হবে"
    assert raw.count("import_time_ratchet.py --self-test") >= 1
    nightly = nightly_text()
    assert "import_time_ratchet.py" in nightly, "nightly full-suite-ratchet-এও র‍্যাচেট চলতে হবে"
