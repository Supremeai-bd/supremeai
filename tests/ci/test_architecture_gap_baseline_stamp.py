"""বাংলা: architecture gap baseline-এর ``generatedAt`` stamp ও freshness বার্তা।

গার্ডের মূল নিয়ম (শুধু বৃদ্ধি লাল) এখানে বদলায় না — এই টেস্ট শুধু stamp-এর
আচরণ আর ``--check``-এর তথ্য-বার্তা যাচাই করে।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "architecture_gap_guardian", ROOT / "ops" / "ci" / "architecture_gap_guardian.py"
)
guardian = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = guardian  # dataclasses বোঝার জন্য আগে নিবন্ধন
_SPEC.loader.exec_module(guardian)


def test_stamp_writes_generated_at_and_sha(tmp_path: Path):
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps({"schema": 1, "unreachable_modules": ["a.b"]}), encoding="utf-8")
    data = guardian.stamp_baseline(path, "abc123", now="2026-12-28T04:00:00Z")
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["generatedAt"] == "2026-12-28T04:00:00Z"
    assert on_disk["measured_at_sha"] == "abc123"
    assert on_disk["unreachable_modules"] == ["a.b"], "বিদ্যমান ফিল্ড হারানো যাবে না"
    assert data == on_disk


def test_stamp_default_time_is_utc_iso(tmp_path: Path):
    path = tmp_path / "baseline.json"
    path.write_text("{}", encoding="utf-8")
    stamp = guardian.stamp_baseline(path, "x")["generatedAt"]
    assert len(stamp) == 20 and stamp.endswith("Z") and stamp[10] == "T"


def test_freshness_warns_when_missing():
    note = guardian.baseline_freshness_note({"unreachable_modules": []})
    assert note.startswith("WARNING") and "generatedAt" in note


def test_freshness_reports_age_and_sha():
    note = guardian.baseline_freshness_note(
        {"generatedAt": "2026-12-20T00:00:00Z", "measured_at_sha": "deadbeef"},
        now="2026-12-28T00:00:00Z",
    )
    assert "8 দিন আগে" in note and "deadbeef" in note


def test_freshness_flags_unparseable_stamp():
    note = guardian.baseline_freshness_note({"generatedAt": "yesterday"}, now="2026-12-28T00:00:00Z")
    assert note.startswith("WARNING")


def test_real_baseline_check_still_passes():
    """বাংলা: বাস্তব baseline-এ `--check` এখনো পাস (stamp ছাড়াও গেট কাজ করে)।"""
    import subprocess

    done = subprocess.run(
        ["/usr/bin/env", "python3", str(ROOT / "ops" / "ci" / "architecture_gap_guardian.py"), "--check"],
        cwd=ROOT, capture_output=True, text=True, timeout=900, check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
