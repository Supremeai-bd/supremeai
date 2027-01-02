"""বাংলা (#2034, P4): adaptive code budget — SSOT, শ্রেণিভেদ, আনুপাতিক growth, আর overage = admin hold।

চুক্তি: (১) rules.yml-ই একমাত্র উৎস, DEFAULTS তার হুবহু কপি; (২) PR checkout-এর guard CI-তে লাল করে না
(`--hold-on-overage`), লোকালি আগের মতো exit 1; (৩) trusted landing একই নীতিতে API প্রমাণ থেকে মেপে
`OWNER_REVIEW` দেয়; owner Approve (AI review পড়ে) = override → AUTO_MERGE; (৪) প্রমাণ না পেলে hold।
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest
import yaml

from ops.ci import code_budget_landing as landing
from ops.ci import code_budget_policy as policy_mod
from ops.ci import tiny_brain_pr_guard as guard
from workflow_split_support import unified_jobs  # noqa: E402 — unified umbrella + _ci-*.yml অংশ

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from test_tiny_brain_guard import OWNER, _review, decide, snapshot  # noqa: E402,F401 — একই landing fixture

POLICY = policy_mod.load_policy()
REPO = "Supremeai-bd/supremeai"


def test_defaults_are_an_exact_copy_of_the_rules_yml_ssot():
    """trusted runner-এ PyYAML না থাকলেও একই সংখ্যা — drift হলে এখানেই লাল।"""
    block = yaml.safe_load((ROOT / ".github/constitution/rules.yml").read_text(encoding="utf-8"))["code_budget_policy"]
    assert block == policy_mod.DEFAULTS
    assert POLICY == policy_mod.DEFAULTS


def test_policy_without_pyyaml_falls_back_to_defaults(monkeypatch):
    monkeypatch.setitem(sys.modules, "yaml", None)  # import yaml → ImportError
    assert policy_mod.load_policy() == policy_mod.DEFAULTS


def test_rules_yml_overrides_are_honoured(tmp_path):
    rules = tmp_path / "rules.yml"
    rules.write_text("code_budget_policy:\n  monolith_threshold: 800\n  categories:\n    test: {new_file: 900}\n",
                     encoding="utf-8")
    loaded = policy_mod.load_policy(rules)
    assert loaded["monolith_threshold"] == 800 and loaded["categories"]["test"]["new_file"] == 900
    assert loaded["categories"]["test"]["function"] == policy_mod.DEFAULTS["categories"]["test"]["function"]


@pytest.mark.parametrize(("path", "category"), [
    ("apps/core/api/routes/chat.py", "source"), ("apps/gateway/main.py", "source"),
    ("tests/ci/test_x.py", "test"), ("core/tests/test_y.py", "test"), ("tests/conftest.py", "test"),
    ("public-mirror/src/a.test.ts", "test"), ("web/src/b.spec.tsx", "test"),
    ("ops/ci/sync_pr_queue_labels.py", "ci"), (".github/scripts/constitution/gate.py", "ci"),
    ("src/evals/routing/run.py", "exempt"), ("tests/fixtures/big.py", "exempt"),
    ("./.github/workflows/x.py", "ci"), ("./core/a.py", "source"),
])
def test_categories_come_from_the_path(path, category):
    assert policy_mod.categorize(path, POLICY) == category


@pytest.mark.parametrize(("before", "category", "expected"), [
    (500, "source", 50),    # 10% = 50
    (1000, "source", 100),  # 10% = 100
    (5000, "source", 150),  # 10% = 500 → cap 150
    (501, "source", 51),    # ceil = 51
    (700, "test", 105),     # 15% = 105
    (400, "test", 80),      # floor 80
    (3000, "test", 250),    # cap 250
])
def test_growth_allowance_is_proportional_and_clamped(before, category, expected):
    assert policy_mod.growth_allowance(before, category, POLICY) == expected


def test_test_files_get_their_own_larger_budget_and_evals_are_exempt():
    src_max = POLICY["categories"]["source"]["new_file"]
    assert policy_mod.new_file_problems("core/x.py", src_max + 1, (0, ""), POLICY)
    assert not policy_mod.new_file_problems("tests/test_x.py", src_max + 1, (0, ""), POLICY)
    assert not policy_mod.new_file_problems("src/evals/x.py", 10_000, (500, "f"), POLICY)
    long_fn = (POLICY["categories"]["source"]["function"] + 1, "f")
    assert "NEW_FUNCTION_TOO_LONG" in policy_mod.new_file_problems("core/x.py", 200, long_fn, POLICY)[0]
    assert not policy_mod.new_file_problems("tests/test_x.py", 200, long_fn, POLICY)


def test_declared_growth_ceiling_still_wins():
    # বাংলা (#3314): threshold 800 + allowance ceil(1000×10%)=100 → ceiling 1100।
    assert policy_mod.monolith_problem("core/m.py", 1000, 1101, POLICY)
    assert policy_mod.monolith_problem("core/m.py", 1000, 1100, POLICY, (1100, "reason")) is None
    assert policy_mod.monolith_problem("core/small.py", 799, 900, POLICY) is None  # monolith নয়


# ── guard: CI-তে admin hold (exit 0), লোকালি exit 1 ─────────────────────────


@pytest.mark.parametrize(("flags", "rc", "annotation"), [
    ([], 1, "::error title=new-code-budget::"),
    (["--hold-on-overage"], 0, "::warning title=new-code-budget::"),
])
def test_guard_overage_is_a_hold_in_ci_and_red_locally(monkeypatch, capsys, flags, rc, annotation):
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    # বাংলা (#3314): net 150 > allowance 100 (ceil(1000×10%)) — নতুন SSOT-সংখ্যায় hold পথ।
    monkeypatch.setattr(ncb, "collect", lambda base: ([], ["core/m.py"], {"core/m.py": 1000}, {"core/m.py": 1150}))
    assert ncb.main(["--check", "--base", "origin/main", *flags]) == rc
    out = capsys.readouterr().out
    assert annotation in out and "MONOLITH_GREW" in out


def test_guard_operational_failure_is_still_exit_2_even_in_hold_mode(monkeypatch):
    sys.path.insert(0, str(ROOT / "ops" / "ci"))
    import new_code_budget_guard as ncb

    def broken(base):
        raise RuntimeError("no base")
    monkeypatch.setattr(ncb, "collect", broken)
    assert ncb.main(["--check", "--hold-on-overage"]) == 2


def test_both_pr_budget_steps_use_hold_mode_and_landing_modules_are_gate_authority():
    # Bangla (queue retired): fast-preflight ও Tier 1—দুই invocation-ই overage-এ warning দেয়।
    ci_pr = yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]
    invocations = {
        job: [step["run"] for step in ci_pr[job]["steps"]
              if "new_code_budget_guard.py" in step.get("run", "")]
        for job in ("fast-preflight", "checks")
    }
    assert {job: len(commands) for job, commands in invocations.items()} == {
        "fast-preflight": 1, "checks": 1,
    }
    assert all("--check" in commands[0] and "--hold-on-overage" in commands[0]
               for commands in invocations.values())
    for path in ("ops/ci/code_budget_landing.py", "ops/ci/code_budget_policy.py", "ops/ci/code_diff_scope.py"):
        assert guard.admin_path_reason(path) == "gate"


# ── trusted landing: API প্রমাণ থেকে একই নীতি ───────────────────────────────


def _api(contents: dict[str, str], calls: list[str] | None = None):
    def api(endpoint):
        if calls is not None:
            calls.append(endpoint)
        from urllib.parse import unquote
        path = unquote(endpoint.split("/contents/", 1)[1].split("?", 1)[0])
        if path not in contents:
            raise OSError("404")
        return {"encoding": "base64", "content": base64.b64encode(contents[path].encode()).decode()}
    return api


def test_small_changes_are_decided_without_any_content_fetch():
    calls: list[str] = []
    files = [{"filename": "core/new.py", "status": "added", "additions": 80},
             {"filename": "core/big.py", "status": "modified", "additions": 30, "deletions": 10},
             {"filename": "docs/x.md", "status": "added", "additions": 5000},
             {"filename": "core/gone.py", "status": "removed", "deletions": 900}]
    assert landing.budget_reasons(files, repo=REPO, head_sha="h", api=_api({}, calls), policy=POLICY) == []
    assert calls == []


def test_oversized_new_file_and_long_function_become_admin_reasons():
    # বাংলা (#3314): additions > function-limit (200) হতে হবে — নইলে head-text
    # path-এই যায় না (old heuristic: additions-ই প্রথম সীমা)।
    body = "def f():\n" + "    pass\n" * 260
    files = [{"filename": "web/huge.ts", "status": "added", "additions": 900},
             {"filename": "core/fn.py", "status": "added", "additions": 260}]
    reasons = landing.budget_reasons(files, repo=REPO, head_sha="h", api=_api({"core/fn.py": body}), policy=POLICY)
    assert any(r.startswith("web/huge.ts: code_budget — NEW_FILE_TOO_LARGE") for r in reasons)
    assert any(r.startswith("core/fn.py: code_budget — NEW_FUNCTION_TOO_LONG") for r in reasons)


@pytest.mark.parametrize(("head_lines", "net", "held"), [(880, 80, False), (881, 81, True), (1041, 41, False), (1101, 101, True), (799, 60, False), (798, 26, False)])
def test_monolith_growth_uses_the_head_size_and_the_adaptive_allowance(head_lines, net, held):
    files = [{"filename": "core/m.py", "status": "modified", "additions": net + 5, "deletions": 5}]
    api = _api({"core/m.py": "x = 1\n" * head_lines})
    reasons = landing.budget_reasons(files, repo=REPO, head_sha="h", api=api, policy=POLICY)
    assert bool(reasons) is held
    if held:
        assert "MONOLITH_GREW" in reasons[0]


@pytest.mark.parametrize("blob", [
    {"encoding": "utf-8", "content": "not base64"},
    {"encoding": "base64", "content": "%%%"},
    {"encoding": "base64", "content": base64.b64encode(b"\xff").decode()},
    {"encoding": "base64", "content": None},
])
def test_unreadable_evidence_holds_for_admin_instead_of_passing(blob):
    files = [{"filename": "core/m.py", "status": "modified", "additions": 300, "deletions": 0}]

    def api(endpoint):
        if "/contents/" in endpoint:
            return blob
        raise AssertionError(f"unexpected API endpoint: {endpoint}")

    assert landing.budget_reasons(files, repo=REPO, head_sha="h", api=api, policy=POLICY) == [
        f"core/m.py: code_budget — {landing.EVIDENCE_UNAVAILABLE}"]


def test_landing_decision_holds_on_overage_and_owner_approval_overrides(snapshot):  # noqa: F811 — fixture
    files = [{"filename": "web/huge.ts", "status": "added", "additions": 900}]
    held = decide(snapshot, files)
    assert held["decision"] == "OWNER_REVIEW" and held["reason"] == "owner_approval_required"
    assert held["admin_reasons"][0].startswith("web/huge.ts: code_budget — NEW_FILE_TOO_LARGE")
    approved = decide(snapshot, files, reviews=[_review(OWNER)])
    assert approved["decision"] == "AUTO_MERGE" and approved["reason"] == "owner_approved"


def test_unavailable_budget_evidence_remains_on_trusted_landing_hold(snapshot):
    files = [{"filename": "core/m.py", "status": "modified", "additions": 300, "deletions": 0}]
    result = decide(snapshot, files)
    assert result["decision"] == "OWNER_REVIEW"
    assert result["reason"] == "owner_approval_required"
    assert result["admin_reasons"] == [f"core/m.py: code_budget — {landing.EVIDENCE_UNAVAILABLE}"]


def test_within_budget_routine_change_still_lands_automatically(snapshot):  # noqa: F811 — fixture
    files = [{"filename": "web/small.ts", "status": "added", "additions": 120}]
    assert decide(snapshot, files) == {"decision": "AUTO_MERGE", "reason": "required_ci_passed_routine_scope"}


def test_calibration_replays_history_with_the_same_policy(tmp_path, monkeypatch):
    """বাংলা: calibrator নিজের সংখ্যা বানায় না — ইতিহাস একই নীতিতে আবার বিচার করে hold rate মাপে।"""
    import subprocess

    from ops.ci import calibrate_code_budgets as cal

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "m.py").write_text("x = 1\n" * 1000, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "seed")
    (tmp_path / "core" / "m.py").write_text("x = 1\n" * 1150, encoding="utf-8")  # +150 > 100 allowance (#3314 SSOT)
    (tmp_path / "core" / "small.py").write_text("y = 2\n" * 50, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "grow")
    monkeypatch.setattr(cal, "REPO_ROOT", tmp_path)
    report = cal.measure(1, "main", POLICY)
    assert report["source"]["events"] == 2 and report["source"]["would_hold"] == 1
    assert report["source"]["monolith_net_growth"]["p50"] == 150
