# বাংলা মন্তব্য (#2856 ফলো-আপ): legacy-API মাইগ্রেশন-শিম — create_discovery_issue.py একত্রীকরণের পর
# create_issue.py থেকে একে নামের ফাংশন প্রদান করে; টেস্ট-বডি অপরিবর্তিত। """Unit tests — unified scripts/agents/create_issue.py (legacy surface)."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock

from scripts.agents.create_issue import (
    check_duplicates,
    create_discovery_issue,
    format_discovery_body,
)


def test_format_discovery_body_contains_parent():
    body = format_discovery_body(
        parent_issue=123,
        description="Found test bug",
        role="coder",
        severity="medium",
    )
    assert "#123" in body
    assert "Found test bug" in body
    assert "coder" in body


def test_create_discovery_issue_dry_run():
    res = create_discovery_issue(
        parent_issue=123,
        title="fix(test): sample discovery",
        body="details",
        role="ci",
        severity="high",
        dry_run=True,
    )
    assert res.is_dry_run is True
    assert res.success is True
    assert "type:discovery" in res.labels
    assert "discovered-by:ci" in res.labels
    # #3278: severity → canonical P-label (bare `high` লেবেল রিপোতে নেই —
    # একই class-এ পুরো create মৃত হতো)
    assert "P1-high" in res.labels
    assert "high" not in res.labels


def test_create_discovery_issue_label_fallback(monkeypatch):
    """Late label failure must FAIL CLOSED — no retry that strips labels.

    বাংলা (#1580 retarget): production আগে label-error-এ `status:unclaimed + severity`
    দিয়ে retry করত; এখন label-ensure pre-flight (`gh api --paginate --slurp
    repos/<repo>/labels`) আগে চলে, আর create-এর পরের label-ব্যর্থতায় type/security
    metadata বাদ দিয়ে retry নিষিদ্ধ (create_issue.py: "late label failure-এ … retry নয়")।
    তাই চুক্তি: ঠিক একটি create-কল, success=False, সব canonical লেবেল অক্ষত, error সৎ।"""
    calls = []
    existing = ["type:discovery", "status:unclaimed", "discovered-by:coder", "P2-medium"]

    def mock_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["gh", "api"] and any("labels" in part for part in cmd):
            mock_res = MagicMock()
            mock_res.returncode = 0
            mock_res.stdout = json.dumps([[{"name": name} for name in existing]])  # --slurp pages
            mock_res.stderr = ""
            return mock_res
        if "issue" in cmd and "create" in cmd:
            raise subprocess.CalledProcessError(
                returncode=1,
                cmd=cmd,
                output="",
                stderr="could not add label: 'type:unknown' not found",
            )
        raise AssertionError(f"unexpected subprocess call: {cmd}")

    monkeypatch.setattr(subprocess, "run", mock_run)

    res = create_discovery_issue(
        parent_issue=456,
        title="fix(test): fallback test",
        body="details",
        role="coder",
        severity="medium",
        dry_run=False,
    )

    issue_create_calls = [c for c in calls if "issue" in c and "create" in c]
    assert len(issue_create_calls) == 1, "no label-stripping retry after a late label failure"
    assert res.success is False
    assert res.new_issue_number == 0
    assert "type:unknown" in res.error
    # #3278: canonical P-label + type/discovered-by metadata কখনো ফেলে দেওয়া হয় না
    assert res.labels == existing


def test_check_duplicates_gh_missing_no_unbound_local(monkeypatch):
    """#2528 regression: gh-বাইনারি না থাকলে (FileNotFoundError) আগে
    except-টাপলের json.JSONDecodeError এভালুয়েশনেই UnboundLocalError হতো —
    import json try-ব্লকের ভেতরে ছিল। এখন module-top import; [] ফেরত দেয়।"""
    import scripts.agents.create_issue as mod

    def _raise(*a, **kw):
        raise FileNotFoundError("gh: executable not found")

    monkeypatch.setattr(mod.subprocess, "run", _raise)
    result = check_duplicates("fix(db): vector store leaks across tenants")
    assert result == []


def test_check_duplicates_bad_json(monkeypatch):
    """gh-র আউটপুট ভাঙা JSON হলেও [] — একই try-ব্লকের চুক্তি।"""
    import scripts.agents.create_issue as mod

    class FakeProc:
        returncode = 0
        stdout = "not-json["

    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **kw: FakeProc())
    assert check_duplicates("some title with words") == []
