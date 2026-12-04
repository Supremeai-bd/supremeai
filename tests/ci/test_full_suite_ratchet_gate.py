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


def test_committed_baseline_is_valid_and_monorepo_scoped():
    entries = gate.load_baseline(BASELINE)
    assert entries, "committed baseline must exist and be non-empty"
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert data["known_red"] == sorted(data["known_red"]), "keep baseline sorted (reviewable diffs)"
    assert len(data["known_red"]) == len(entries), "no duplicate entries"
    for node in entries:
        assert node.startswith(("core/", "gateway/", "tests/")), node
        assert gate.parse_failure_node_ids(f"FAILED {node}\n") == {node}, node
