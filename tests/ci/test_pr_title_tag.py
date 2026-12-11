"""`[AI MERGE 87%]` PR-title tag never reaches a squash commit (#2133 regression).

বাংলা: ai_pr_review title-এ tag বসায়; landing step ও follower auto-drain — দুই merge পথই একই SSOT থেকে ছাঁটে।
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from scripts.ci import ai_pr_review, pr_title_tag
from scripts.ci import sync_pr_queue_labels as spql

ROOT = Path(__file__).resolve().parents[2]
TITLE = "chore(mirror): sync from supremeai-public@04924ef879e1 [skip-mirror-sync]"


@pytest.mark.parametrize("tag", ["[AI MERGE 100%]", " [AI REVIEW 7%] ", "[AI CHANGES]", "[AI CLOSE 0%]"])
def test_tag_is_stripped_but_other_brackets_survive(tag):
    assert pr_title_tag.strip_tag(f"{TITLE} {tag}") == TITLE
    assert pr_title_tag.squash_subject_args(f"{TITLE} {tag}", 2133) == ["--subject", f"{TITLE} (#2133)"]


def test_untagged_and_empty_titles():
    assert pr_title_tag.squash_subject_args("fix: x", 5) == ["--subject", "fix: x (#5)"]
    assert pr_title_tag.squash_subject_args(None, 5) == [] and pr_title_tag.squash_subject_args("  ", 5) == []
    assert pr_title_tag.strip_tag("fix: [AI MERGE 90%] in the middle") == "fix: [AI MERGE 90%] in the middle"


def test_ai_review_uses_the_same_regex_and_retags_cleanly():
    assert ai_pr_review.TITLE_TAG is pr_title_tag.TITLE_TAG
    final, review = {"recommendation": "MERGE"}, {"confidence": 0.87}
    assert ai_pr_review.titled(f"{TITLE} [AI REVIEW 40%]", final, review) == f"{TITLE} [AI MERGE 87%]"


def test_landing_step_sed_matches_the_python_ssot():
    text = (ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8")
    expr = re.search(r"sed -E '(s/.+?/)'", text).group(1)
    for title in (f"{TITLE} [AI MERGE 100%]", f"{TITLE} [AI CHANGES]", "fix: [AI MERGE 1%] mid", TITLE):
        out = subprocess.run(["sed", "-E", expr], input=title, text=True, capture_output=True, check=True).stdout
        assert out.rstrip("\n") == pr_title_tag.strip_tag(title), title


def test_follower_drain_merges_with_the_stripped_subject(monkeypatch):
    calls = []
    info = ('{"headRefOid":"abc","isDraft":false,"mergeable":"MERGEABLE","mergeStateStatus":"CLEAN","files":[],'
            '"title":"feat: y [AI MERGE 95%]","statusCheckRollup":[{"name":"PR Verification","status":"COMPLETED",'
            '"conclusion":"SUCCESS"}]}')
    monkeypatch.setattr(spql.subprocess, "check_output", lambda *a, **k: info)
    monkeypatch.setattr(spql.subprocess, "call", lambda argv, **k: calls.append(argv) or 0)
    monkeypatch.setattr(spql, "_disjoint_parallel_allowed", lambda *a, **k: (True, ""))
    monkeypatch.setattr(spql, "_touches_protected_surface", lambda files: False)
    monkeypatch.setattr(spql, "gating_checks", lambda rollup: rollup)
    if hasattr(spql, "_follower_evidence_current"):  # বাংলা: #2094 F (#2129) merge হলে
        monkeypatch.setattr(spql, "_follower_evidence_current", lambda *a: (True, "tested_on_main"))
    entries = [{"repo": "supremeai", "pr": 1}, {"repo": "supremeai", "pr": 7}]
    result = spql.drain_follower_prs(entries, "supremeai", {})
    assert result["merged"] == [7]
    (argv,) = calls
    assert argv[argv.index("--subject") + 1] == "feat: y (#7)"
