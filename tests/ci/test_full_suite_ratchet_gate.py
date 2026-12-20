"""tests/ci/test_full_suite_ratchet_gate.py — #1580 Phase 1z full-suite known-red ratchet.

বাংলা: গেটটি আগে মৃত `backend/` path ও শুধু `tests/`-প্রিফিক্স node-id-এ বাঁধা ছিল, তাই
monorepo-র `core/tests/…` / `gateway/…` ফেইল দেখতেই পেত না। এই টেস্ট লক করে —
১. তিন suite-এর short-summary node-id পার্স হয় (caplog নয়েজ বাদ, parametrize-স্পেস অক্ষত),
২. প্রতিটি output/rc জোড়া আলাদাভাবে fail-closed,
৩. baseline-এর বাইরে নতুন ফেইল → rc 1; ভেতরে → rc 0; সবুজ-হওয়া baseline → শুধু warning,
৪. `--write-current` রিফ্রেশ artifact লেখে, এবং কমিট করা baseline বৈধ।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "full_suite_ratchet_gate.py"
BASELINE = ROOT / "config" / "ci" / "full-suite-baseline.json"


def _load():
    spec = importlib.util.spec_from_file_location("full_suite_ratchet_gate_1580", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("full_suite_ratchet_gate_1580", m)
    spec.loader.exec_module(m)
    return m


gate = _load()

CORE_OUT = """\
..F.E
=========================== short test summary info ============================
FAILED core/tests/unit_light/test_feature_flags.py::test_status_structure - AssertionError: x
FAILED core/tests/core/test_x.py::TestA::test_param[a b - c] - assert 1 == 2
ERROR core/tests/byoc/test_cloud_connector.py
ERROR    core.app_builder:app_builder.py:166 Database health check failed
2 failed, 3 passed, 1 error in 1.00s
"""
GATEWAY_OUT = """\
FAILED gateway/tests/routes/test_external_agents_admin.py::TestRegistryEntry::test_entry
FAILED gateway/agents/runner/tests/test_agent_runner.py::test_steps
2 failed, 10 passed in 1.00s
"""
TESTS_OUT = "12 passed in 1.00s\n"


def _write(tmp_path: Path, name: str, text: str) -> str:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


def _baseline(tmp_path: Path, entries: list[str]) -> str:
    p = tmp_path / "baseline.json"
    p.write_text(json.dumps({"_meta": {"x": 1}, "known_red": entries}), encoding="utf-8")
    return str(p)


def _run(tmp_path, outputs: list[tuple[str, int]], baseline: list[str], *extra: str) -> int:
    files = [_write(tmp_path, f"out{i}.txt", text) for i, (text, _) in enumerate(outputs)]
    argv = [*files]
    for _, rc in outputs:
        argv += ["--pytest-rc", str(rc)]
    argv += ["--baseline", _baseline(tmp_path, baseline), *extra]
    return gate.main(argv)


ALL_RED = {
    "core/tests/unit_light/test_feature_flags.py::test_status_structure",
    "core/tests/core/test_x.py::TestA::test_param[a b",
    "core/tests/byoc/test_cloud_connector.py",
    "gateway/tests/routes/test_external_agents_admin.py::TestRegistryEntry::test_entry",
    "gateway/agents/runner/tests/test_agent_runner.py::test_steps",
}


def test_parses_monorepo_node_ids_and_skips_caplog_noise():
    got = gate.parse_failure_node_ids(CORE_OUT + GATEWAY_OUT)
    assert "core/tests/unit_light/test_feature_flags.py::test_status_structure" in got
    assert "core/tests/byoc/test_cloud_connector.py" in got  # collection error
    assert "gateway/agents/runner/tests/test_agent_runner.py::test_steps" in got
    assert not any("app_builder" in n for n in got)  # `ERROR    logger:` নয়েজ
    assert len(got) == 5


def test_parametrize_id_with_spaces_kept_until_message_separator():
    got = gate.parse_failure_node_ids("FAILED tests/test_a.py::test_p[x y] - boom\n")
    assert got == {"tests/test_a.py::test_p[x y]"}
    got = gate.parse_failure_node_ids("FAILED tests/test_a.py::test_p[x y]\n")
    assert got == {"tests/test_a.py::test_p[x y]"}


def test_all_failures_known_passes(tmp_path):
    rc = _run(tmp_path, [(CORE_OUT, 1), (GATEWAY_OUT, 1), (TESTS_OUT, 0)], sorted(ALL_RED))
    assert rc == 0


def test_new_failure_outside_baseline_blocks(tmp_path, capsys):
    known = sorted(ALL_RED - {"gateway/agents/runner/tests/test_agent_runner.py::test_steps"})
    rc = _run(tmp_path, [(CORE_OUT, 1), (GATEWAY_OUT, 1), (TESTS_OUT, 0)], known)
    assert rc == 1
    assert "gateway/agents/runner/tests/test_agent_runner.py::test_steps" in capsys.readouterr().out


def test_baseline_entry_now_green_is_advisory_only(tmp_path, capsys):
    rc = _run(
        tmp_path,
        [(CORE_OUT, 1), (GATEWAY_OUT, 1), (TESTS_OUT, 0)],
        [*sorted(ALL_RED), "tests/test_fixed_meanwhile.py::test_ok"],
    )
    assert rc == 0
    assert "tests/test_fixed_meanwhile.py::test_ok" in capsys.readouterr().out


def test_missing_baseline_file_treats_every_failure_as_new(tmp_path):
    out = _write(tmp_path, "o.txt", GATEWAY_OUT)
    rc = gate.main([out, "--pytest-rc", "1", "--baseline", str(tmp_path / "absent.json")])
    assert rc == 1


@pytest.mark.parametrize(
    ("text", "rc"),
    [
        (TESTS_OUT, 2),  # usage / interrupted
        (TESTS_OUT, 5),  # nothing collected
        ("1 failed in 1s\n", 1),  # rc=1 but no summary lines (parse mismatch)
        (GATEWAY_OUT, 0),  # rc=0 but FAILED lines present
    ],
)
def test_each_suite_is_fail_closed(tmp_path, text, rc):
    # অন্য suite সবুজ হলেও একটি অসঙ্গত জোড়া পুরো গেট ব্লক করে।
    assert _run(tmp_path, [(TESTS_OUT, 0), (text, rc)], sorted(ALL_RED)) == 1


def test_output_rc_count_mismatch_is_fail_closed(tmp_path):
    a = _write(tmp_path, "a.txt", TESTS_OUT)
    b = _write(tmp_path, "b.txt", TESTS_OUT)
    assert gate.main([a, b, "--pytest-rc", "0", "--baseline", _baseline(tmp_path, [])]) == 1


def test_missing_output_file_is_fail_closed(tmp_path):
    rc = gate.main([str(tmp_path / "nope.txt"), "--pytest-rc", "0", "--baseline", _baseline(tmp_path, [])])
    assert rc == 1


def test_broken_baseline_is_fail_closed(tmp_path):
    out = _write(tmp_path, "o.txt", TESTS_OUT)
    bad = tmp_path / "bad.json"
    bad.write_text('{"known_red": "not-a-list"}', encoding="utf-8")
    assert gate.main([out, "--pytest-rc", "0", "--baseline", str(bad)]) == 1


def test_write_current_emits_refresh_artifact(tmp_path):
    target = tmp_path / "current.json"
    rc = _run(
        tmp_path,
        [(CORE_OUT, 1), (GATEWAY_OUT, 1)],
        [],
        "--write-current",
        str(target),
    )
    assert rc == 1  # artifact লেখা সিদ্ধান্ত বদলায় না
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["known_red"] == sorted(ALL_RED)
    assert gate.load_baseline(target) == ALL_RED  # রিফ্রেশ-যোগ্য ফরম্যাট


def test_default_baseline_is_repo_anchored():
    assert gate.DEFAULT_BASELINE == BASELINE


# ── অডিট 2026-12-09 (P0-৫): ঋণ আসলে কমুক — stale এন্ট্রি প্রুন ──────────────


def test_prune_stale_removes_only_stale_entries_and_keeps_meta(tmp_path, capsys):
    """Given baseline-এ ২টি এন্ট্রি, যার ১টি এখন পাস করে
    When `--prune-stale` দিয়ে চালানো হয়
    Then ফাইল থেকে শুধু স্টেলটাই যায়, `_meta` ও জীবিত এন্ট্রি অক্ষত থাকে (rc=0)।"""
    stale = "core/tests/core/test_x.py::TestA::test_param[a b"
    live = "core/tests/byoc/test_cloud_connector.py"
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps({"_meta": {"issue": "#1580"}, "known_red": [live, stale]}),
        encoding="utf-8",
    )
    out = _write(tmp_path, "out0.txt", f"FAILED {live} - boom\n1 failed in 0.1s\n")

    rc = gate.main(
        [out, "--pytest-rc", "1", "--baseline", str(baseline_path), "--prune-stale"]
    )

    assert rc == 0
    data = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert data["_meta"] == {"issue": "#1580"}, "prune must not touch _meta"
    assert data["known_red"] == [live]
    assert "প্রুন" in capsys.readouterr().out


def test_without_prune_flag_stale_entries_are_only_a_warning(tmp_path, capsys):
    """Given একই ইনপুট কিন্তু `--prune-stale` নেই
    When গেট চলে
    Then বেসলাইন অপরিবর্তিত থাকে (advisory আচরণ অটুট) আর একটি WARNING ছাপে।"""
    stale = "core/tests/core/test_x.py::TestA::test_param[a b"
    live = "core/tests/byoc/test_cloud_connector.py"
    baseline_path = tmp_path / "baseline.json"
    original = json.dumps({"_meta": {"issue": "#1580"}, "known_red": [live, stale]})
    baseline_path.write_text(original, encoding="utf-8")
    out = _write(tmp_path, "out0.txt", f"FAILED {live} - boom\n1 failed in 0.1s\n")

    rc = gate.main([out, "--pytest-rc", "1", "--baseline", str(baseline_path)])

    assert rc == 0, "stale এন্ট্রি ব্লক করবে না — অগ্রগতি শাস্তি পাবে না"
    assert baseline_path.read_text(encoding="utf-8") == original, "flag ছাড়া ফাইল বদলাবে না"
    captured = capsys.readouterr().out
    assert "WARNING" in captured and stale in captured


def test_prune_stale_never_creates_a_baseline_that_was_absent(tmp_path, capsys):
    """Given baseline ফাইলই নেই (ফাঁকা সেট = ঋণহীন)
    When `--prune-stale` দিয়ে চালানো হয়
    Then rc=0 (প্রুন করার মতো কিছুই নেই) এবং ফাইলটা নিজে থেকে তৈরি হয় না —
    নীরবে একটি নতুন baseline বানিয়ে ঋণ "মাফ" করা চলবে না।"""
    out = _write(tmp_path, "out0.txt", "1 passed in 0.1s\n")
    absent = tmp_path / "absent.json"

    rc = gate.main([out, "--pytest-rc", "0", "--baseline", str(absent), "--prune-stale"])

    assert rc == 0
    assert not absent.exists(), "অনুপস্থিত baseline নিজে থেকে তৈরি হবে না"


def test_committed_baseline_is_valid_and_monorepo_scoped():
    entries = gate.load_baseline(BASELINE)
    # Zero-debt endpoint (2026-12-20, #2375): `known_red: []` is the GOAL
    # state, not a broken file — an empty list makes the ratchet STRICTER
    # (every failure is "new"). Validity = well-formed snapshot, not
    # non-emptiness; the non-empty behaviour is covered by the tmp_path
    # tests above.
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert isinstance(data.get("known_red"), list), "baseline must be {known_red: [...]}"
    assert data["known_red"] == sorted(data["known_red"]), "keep baseline sorted (reviewable diffs)"
    assert len(data["known_red"]) == len(entries), "no duplicate entries"
    for node in entries:
        assert node.startswith(("core/", "gateway/", "tests/")), node
        assert gate.parse_failure_node_ids(f"FAILED {node}\n") == {node}, node


# ── Task 9 Phase 3 (issue #1872): flaky vs regression শ্রেণিবিন্যাস ─────────


def _quarantine(tmp_path: Path, entries: list[str]) -> str:
    p = tmp_path / "flaky_quarantine.json"
    p.write_text(json.dumps({"flaky": entries}), encoding="utf-8")
    return str(p)


def test_flaky_quarantine_passes_with_warning_and_is_not_debt(tmp_path, capsys):
    """Given quarantine-ভুক্ত একটি ফেইল (known_red ঋণ নয়)
    When গেট চলে
    Then warn-সহ PASS (rc=0), বার্তায় 'quarantine' দৃশ্যমান।"""
    node = "tests/test_flaky_thing.py::test_jitter"
    rc = _run(
        tmp_path,
        [(f"FAILED {node} - AssertionError: timing\n1 failed in 1.00s\n", 1)],
        [],
        "--flaky-quarantine",
        _quarantine(tmp_path, [node]),
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "quarantine" in out
    assert node in out


def test_classify_flaky_rerun_separates_flaky_from_regression(tmp_path, capsys):
    """Given দুইটি নতুন ফেইল — একটি রি-রানে পাস করে (flaky), অন্যটি না (regression)
    When --classify-flaky চালু থাকে
    Then flaky ব্লক করে না; regression ব্লক করে (rc=1) এবং রিপোর্ট লেখা হয়।"""
    import textwrap

    runner = tmp_path / "fake_pytest.py"
    runner.write_text(
        textwrap.dedent(
            """\
            import sys
            node = sys.argv[1]
            sys.exit(0 if "flaky" in node else 1)
            """
        ),
        encoding="utf-8",
    )
    report = tmp_path / "flaky_report.json"
    rc = _run(
        tmp_path,
        [
            (
                "FAILED tests/test_a_flaky.py::test_x - timing\n"
                "FAILED tests/test_b.py::test_y - boom\n"
                "2 failed in 1.00s\n",
                1,
            )
        ],
        [],
        "--flaky-quarantine",
        _quarantine(tmp_path, []),
        "--classify-flaky",
        f"{sys.executable} {runner}",
        "--write-flaky-report",
        str(report),
    )
    out = capsys.readouterr().out
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["flaky_confirmed"] == ["tests/test_a_flaky.py::test_x"]
    assert data["regression"] == ["tests/test_b.py::test_y"]
    assert "flaky" in out  # শ্রেণিবিন্যাস বার্তা দৃশ্যমান
    assert rc == 1  # regression থাকায় ব্লক


def test_classify_failing_tests_unit(tmp_path):
    """Given একটি স্টাব রি-রান কমান্ড (flaky নামের নোড পাস করে)
    When classify_failing_tests চলে ২ ট্রাই পর্যন্ত
    Then পাস-করা নোড flaky, বাকি regression; cap-এর বাইরের নোড regression-ই থাকে।"""
    import textwrap

    runner = tmp_path / "stub.py"
    runner.write_text(
        textwrap.dedent(
            """\
            import sys
            sys.exit(0 if "flaky" in sys.argv[1] else 1)
            """
        ),
        encoding="utf-8",
    )
    nodes = [
        "tests/test_a_flaky.py::test_x",
        "tests/test_b.py::test_y",
    ]
    flaky, regression = gate.classify_failing_tests(
        nodes, [sys.executable, str(runner)], tries=2, max_nodes=1
    )
    assert flaky == ["tests/test_a_flaky.py::test_x"]
    # cap=1 — দ্বিতীয় নোড cap-এর বাইরে, regression-ই থাকবে (কখনো নীরবে বাদ নয়)
    assert regression == ["tests/test_b.py::test_y"]


def test_flaky_report_written_even_without_classify(tmp_path):
    """Given খালি --classify-flaky (বিশুদ্ধ পার্স-মোড) কিন্তু --write-flaky-report
    When নতুন ফেইল থাকে
    Then রিপোর্টে সব নতুন ফেইল regression হিসেবে (শ্রেণিবিন্যাস ছাড়া কোনো flaky দাবি নেই)।"""
    report = tmp_path / "rep.json"
    rc = _run(
        tmp_path,
        [("FAILED tests/test_new.py::test_z - boom\n1 failed in 1.00s\n", 1)],
        [],
        "--flaky-quarantine",
        _quarantine(tmp_path, []),
        "--write-flaky-report",
        str(report),
    )
    assert rc == 1
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["flaky_confirmed"] == []
    assert data["regression"] == ["tests/test_new.py::test_z"]


def test_committed_flaky_quarantine_is_valid_and_empty():
    """Given কমিটেড scripts/ci/flaky_quarantine.json
    When লোড হয়
    Then বৈধ ফরম্যাট ও শূন্য তালিকা (নতুন quarantine = দৃশ্যমান PR diff)।"""
    data = json.loads((ROOT / "scripts" / "ci" / "flaky_quarantine.json").read_text(encoding="utf-8"))
    assert data["flaky"] == []
