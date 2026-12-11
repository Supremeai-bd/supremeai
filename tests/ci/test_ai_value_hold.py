"""AI উপকার <৪০ → CI-ব্যর্থতার মতো hold (owner, ২০২৬-১২-১১): merge নয়, queue/bundle-এর বাইরে, admin Close/Approve।"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci import ai_pr_review as review
from scripts.ci import ai_review_panel as panel
from scripts.ci import ai_value_hold as vh
from scripts.ci import owner_approval as oa
from scripts.ci.pr_queue_consolidation import exclusion_reason
from scripts.ci.pr_queue_recheck_policy import can_reenter_rank_after_fix
ROOT = Path(__file__).resolve().parents[2]
BOTH = {vh.LABEL, vh.MARKER_LABEL}
REPO = "Supremeai-bd/supremeai"


class FakeApi:
    def __init__(self, pr):
        self.pr, self.calls = pr, []

    def __call__(self, *args, payload=None, check=True):
        self.calls.append((args, payload))
        return {} if args[0] == "-X" else self.pr

    def writes(self, method):
        return [(args[2], payload) for args, payload in self.calls if args[:2] == ("-X", method)]


def _pr(number, labels, author="SaifulHaqueNiloy"):
    return {"number": number, "state": "open", "user": {"login": author}, "labels": [{"name": n} for n in labels]}


@pytest.mark.parametrize("value,prior,labels,want", [
    (None, "d1", BOTH, ("none", "d1")),            # LLM রায় নেই → অক্ষত
    (39, "", set(), ("add", "d1")),                 # নতুন low-value → hold
    (39, "d0", BOTH, ("none", "d1")),               # নতুন commit, এখনো low → hold থাকে (record নতুন diff)
    (39, "d0", set(), ("add", "d1")),               # আগের diff-এ override, কিন্তু নতুন কোড → আবার hold
    (39, "d1", set(), ("none", "d1")),              # এই diff-এ admin Approve (দুটোই সরেছে) → override মান্য
    (39, "d1", {vh.MARKER_LABEL}, ("clear", "d1")),  # admin হাতে hold:needs-fix সরালেন → মার্কারও সরে
    (40, "d0", BOTH, ("remove", "")),               # উন্নতি → AI নিজের hold সরায়
    (90, "", {vh.LABEL}, ("none", "")),             # মার্কার নেই = মানুষের hold → কখনো সরায় না
])
def test_decide_is_ci_failure_like_and_respects_owner_override(value, prior, labels, want):
    assert vh.decide(value, 40, "d1", prior, set(labels)) == want


def test_threshold_zero_disables_and_panel_floor_matches_hold():
    assert vh.decide(5, 0, "d1", "", set()) == ("none", "")
    assert panel.LOW_VALUE == review.DEFAULT_POLICY["low_value_hold"] == 40
    assert panel.score_overrides({"value": 39, "security_risk": 0})[0] == "REVIEW"


def test_settle_failed_label_write_is_not_recorded_as_override():
    hold, msg = vh.settle(20, 40, "d1", None, set(), lambda action: False)
    assert (hold, msg) == ("", "")  # বাংলা: পরের রান আবার hold দেবে
    hold, msg = vh.settle(20, 40, "d1", None, set(), lambda action: action == "add")
    assert hold == "d1" and "20/100" in msg and "Close" in msg and "Approve" in msg


def test_apply_only_touches_its_two_labels():
    seen: list[list[str]] = []

    def run(cmd):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert vh.apply(REPO, 7, "add", run) and vh.apply(REPO, 7, "remove", run) and vh.apply(REPO, 7, "none", run)
    flat = " ".join(" ".join(c) for c in seen)
    assert "labels[]=hold:needs-fix" in flat and "labels[]=ai:low-value" in flat
    assert flat.count("DELETE") == 2 and "ai%3Alow-value" in flat and "hold%3Aneeds-fix" in flat
    assert "/merge" not in flat and "/reviews" not in flat and "state" not in flat


def test_hold_blocks_queue_rank_reentry_and_consolidation():
    green = {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": []}
    assert can_reenter_rank_after_fix(green, {vh.LABEL}) is True  # মানুষের hold: আগের প্রমাণসহ-ছাড়া পথ অক্ষত
    assert can_reenter_rank_after_fix(green, BOTH) is False
    assert exclusion_reason({"labels": sorted(BOTH), "ci": "ok", "ai": "REVIEW"})


def test_owner_approve_releases_ai_hold_but_never_a_human_hold():
    api = FakeApi(_pr(5, sorted(BOTH)))
    result = oa.approved(REPO, 5, "paykaribazaronline", api=api, waker=lambda r: True)
    assert result == {"released": True, "action": "wake_rank1", "reason": "ai_low_value_override"}
    deleted = {path for path, _ in api.writes("DELETE")}
    assert {f"repos/{REPO}/issues/5/labels/hold%3Aneeds-fix", f"repos/{REPO}/issues/5/labels/ai%3Alow-value"} <= deleted
    human = FakeApi(_pr(6, [vh.LABEL]))
    assert oa.approved(REPO, 6, "paykaribazaronline", api=human)["released"] is False
    assert not human.writes("DELETE")


def test_landing_waits_for_ai_review_and_approve_event_reaches_marked_prs():
    pipeline = yaml.safe_load((ROOT / ".github/workflows/unified-pipeline.yml").read_text(encoding="utf-8"))
    gate = pipeline["jobs"]["rank-landing-gate"]
    assert "ai-pr-review" in gate["needs"] and gate["if"].lstrip().startswith("always()")
    controller = yaml.safe_load((ROOT / ".github/workflows/pr-queue-controller.yml").read_text(encoding="utf-8"))
    job = controller["jobs"]["release-owner-hold"]
    assert "'ai:low-value'" in job["if"] and "'ai:low-value'" in job["concurrency"]["group"]
    labels = yaml.safe_load((ROOT / "config/labels.yml").read_text(encoding="utf-8"))["labels"]
    assert any(item["name"] == vh.MARKER_LABEL for item in labels)
