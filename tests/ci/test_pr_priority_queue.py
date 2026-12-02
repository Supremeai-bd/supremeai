"""PR priority-queue guard — dynamic rank SSOT (cross-repo) regression gate.

বাংলা: খোলা PR-গুলোর প্রসেসিং-ক্রম config/pr_pipeline_queue.yaml-ই নির্ধারণ করে।
এই গার্ড তিনটি চুক্তি লক করে:
(১) ডাইনামিক র‍্যাঙ্কিং — rank = তালিকা-অবস্থান; rank-1 মার্জ হলে বাকিরা স্বয়ংক্রিয়ভাবে
    উঠে আসে (2→1); ডুপ্লিকেট (repo, pr) এন্ট্রি নিষিদ্ধ;
(২) cross-repo সদস্যতা কখনো বাদ নয় — repo ফিল্ড বাধ্যতামূলক ও জানা-রিপোই হতে হবে;
(৩) এজেন্ট-রি-র‍্যাঙ্ক চুক্তি — প্রতিটি এন্ট্রিতে reason + বৈধ level/lane, এবং
    rules.yml-এর pr_pipeline_policy এই কিউ-সিস্টেম ডকুমেন্ট করতেই হবে।
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "config" / "pr_pipeline_queue.yaml"
RULES = ROOT / ".github" / "constitution" / "rules.yml"
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"

KNOWN_REPOS = {"supremeai", "supremeai-public"}
KNOWN_LANES = {"bridge", "agent", "owner-merge"}
KNOWN_LEVELS = {1, 2, 3}


def _queue() -> dict:
    return yaml.safe_load(QUEUE.read_text(encoding="utf-8"))


def test_entries_unique_and_queue_nonempty() -> None:
    """ডুপ্লিকেট (repo, pr) নিষিদ্ধ; কিউ শূন্য হলে বোর্ড-সুইপ প্রয়োজন।"""
    entries = _queue()["queue"]
    assert entries, "queue শূন্য — খোলা-PR বোর্ড-সুইপ করে পরিপূরক করো"
    seen: set[tuple[str, int]] = set()
    for entry in entries:
        key = (entry["repo"], entry["pr"])
        assert key not in seen, f"ডুপ্লিকেট কিউ-এন্ট্রি {key}"
        seen.add(key)


def test_entry_schema_valid() -> None:
    """প্রতিটি এন্ট্রি: জানা-repo (cross-repo), বৈধ level/lane, খালি-নয় এমন reason।"""
    for entry in _queue()["queue"]:
        assert entry["repo"] in KNOWN_REPOS, (
            f"repo '{entry['repo']}' অজানা — cross-repo মাত্রা বাদ গেল, যা নিষিদ্ধ"
        )
        assert isinstance(entry["pr"], int) and entry["pr"] > 0
        assert entry["level"] in KNOWN_LEVELS, "level অবশ্যই 1/2/3"
        assert entry["lane"] in KNOWN_LANES
        assert str(entry.get("reason", "")).strip(), "রি-র‍্যাঙ্ক/সিডিং-কারণ (reason) বাধ্যতামূলক"


def test_status_schema_and_fix_note_contract() -> None:
    """status: open|needs-fix|blocked; needs-fix/blocked হলে fix_note বাধ্যতামূলক।
    rank স্ট্যাটাস-দ্বারা বদলায় না — কেবল ড্রেইন-গেট (needs_fix_status policy)।"""
    for entry in _queue()["queue"]:
        status = entry.get("status", "open")
        assert status in {"open", "needs-fix", "blocked"}, f"#{entry['pr']}: অবৈধ status '{status}'"
        if status in {"needs-fix", "blocked"}:
            assert str(entry.get("fix_note", "")).strip(), (
                f"#{entry['pr']}: {status}-স্ট্যাটাসে fix_note বাধ্যতামূলক"
            )


def test_cross_repo_dimension_never_dropped() -> None:
    """পাবলিক-রিপো কিউ-সদস্যতা সর্বদা উপস্থিত — cross-repo অপশন মাথায় রাখা বাধ্যতামূলক।"""
    text = QUEUE.read_text(encoding="utf-8")
    assert "supremeai-public" in text, "public-রিপো কিউতে নেই — cross-repo অস্বীকার নিষিদ্ধ"
    assert "repo:" in text


def test_policy_documents_the_dynamic_queue() -> None:
    """rules.yml-এর pr_pipeline_policy ডাইনামিক-কিউ চুক্তি ডকুমেন্ট করতেই হবে।"""
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    pol = rules["pr_pipeline_policy"]
    for key in ("dynamic_priority_queue", "single_next_rerun", "agent_re_rank_via_mcp", "cross_repo_invariant"):
        assert key in pol, f"pr_pipeline_policy-তে '{key}' নেই"
    assert "pr_pipeline_queue.yaml" in pol["dynamic_priority_queue"]


def test_guard_itself_is_wired_into_ci() -> None:
    """এই গার্ড পাইপলাইনের উভয় pytest-টিয়ারে ওয়্যার্ড-আছে কি না (#116-শ্রেণি)।"""
    raw = PIPELINE.read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_pr_priority_queue.py") >= 2, (
        "গার্ড-টেস্ট অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )
