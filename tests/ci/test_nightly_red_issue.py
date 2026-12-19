"""Nightly full-suite red tests become visible (owner decision: tests/ci nightly, not on every PR).

বাংলা: full-suite-ratchet প্রতি রাতে tests/ (tests/ci-সহ) চালায়; লাল হলে একটিই tracking issue, সবুজ হলে বন্ধ;
নতুন লাল test check-run annotation-এ; gate লাল হলে bisect সত্যিই চলে।
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from nightly_ops_support import nightly_workflow

from scripts.ci import full_suite_ratchet_gate as gate
from scripts.ci import nightly_red_issue as nri

REPO = "Supremeai-bd/supremeai"
ROOT = Path(__file__).resolve().parents[2]
RUN = "https://github.com/x/actions/runs/1"


class Api:
    def __init__(self, open_issue=None):
        self.items = [open_issue] if open_issue else []
        self.writes, self.queries = [], []

    def __call__(self, *args, payload=None, check=True):
        if args[0] == "-X":
            self.writes.append((args[1], args[2], payload))
            return {}
        self.queries.append(args[0])
        return {"items": self.items}


def _report(tmp_path, tests):
    path = tmp_path / "flaky-report.json"
    path.write_text(json.dumps({"flaky_confirmed": [], "regression": tests}), encoding="utf-8")
    return path


def test_red_night_opens_exactly_one_issue_with_the_tests_and_run(tmp_path):
    api = Api()
    tests = nri.regressions(_report(tmp_path, ["tests/ci/test_b.py::t", "tests/ci/test_a.py::t"]))
    assert nri.sync(REPO, tests, RUN, api=api) == "opened"
    (method, path, payload), = api.writes
    assert (method, path, payload["title"]) == ("POST", f"repos/{REPO}/issues", nri.TITLE)
    assert "`tests/ci/test_a.py::t`" in payload["body"] and RUN in payload["body"] and "**2টি" in payload["body"]
    assert "%22Nightly%20full-suite" in api.queries[0]  # বাংলা: হুবহু title-এ খোঁজা (quoted)


def test_another_red_night_updates_the_same_issue():
    api = Api({"number": 9, "title": nri.TITLE})
    assert nri.sync(REPO, ["x::t"], RUN, api=api) == "updated"
    assert [(m, p) for m, p, _ in api.writes] == [("PATCH", f"repos/{REPO}/issues/9")]


def test_green_night_closes_the_issue_and_unrelated_titles_are_ignored():
    api = Api({"number": 9, "title": nri.TITLE})
    assert nri.sync(REPO, [], RUN, api=api) == "closed"
    assert [(m, p) for m, p, _ in api.writes] == [("POST", f"repos/{REPO}/issues/9/comments"),
                                                  ("PATCH", f"repos/{REPO}/issues/9")]
    api = Api({"number": 3, "title": nri.TITLE + " (old)"})
    assert nri.sync(REPO, [], RUN, api=api) == "green" and api.writes == []


def test_missing_or_broken_report_does_nothing(tmp_path):
    assert nri.regressions(tmp_path / "absent.json") is None
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert nri.regressions(tmp_path / "bad.json") is None
    api = Api()
    assert nri.sync(REPO, None, RUN, api=api) == "no_report" and api.writes == [] and api.queries == []


def test_long_lists_are_capped():
    text = nri.body([f"t{i}" for i in range(nri.MAX_LISTED + 5)], RUN)
    assert text.count("\n- `") == nri.MAX_LISTED and "আরও 5টি" in text


def test_new_red_tests_are_annotated(tmp_path, capsys):
    out = tmp_path / "fs.txt"
    out.write_text("FAILED tests/ci/test_new.py::test_x - boom\n1 failed, 3 passed\n", encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"_meta": {}, "known_red": []}), encoding="utf-8")
    rc = gate.main([str(out), "--pytest-rc", "1", "--baseline", str(baseline)])
    assert rc == 1 and "::error title=Nightly new red test::tests/ci/test_new.py::test_x" in capsys.readouterr().out


def test_nightly_wiring_bisect_really_runs_on_failure_and_issue_has_permission():
    job = nightly_workflow(loader=yaml.SafeLoader)["jobs"]["full-suite-ratchet"]
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps["On-failure git bisect (culprit PR finder)"]["if"].startswith("failure() && ")
    sync = steps["Sync nightly red-tests tracking issue"]
    assert "!cancelled()" in sync["if"] and sync["continue-on-error"] is True
    assert "--report /tmp/flaky-report.json" in sync["run"]
    assert job["permissions"]["issues"] == "write"
    caller = yaml.safe_load((ROOT / ".github/workflows/ops-maintenance.yml").read_text(encoding="utf-8"))
    assert caller["jobs"]["nightly-tests"]["permissions"]["issues"] == "write"
    names = [s.get("name") for s in job["steps"]]
    assert names.index("Known-red ratchet gate") < names.index("Sync nightly red-tests tracking issue")
    assert "tests" in steps["Run full suites (with core/ coverage)"]["run"]  # বাংলা: tests/ (tests/ci-সহ) nightly-তে


def test_full_suite_partial_logs_are_summarized_even_after_timeout():
    job = nightly_workflow(loader=yaml.SafeLoader)["jobs"]["full-suite-ratchet"]
    steps = job["steps"]
    names = [step.get("name") for step in steps]
    suite_index = names.index("Run full suites (with core/ coverage)")
    summary_index = names.index("Always summarize full-suite logs")
    summary = steps[summary_index]

    assert summary_index == suite_index + 1
    assert summary.get("if") == "always()"
    run = summary.get("run", "")
    assert "$GITHUB_STEP_SUMMARY" in run
    assert "tail -n 25" in run
    assert "/tmp/fs_${name}.txt" in run and "/tmp/fs_${name}.rc" in run
    assert "not recorded" in run and "no log produced" in run
