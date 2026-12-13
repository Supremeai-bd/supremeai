"""বাংলা: `security_gate.py` SARIF-এর `suppressions` ফিল্ড মানে কি না।

CodeQL `codeql[rule-id]` কমেন্ট পেলে finding-টিকে `suppressions`-এ রেখে দেয়।
গেট যদি ওই ফিল্ড না পড়ে, তবে ডেভেলপার ভাবেন "সাপ্রেশন দিয়েছি" অথচ সব alert
ফিরে আসে — ঠিক এই বিভ্রান্তিই ২০২৬-১২-১২-তে চার রাউন্ড নষ্ট করেছিল।
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.security_gate import _evaluate_sarif


def _sarif(*, level="error", severity="8.0", suppressions=None) -> dict:
    rule = {"id": "py/clear-text-logging-sensitive-data",
            "properties": {"security-severity": severity, "tags": ["security"]},
            "defaultConfiguration": {"level": level}}
    result = {
        "ruleId": rule["id"],
        "ruleIndex": 0,
        "level": level,
        "message": {"text": "sensitive data logged"},
        "locations": [{
            "physicalLocation": {
                "artifactLocation": {"uri": "scripts/ci/x.py"},
                "region": {"startLine": 10},
            }
        }],
    }
    if suppressions is not None:
        result["suppressions"] = suppressions
    return {
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "CodeQL", "rules": [rule]}},
            "invocations": [{"executionSuccessful": True}],
            "results": [result],
        }],
    }


def _write(tmp_path: Path, doc: dict) -> Path:
    p = tmp_path / "out.sarif"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def test_unsuppressed_high_finding_still_blocks(tmp_path):
    code, report = _evaluate_sarif(_write(tmp_path, _sarif()))
    assert code == 1
    assert len(report["blocking_findings"]) == 1


@pytest.mark.parametrize("kind", ["inSource", "external", "false-positive"])
def test_suppressed_finding_is_not_blocking(tmp_path, kind):
    # বাংলা: যেকোনো স্বীকৃত suppression kind finding-টি বাদ দেয়।
    code, report = _evaluate_sarif(
        _write(tmp_path, _sarif(suppressions=[{"kind": kind, "justification": "reviewed"}]))
    )
    assert code == 0, "সাপ্রেশন দেওয়া finding আর block করবে না"
    assert report["blocking_findings"] == []


def test_empty_suppressions_list_does_not_suppress(tmp_path):
    # বাংলা: খালি তালিকা মানে সাপ্রেশন নেই — fail-closed।
    code, report = _evaluate_sarif(_write(tmp_path, _sarif(suppressions=[])))
    assert code == 1 and len(report["blocking_findings"]) == 1


def test_suppression_without_kind_fails_closed(tmp_path):
    # বাংলা: `kind` ছাড়া এন্ট্রি অস্পষ্ট — নিরাপদে block করাই সঠিক।
    code, report = _evaluate_sarif(
        _write(tmp_path, _sarif(suppressions=[{"justification": "trust me"}]))
    )
    assert code == 1 and len(report["blocking_findings"]) == 1


def test_low_severity_finding_never_blocks_regardless_of_suppression(tmp_path):
    # বাংলা: severity < 7 গেট কখনোই block করে না — সাপ্রেশন থাকা-না-থাকা অপ্রাসঙ্গিক।
    code, _ = _evaluate_sarif(_write(tmp_path, _sarif(level="warning", severity="5.0")))
    assert code == 0
