"""CI failure triage + log evidence for Layer 3 (#2220 phase 2)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "scripts" / "ci")):
    if p not in sys.path:
        sys.path.insert(0, p)

import ci_failure_evidence as ev
import ci_failure_triage as tri
import self_heal_common as common

REPO = "Supremeai-bd/supremeai"
SHA = "a" * 40
PYTEST_LOG = """2026-12-12T18:29:03.1234567Z ##[group]Run python scripts/ci/run_pytest_budgeted.py
2026-12-12T18:29:04.0000000Z collected 1551 items
2026-12-12T18:31:20.0000000Z     def test_heavy():
2026-12-12T18:31:20.0000000Z >       assert any('"mcp>=1.28.1,<2"' in script for script in scripts)
2026-12-12T18:31:20.0000000Z E       assert False
2026-12-12T18:31:20.0000000Z core/tests/test_audit_regressions.py:296: AssertionError
2026-12-12T18:31:30.0000000Z FAILED core/tests/test_audit_regressions.py::test_heavy - assert False
2026-12-12T18:31:30.0000000Z ===== 1 failed, 1550 passed in 140.1s =====
2026-12-12T18:31:31.0000000Z ##[error]Process completed with exit code 1.
"""
INFRA_LOG = """2026-12-12T18:29:03.1Z Downloading wheels
2026-12-12T18:29:09.1Z ERROR: HTTP error 503 while getting https://files.pythonhosted.org/x.whl
2026-12-12T18:29:09.2Z ##[error]Process completed with exit code 1.
"""


def test_parse_log_extracts_the_failing_test_assert_and_path_but_not_noise():
    parsed = ev.parse_log(PYTEST_LOG)
    assert parsed["tests"] == ["core/tests/test_audit_regressions.py::test_heavy"]
    assert parsed["paths"] == ["core/tests/test_audit_regressions.py"]
    assert "E       assert False" in parsed["lines"]
    assert not any("exit code 1" in line or "2026-12-12T" in line for line in parsed["lines"])
    assert len(ev.parse_log("x Error: boom\n" * 500)["excerpt"]) <= ev.MAX_CHARS
    assert ev.parse_log("/etc/passwd:1: Error: x\n../up.py:2: Error: y\n")["paths"] == []


class FakeGh:
    def __init__(self, jobs, logs, notes=None, comments=None):
        self.jobs, self.logs, self.notes, self.comments = jobs, logs, notes or {}, comments or []
        self.calls: list[list[str]] = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        url = cmd[-1]
        if cmd[:3] == ["gh", "run", "rerun"] or "-X" in cmd:
            out = "{}"
        elif url.endswith("/logs"):
            out = self.logs.get(url.split("/jobs/")[1].split("/")[0], "")
        elif "/annotations" in url:
            out = json.dumps(self.notes.get(url.split("/check-runs/")[1].split("/")[0], []))
        elif "/comments?" in url:
            out = json.dumps(self.comments)
        else:
            out = json.dumps({"jobs": self.jobs})
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def posted(self):
        return [c[-1] for c in self.calls if "-X" in c]


JOBS = [{"id": 1, "name": "Tier 2: Heavy Test Battery (battery)", "conclusion": "failure"},
        {"id": 2, "name": "PR Verification", "conclusion": "failure"},
        {"id": 3, "name": "Tier 1: Fast Safety Gate", "conclusion": "success"}]


def test_code_failure_gets_a_bangla_summary_and_no_rerun():
    gh = FakeGh(JOBS, {"1": PYTEST_LOG})
    result = tri.triage(REPO, "99", 5, SHA, run=gh)
    assert result == {"kind": "code", "action": "summary", "jobs": ["Tier 2: Heavy Test Battery (battery)"]}
    assert not [c for c in gh.calls if c[:3] == ["gh", "run", "rerun"]]
    body = gh.posted()[-1]
    assert tri.MARKER in body and "কোডের সমস্যা" in body and "test_audit_regressions.py::test_heavy" in body
    assert "PR Verification" not in body  # বাংলা: aggregator কারণ নয়


def test_infra_failure_reruns_once_with_the_shared_bounded_marker():
    gh = FakeGh(JOBS[:1], {"1": INFRA_LOG})
    assert tri.triage(REPO, "99", 5, SHA, run=gh)["action"] == "rerun_failed"
    assert ["gh", "run", "rerun", "99", "--failed", "--repo", REPO] in gh.calls
    assert any(f"bounded-ci-rerun:{SHA[:12]}:1" in body for body in gh.posted())
    again = FakeGh(JOBS[:1], {"1": INFRA_LOG}, comments=[{"body": f"<!-- bounded-ci-rerun:{SHA[:12]}:1 -->"}])
    assert tri.triage(REPO, "99", 5, SHA, run=again)["action"] == "summary"
    assert not [c for c in again.calls if c[:3] == ["gh", "run", "rerun"]]
    assert "আবার" in again.posted()[-1]


def test_gate_only_and_unknown_evidence_never_rerun():
    gh = FakeGh(JOBS[1:], {})
    assert tri.triage(REPO, "99", 5, SHA, run=gh) == {"kind": "gate_only", "action": "none"}
    assert not gh.posted()
    assert tri.classify([{"tests": [], "notes": [], "lines": []}]) == "code"  # বাংলা: প্রমাণ নেই = rerun নয়
    assert tri.main(["--run-id", "99", "--pr", "", "--head-sha", SHA]) == 0


def test_layer3_evidence_includes_the_log_not_only_exit_code(monkeypatch):
    def fake_json(args, timeout=60):
        url = args[-1]
        if "/workflows/" in url:
            return {"workflow_runs": [{"id": 9, "conclusion": "failure"}]}
        if url.endswith("/jobs?per_page=100"):
            return {"jobs": JOBS[:1]}
        return [{"annotation_level": "failure", "message": "Process completed with exit code 1.", "path": ".github"}]

    monkeypatch.setattr(common, "gh_json", fake_json)
    monkeypatch.setattr(ev, "gh_runner", lambda cmd: subprocess.CompletedProcess(cmd, 0, PYTEST_LOG, ""))
    pr = {"headRefOid": SHA, "failed_jobs": [], "evidence": []}
    common._attach_failure(REPO, pr)
    assert pr["evidence"][0]["path"] == "core/tests/test_audit_regressions.py"
    assert "assert False" in pr["evidence"][0]["message"]
    assert not any("exit code" in e["message"] for e in pr["evidence"])


def test_triage_job_is_bounded_trusted_and_lock_free():
    jobs = yaml.safe_load((ROOT / ".github/workflows/pr-queue-controller.yml").read_text(encoding="utf-8"))["jobs"]
    job = jobs["triage-failed-run"]
    for cond in ("workflow_run.event == 'pull_request'", "conclusion == 'failure'", "run_attempt <= 2"):
        assert cond in job["if"]
    assert job["permissions"] == {"contents": "read", "actions": "write", "checks": "read", "issues": "write"}
    checkout = job["steps"][0]["with"]
    assert checkout["ref"] == "main" and checkout["persist-credentials"] is False
    assert "concurrency" not in job and "secrets." not in json.dumps(job)
    assert "warning-summary" not in jobs  # high-frequency controller: no standalone summary job (L1)
