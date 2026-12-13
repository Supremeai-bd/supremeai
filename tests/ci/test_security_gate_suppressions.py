"""বাংলা: `security_gate.py` SARIF-এর `suppressions` ফিল্ড **উপেক্ষা করে** — ইচ্ছাকৃত।

২০২৬-১২-১২-তে গেটকে suppressions মানানো হয়েছিল, তারপর প্রত্যাহার করা হয়েছে।
দুটি কারণ:

১. এই রিপোতে in-source suppression (`codeql[...]`, `lgtm[...]`) SARIF-এ পৌঁছায়ই
   না — তাই ওই কোড কখনো কার্যকর ছিল না।
২. যদি কখনো পৌঁছাত, তবে একটিমাত্র out-of-scope suppression গেটের *সব* HIGH
   finding নীরব করে দিত। নিরাপত্তা গেট fail-open হওয়া চলবে না।

তাই চুক্তি এখন স্পষ্ট: SARIF-এ suppression থাকুক বা না থাকুক, HIGH (level=error
বা security-severity ≥ 7) finding সবসময় block করে। এই টেস্টগুলো সেই চুক্তি
পাহারা দেয়, যাতে ভবিষ্যতে কেউ আবার "নীরব" চালু না করে ফেলে।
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
def test_suppressed_high_finding_still_blocks(tmp_path, kind):
    # বাংলা: SARIF-এর suppression কোনোভাবেই গেটকে নীরব করতে পারবে না।
    code, report = _evaluate_sarif(
        _write(tmp_path, _sarif(suppressions=[{"kind": kind, "justification": "reviewed"}]))
    )
    assert code == 1, "সাপ্রেশন থাকলেও HIGH finding block করবে (fail-closed)"
    assert len(report["blocking_findings"]) == 1


def test_empty_suppressions_list_behaves_like_absent(tmp_path):
    code, report = _evaluate_sarif(_write(tmp_path, _sarif(suppressions=[])))
    assert code == 1 and len(report["blocking_findings"]) == 1


def test_suppression_without_kind_still_blocks(tmp_path):
    code, report = _evaluate_sarif(
        _write(tmp_path, _sarif(suppressions=[{"justification": "trust me"}]))
    )
    assert code == 1 and len(report["blocking_findings"]) == 1


def test_low_severity_finding_never_blocks(tmp_path):
    # বাংলা: severity < 7 আর level=warning — গেট কখনোই block করে না।
    code, _ = _evaluate_sarif(_write(tmp_path, _sarif(level="warning", severity="5.0")))
    assert code == 0


def test_warning_level_with_high_score_blocks(tmp_path):
    # বাংলা: level=warning হলেও score ≥ 7 হলে block — স্কোরই প্রাধান্য পায়।
    code, report = _evaluate_sarif(_write(tmp_path, _sarif(level="warning", severity="7.5")))
    assert code == 1 and len(report["blocking_findings"]) == 1
