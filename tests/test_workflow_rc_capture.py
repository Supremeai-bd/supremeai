"""Workflow steps that record `$?` must disable errexit first.

বাংলা মন্তব্য: GitHub Actions `run:` ডিফল্টে `bash -e` দিয়ে চলে — কমান্ড ব্যর্থ হলে পরের লাইনে
`rc=$?` পৌঁছানোর আগেই step মরে যায়। `set -uo pipefail` errexit বন্ধ করে না। ops-maintenance-এর
full-suite step এভাবে ১২-০৫ থেকে প্রতি রাতে লাল ছিল (প্রথম suite-এর known-red-এই abort, ratchet
gate skip)। নিয়ম: `$?` ধরলে আগে `set +e`, অথবা একই লাইনে `|| rc=$?`।
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.y*ml"))
_CAPTURE_RE = re.compile(r"""(?:^|\s)(?:[A-Za-z_][A-Za-z0-9_]*=\$\?|echo\s+"?\$\?"?)""")


def unguarded_rc_captures(script: str) -> list[str]:
    offenders: list[str] = []
    errexit_off = False
    for raw in script.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            continue
        if re.match(r"set\s+(?:-\w*\s+)*\+e\b", line) or re.match(r"set\s+\+o\s+errexit\b", line):
            errexit_off = True
        elif re.match(r"set\s+-e\b", line) or re.match(r"set\s+-o\s+errexit\b", line):
            errexit_off = False
        if _CAPTURE_RE.search(line) and "||" not in line and not errexit_off:
            offenders.append(line)
    return offenders


def _scripts(workflow: dict):
    for job_id, job in (workflow.get("jobs") or {}).items():
        for index, step in enumerate(job.get("steps") or []):
            if isinstance(step.get("run"), str):
                yield f"{job_id}[{index}]", step["run"]


@pytest.mark.parametrize("workflow_path", WORKFLOWS, ids=lambda p: p.name)
def test_rc_capture_disables_errexit(workflow_path):
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8")) or {}
    offenders = [f"{where}: {line}" for where, script in _scripts(workflow) for line in unguarded_rc_captures(script)]
    assert offenders == []


def test_detector_catches_the_full_suite_regression():
    broken = 'set -uo pipefail\npython -m pytest core/tests > out.txt 2>&1\necho "$?" > rc\n'
    assert unguarded_rc_captures(broken) == ['echo "$?" > rc']
    assert unguarded_rc_captures("set +e\npytest\nrc=$?\n") == []
    assert unguarded_rc_captures("pytest || rc=$?\n") == []
    assert unguarded_rc_captures("set -o pipefail\nset +e\ncmd | tee x\nrc=$?\n") == []
