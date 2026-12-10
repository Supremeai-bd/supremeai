"""বাংলা: লেবেল-SSOT + invariant guard-এর hermetic টেস্ট (#2049)।

কোনো নেটওয়ার্ক/gh কল নেই — `Policy`/`plan_changes` খাঁটি ফাংশন, তাই fixture দিয়েই
সব কেস চালানো যায়। লাইভ লঙ্ঘনের জন্য `label_invariant_guard.py --check` আলাদা
(এবং সেটাই gated), এখানে শুধু **নিয়মগুলো** প্রমাণ করা হয়।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ci"))

from label_invariant_guard import Policy, evaluate  # noqa: E402
from label_migrate import plan_changes  # noqa: E402

SSOT = ROOT / "config/labels.yml"
POLICY_JSON = ROOT / "infrastructure/mcp-control-plane/sidecars/issue_label_policy.json"
GENERATOR = ROOT / "scripts/ci/generate_label_policy.py"


@pytest.fixture(scope="module")
def policy() -> Policy:
    return Policy.load()


def rules(found) -> set[tuple[str, str]]:
    return {(violation.kind, violation.rule) for violation in found}


# ── SSOT নিজেই ──────────────────────────────────────────────────────────────

def test_ssot_is_valid_yaml_with_one_declaration_per_label():
    data = yaml.safe_load(SSOT.read_text(encoding="utf-8"))
    names = [entry["name"] for entry in data["labels"]]
    assert len(names) == len(set(names)), "a label must be declared exactly once"
    assert all(entry["axis"] in data["axes"] for entry in data["labels"])
    assert all(entry["lifecycle"] in {"live", "dead", "retired"} for entry in data["labels"])


def test_every_axis_declares_whether_it_is_exactly_one():
    data = yaml.safe_load(SSOT.read_text(encoding="utf-8"))
    for name, axis in data["axes"].items():
        assert isinstance(axis.get("exactly_one"), bool), f"axis {name} must be explicit"


def test_retired_labels_always_name_a_successor():
    data = yaml.safe_load(SSOT.read_text(encoding="utf-8"))
    declared = {entry["name"] for entry in data["labels"]}
    for entry in data["labels"]:
        if entry["lifecycle"] == "retired":
            assert entry.get("replaces") in declared, f"{entry['name']} retires without a successor"


# ── generator ───────────────────────────────────────────────────────────────

def test_generator_output_is_current():
    """বাংলা: SSOT বদলে generator চালাতে ভুলে গেলে এখানেই ধরা পড়বে।"""
    result = subprocess.run([sys.executable, str(GENERATOR), "--check"],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_generator_is_idempotent():
    """বাংলা: দুইবার চালালে বাইট-হুবহু একই আউটপুট (diff শূন্য)।"""
    before = {path: path.read_bytes() for path in (POLICY_JSON, ROOT / "docs/generated/LABEL_POLICY.md")}
    subprocess.run([sys.executable, str(GENERATOR)], check=True, capture_output=True, timeout=120)
    after = {path: path.read_bytes() for path in before}
    assert before == after


def test_generated_policy_carries_the_new_contract():
    payload = json.loads(POLICY_JSON.read_text(encoding="utf-8"))
    assert payload["version"] == 2
    assert payload["generated_from"] == "config/labels.yml"
    assert payload["axes"]["claim"]["exactly_one"] is True
    invariant = payload["axes"]["claim"]["invariants"][0]
    assert invariant["id"] == "has-pr-implies-not-unclaimed"
    assert "status:unclaimed" in invariant["forbid"]
    # বাংলা: retired লেবেল কখনো "নতুন লেবেল বানানোর অনুমতি" তালিকায় থাকবে না।
    retired = {name for name, record in payload["lifecycle"].items() if record["status"] == "retired"}
    assert not (retired & set(payload["system_exact"]))
    assert not (retired & {name for names in payload["human"].values() for name in names})


# ── guard নিয়ম ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("labels", "expected"), [
    # বাংলা: আজকের লাইভ লঙ্ঘন — এটাই মূল নিয়ম।
    (["has-pr", "status:unclaimed", "P1-high", "type:bug"],
     {("conflict", "has-pr-implies-not-unclaimed")}),
    # দুই claim
    (["status:claimed", "status:unclaimed", "no-pr", "P1-high", "type:bug"],
     {("conflict", "exactly_one")}),
    # claim নেই (অসম্পূর্ণতা, পরস্পরবিরোধিতা নয়)
    (["no-pr", "P1-high", "type:bug"], {("missing", "exactly_one")}),
    # দুই priority
    (["status:claimed", "no-pr", "P1-high", "P2-medium", "type:bug"],
     {("conflict", "exactly_one")}),
    # retired নাম + উত্তরসূরি একসাথে
    (["status:claimed", "no-pr", "P1-high", "P1-major", "type:bug"],
     {("conflict", "alias-duplicate")}),
    # queue_*/hold_* alias
    (["status:claimed", "no-pr", "P1-high", "queue:needs-fix", "hold:needs-fix", "type:bug"],
     {("conflict", "alias-duplicate")}),
    # পরিষ্কার
    (["status:claimed", "has-pr", "P1-high", "type:bug"], set()),
    # ledger claim-মুক্ত, কিন্তু priority লাগবেই
    (["type:ledger", "P3-low"], set()),
    (["type:ledger"], {("missing", "exactly_one")}),
])
def test_invariants(policy, labels, expected):
    assert rules(evaluate(policy, 1, labels)) == expected


def test_self_test_mode_agrees_with_the_library():
    """বাংলা: `--self-test` সবুজ — মানে guard-এর নিজের কেস আর ফাংশন একই কথা বলে।"""
    result = subprocess.run([sys.executable, str(ROOT / "scripts/ci/label_invariant_guard.py"), "--self-test"],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_offline_mode_reads_a_fixture_and_exits_one_on_conflict(tmp_path):
    fixture = tmp_path / "items.json"
    fixture.write_text(json.dumps([{"number": 7, "labels": ["has-pr", "status:unclaimed", "P1-high", "type:bug"]}]),
                       encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci/label_invariant_guard.py"),
         "--offline", "--fixture", str(fixture)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 1, "a contradiction must fail the gate"
    assert "#7" in result.stdout and "has-pr-implies-not-unclaimed" in result.stdout


def test_missing_axes_do_not_fail_the_gate_but_conflicts_do(tmp_path):
    """বাংলা: অসম্পূর্ণতা (লেবেলই নেই) গেটের রঙ বদলায় না — কিন্তু --strict-এ বদলায়।"""
    fixture = tmp_path / "items.json"
    fixture.write_text(json.dumps([{"number": 8, "labels": ["no-pr"]}]), encoding="utf-8")
    base = [sys.executable, str(ROOT / "scripts/ci/label_invariant_guard.py"),
            "--offline", "--fixture", str(fixture)]
    assert subprocess.run(base, capture_output=True, timeout=120).returncode == 0
    assert subprocess.run(base + ["--strict"], capture_output=True, timeout=120).returncode == 1


# ── মাইগ্রেশন পরিকল্পনা ────────────────────────────────────────────────────

def test_plan_is_a_fixpoint(policy):
    """বাংলা: পরিকল্পনা প্রয়োগ করলে conflicts **শূন্য** হবে, নাহলে স্ক্রিপ্ট অর্থহীন।"""
    items = [{"number": 11, "labels": ["has-pr", "status:unclaimed", "P1-major", "P1-high", "type:bug"]}]
    changes = plan_changes(policy, items)
    assert changes, "a contradictory item must produce a plan"
    updated = set(items[0]["labels"])
    for change in changes:
        updated -= set(change.remove)
        updated |= set(change.add)
    assert not [v for v in evaluate(policy, 11, sorted(updated)) if v.kind == "conflict"]


def test_plan_removes_the_retired_name_and_keeps_the_canon(policy):
    items = [{"number": 12, "labels": ["status:claimed", "no-pr", "P1-high", "P1-major", "type:bug"]}]
    changes = plan_changes(policy, items)
    removals = [name for change in changes for name in change.remove]
    additions = [name for change in changes for name in change.add]
    assert "P1-major" in removals and "P1-major" not in additions
    assert "P1-high" not in removals


def test_plan_never_touches_live_work_state_on_alias_only_items(policy):
    """বাংলা: শুধু alias-দ্বৈত থাকলে claim/priority সিদ্ধান্তে হাত পড়ে না।"""
    items = [{"number": 13, "labels": ["status:claimed", "no-pr", "P1-high", "queue:needs-fix",
                                       "hold:needs-fix", "type:bug"]}]
    changes = [change for change in plan_changes(policy, items, only="alias-duplicate")]
    removals = {name for change in changes for name in change.remove}
    assert removals == {"queue:needs-fix"}
    assert all(not change.add for change in changes)


def test_has_pr_plan_promotes_to_claimed_not_to_a_fake_assignee(policy):
    items = [{"number": 14, "labels": ["has-pr", "status:unclaimed", "P1-high", "type:bug"]}]
    changes = plan_changes(policy, items)
    assert [(change.remove, change.add) for change in changes] == [(["status:unclaimed"], ["status:claimed"])]
    assert all(change.reason for change in changes), "every change must carry its reason"


def test_retired_names_stay_readable_even_after_the_canon_moves():
    """বাংলা: লেখা হয় ক্যাননে, কিন্তু **পড়া** হয় পুরনো নামেও — এই বাগ তিনবার ফিরেছে।

    প্রথমে `queue:needs-fix` কে `hold:needs-fix`-এ alias করার পর writers ঠিক হলো,
    কিন্তু **readers** থেকে পুরনো নাম সরে গেল — ফলে পুরনো নামওয়ালা PR "সুস্থ" দেখাত
    (parallel CI চালু হয়ে যেত)। তাই এখন `retired_names(axis=...)` আলাদা করে রাখা।
    """
    policy = Policy.load()
    retired_queue = policy.retired_names("queue")
    assert "queue:needs-fix" in retired_queue
    assert policy.retired_names() >= retired_queue
    # বাংলা: priority/area retired নামগুলো hold-লেবেল নয় — ওদের এই তালিকায় ঢোকা বারণ।
    assert policy.retired_names("queue").isdisjoint({"P1-major", "area:security"})
    # লেখার পথ এখনো ক্যাননে যায়
    assert policy.canonical("queue:needs-fix") == "hold:needs-fix"


def test_hold_labels_contain_every_queue_retired_name():
    """বাংলা: landing/parallel গার্ডের HOLD_LABELS-এ প্রতিটি retired queue-নাম থাকতেই হবে।"""
    import label_invariant_guard
    from label_github_io import retired_labels
    policy = label_invariant_guard.Policy.load()
    hold = set(policy.retired_names("queue")) | {"hold:needs-fix"}
    assert set(retired_labels("queue")) <= hold
    assert "queue:needs-fix" in retired_labels("queue")
