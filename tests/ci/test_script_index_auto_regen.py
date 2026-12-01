"""Script-index freshness automation guard — self-healing STALE gate.

বাংলা: scripts/ops/_INDEX.md অটো-জেনারেটেড; নতুন script যোগ হলে PR-ব্রাঞ্চে
Tier-1 STALE-গেট ব্যর্থ হয় (লাইভ-শিক্ষা: #1124-শ্রেণি)। চুক্তি:
(১) Tier-1-এ দুই-গার্ড স্প্লিট-স্টেপ — ভুল-স্টেপ-অ্যাট্রিবিউশন নিষিদ্ধ (wrong-log ফিক্স);
(২) ops-maintenance-এ script-index-auto-regen জব — main-স্টেল হলে auto-PR (self-heal);
(৩) গার্ড-নিজে CI-উভয়-টিয়ারে ওয়্যার্ড।
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
OPS = ROOT / ".github" / "workflows" / "ops-maintenance.yml"


def test_tier1_guards_are_split_into_honest_steps() -> None:
    """workflow-job-name ও script-index আলাদা-স্টেপ — combined-step ভুল-অ্যাট্রিবিউশন নিষিদ্ধ।"""
    raw = PIPELINE.read_text(encoding="utf-8")
    assert "Check workflow job names and generated script index" not in raw, (
        "combined-স্টেপ ফেরত এলে লগ আবার ভুল-পথ দেখাবে — স্প্লিট বজায় রাখো"
    )
    assert raw.count("Check workflow job names") >= 1
    assert raw.count("Check generated script index freshness") >= 1
    # গেট-নিজে অক্ষত (রিগ্রেশন-না): দুটো guard-ই চলতে হবে
    assert "workflow_job_name_guard.py --check" in raw
    assert "generate_script_index.py --check-committed" in raw


def test_auto_regen_job_is_wired() -> None:
    """ops-maintenance-এ auto-regen জব — স্টেল হলে auto-PR, নয়তো খোলা PR আটকে থাকে।"""
    raw = OPS.read_text(encoding="utf-8")
    assert "script-index-auto-regen:" in raw
    assert "generate_script_index.py" in raw
    assert "gh pr create" in raw


def test_guard_itself_is_wired_into_ci() -> None:
    """এই গার্ড পাইপলাইনের উভয় pytest-টিয়ারে ওয়্যার্ড-আছে কি না (#116-শ্রেণি)।"""
    raw = PIPELINE.read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_script_index_auto_regen.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )
