"""বাংলা: লেবেল-ব্যবহারের অডিট hermetic টেস্ট (#2049)।

GitHub-এ কোনো কল নেই — `offline_counts` দিয়ে লাইভ-সংখ্যা বদলানো যায়, তাই তিনটি
শ্রেণি (used / dormant / unused) আলাদা করে প্রমাণ করা যায়।
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ci"))

import label_usage_audit as audit  # noqa: E402

# বাংলা: পুরো রিপো স্ক্যান (~৭০s) একবারই — প্রতিটি টেস্টে আবার নয়।
_SOURCES = audit.scan_sources(ROOT)
_REPORT: list | None = None
_CLASSIFY = audit.classify_lines


def classify(name, files=None):
    return _CLASSIFY(name, _SOURCES if files is None else files)


def test_classification_distinguishes_written_from_merely_named():
    """বাংলা: "০ লাইভ" মানে মৃত নয় — `handoff:coder`-এর মতো লেবেল কোড লেখে, কেউ ব্যবহার করেনি।"""
    written = audit.Usage("handoff:coder", "dead", ["a.py:1"], [], 0)
    assert written.classification == "dormant"

    read_only = audit.Usage("status:in-progress", "dead", [], ["b.py:2"], 0)
    assert read_only.classification == "read-only"

    dead = audit.Usage("area:deploy", "dead", [], [], 0)
    assert dead.classification == "unused"

    used = audit.Usage("P1-high", "live", ["c.py:3"], ["d.py:4"], 2)
    assert used.classification == "used"

    retired = audit.Usage("queue:needs-fix", "retired", ["e.py:5"], [], 0)
    assert retired.classification == "retired"


def test_write_vs_read_is_decided_by_context_not_by_presence():
    """বাংলা: একই নাম এক লাইনে লেখা, আরেক লাইনে কেবল পড়া — দুটো আলাদা মাপ।"""
    files = [(Path("scripts/agents/x.py"), [
        'labels = ["handoff:coder", "status:unclaimed"]',
        'if "handoff:coder" in labels:',
        '# handoff:coder কেবল মন্তব্যে',
    ])]
    writes, reads = classify("handoff:coder", files)
    assert writes == ["scripts/agents/x.py:1"]
    assert reads == ["scripts/agents/x.py:2"]  # মন্তব্য আচরণ নয় — গণনায় নেই


def test_a_missing_literal_is_not_declared_dead_when_its_family_exists():
    """বাংলা: `repo:supremeai-public` হয়তো f-string-এ (`f"repo:{repo}"`) — হুবহু নাম না পেলেও মৃত নয়।"""
    files = [(Path("scripts/agents/self_healing_reporter.py"), [
        'return ["bridge:queued", f"repo:{repo}", "area:ci"]',
    ])]
    writes, reads = classify("repo:supremeai-public", files)
    assert not writes and not reads  # হুবহু নাম নেই
    writes, reads = classify("repo:", files)
    assert writes, "family template must count as a write path"


def _report():
    """বাংলা: একবারই তৈরি — স্ক্যান ব্যয়বহুল আর ফলাফল স্থির (কোনো নেটওয়ার্ক নেই)।"""
    global _REPORT
    if _REPORT is not None:
        return _REPORT
    import yaml
    data = yaml.safe_load((ROOT / "config/labels.yml").read_text(encoding="utf-8"))
    report = []
    counts: dict[str, int] = {}
    for entry in data["labels"]:
        name = entry["name"]
        if "*" in name:
            continue
        writes, reads = classify(name)
        if not writes and not reads:
            writes, reads = classify(name.split(":")[0] + ":")
        report.append(audit.Usage(name, entry["lifecycle"], writes, reads, counts.get(name, 0)))
    _REPORT = report
    return report


def test_report_covers_every_declared_label_and_no_phantom():
    """বাংলা: SSOT-এর প্রতিটি নির্দিষ্ট লেবেল রিপোর্টে থাকে; পরিবার (`seq:*`) বাদ।"""
    names = {usage.name for usage in _report()}
    import yaml
    data = yaml.safe_load((ROOT / "config/labels.yml").read_text(encoding="utf-8"))
    declared = {entry["name"] for entry in data["labels"] if "*" not in entry["name"]}
    assert names == declared
    assert not any(name.endswith("*") for name in names)


def test_no_declared_label_is_unused_right_now():
    """বাংলা: রিপো-অবস্থা — যে লেবেল ঘোষিত, সে কোথাও লেখা বা পড়া হয়।

    এটাই "অবাস্তব লেবেল" ধরার আসল পরীক্ষা: নতুন কেউ SSOT-এ লেবেল যোগ করে কোথাও
    ব্যবহার না করলে এই টেস্ট ফেল করবে, আর অপসারণ-প্রার্থী নাম ধরে দেখা যাবে।
    """
    unused = [usage.name for usage in _report() if usage.classification == "unused"]
    assert not unused, f"declare-then-never-use labels: {unused}"


def test_unused_guard_is_hermetic_without_gh(monkeypatch, capsys):
    """বাংলা: nightly রোস্টারে gh token নেই — `--unused` লাইভ-গণনা ছাড়াই রায় দেয় (আগে exit 2 = রোস্টার লাল)।"""
    def no_gh(repo):
        raise RuntimeError("gh api failed: To get started with GitHub CLI, please run: gh auth login")
    monkeypatch.setattr(audit, "live_counts", no_gh)
    monkeypatch.setattr(audit, "scan_sources", lambda root: _SOURCES)
    assert audit.main(["--unused"]) == 0
    assert "no unused labels" in capsys.readouterr().out
    # বাংলা: পূর্ণ টেবিল/JSON লাইভ সংখ্যা দেখায় — সেখানে gh ব্যর্থতা আগের মতোই সৎ exit 2
    assert audit.main([]) == 2
