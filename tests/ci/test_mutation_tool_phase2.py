# বাংলা মন্তব্য: mutation_testing.py Phase 2 (issue #1872) — --changed-since
# ফিল্টার, --max-mutants বাজেট cap, critical-path শ্রেণিবিন্যাস (tiny_brain
# পুনর্ব্যবহার) ও advisory নীতির hermetic টেস্ট। কোনো পূর্ণ mutation রান নেই।

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "ops" / "testing" / "mutation_testing.py"


def _load_tool():
    name = "mutation_testing_under_test"
    spec = importlib.util.spec_from_file_location(name, TOOL_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # বাংলা: dataclass (from __future__ import annotations) sys.modules-এ
    # রেজিস্ট্রিকৃত মডিউল ছাড়া resolve করতে পারে না।
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# critical-path শ্রেণিবিন্যাস
# ---------------------------------------------------------------------------


def test_classify_changed_paths_reuses_tiny_brain_and_billing(tool):
    """Given auth/security (tiny_brain SECRET/GATE) ও billing-শ্রেণির পাথ
    When classify_changed_paths চলে
    Then সঠিক শ্রেণিতে পড়ে; সাধারণ ফাইল কোনো শ্রেণিতে নয়।"""
    classes = tool.load_critical_path_classes()
    assert "auth_security" in classes
    # #2567 relocation: tiny_brain SECRET_PATHS এখন apps/-prefixed — খালি
    # class (loader path stale) না হলেই ম্যাচ হবে।
    assert "apps/core/api/routes/auth.py" in classes["auth_security"]

    changed = {
        "apps/core/api/routes/auth.py",
        "apps/gateway/service/billing/invoices.py",
        "docs/notes.md".replace(".md", ".py"),
        "apps/core/services/llm_router.py",
    }
    hits = tool.classify_changed_paths(changed, classes)
    assert "apps/core/api/routes/auth.py" in hits.get("auth_security", [])
    assert "apps/gateway/service/billing/invoices.py" in hits.get("billing", [])
    flat = {p for paths in hits.values() for p in paths}
    assert "apps/core/services/llm_router.py" not in flat


def test_classify_prefixes_match_secret_prefixes(tool):
    """Given tiny_brain SECRET_PREFIXES-এর অন্তর্গত পাথ
    When শ্রেণিবিন্যাস হয়
    Then auth_security শ্রেণিতে পড়ে (প্রিফিক্স ম্যাচ)।"""
    classes = tool.load_critical_path_classes()
    hits = tool.classify_changed_paths({"apps/core/security/token_guard.py"}, classes)
    assert "apps/core/security/token_guard.py" in hits.get("auth_security", [])


# ---------------------------------------------------------------------------
# --max-mutants বাজেট cap
# ---------------------------------------------------------------------------


class _StubExecutor:
    calls: list = []  # noqa: RUF012

    def __init__(self, *a, **kw):
        pass

    def execute(self, mutant):
        _StubExecutor.calls.append(mutant.id)
        mutant.status = "killed"
        return mutant


def test_max_mutants_budget_caps_execution(tool, tmp_path, monkeypatch):
    """Given ৫টি মিউটেবল স্টেটমেন্টের ফাইল এবং --max-mutants 2
    When রান হয়
    Then ঠিক ২টি mutant নিষ্পাদিত (cap বাধ্যতামূলক), বাজেট হিসাব সঠিক।"""
    target = tmp_path / "sample_mod.py"
    target.write_text(
        "def f(a, b):\n"
        "    if a > b:\n"
        "        return a + b\n"
        "    return a - b\n"
        "def g(x):\n"
        "    return x * 2 if x == 1 else x / 2\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "MutantExecutor", _StubExecutor)
    _StubExecutor.calls = []
    runner = tool.MutationTestRunner(threshold=0, parallel=1, max_mutants=2)
    import asyncio

    result = asyncio.run(runner.run(str(target)))
    assert len(_StubExecutor.calls) == 2
    assert runner._mutants_used == 2
    assert result.total_mutants == 2


# ---------------------------------------------------------------------------
# --changed-since ফিল্টার
# ---------------------------------------------------------------------------


def test_only_files_filter_limits_run_directory(tool, tmp_path, monkeypatch):
    """Given only_files সেটে একটি মাত্র ফাইল
    When run_directory চলে
    Then গ্লোব স্ক্যান ছাড়া শুধু সেই ফাইলটাই (sorted, deterministic)।"""
    keep = tmp_path / "changed_mod.py"
    keep.write_text("def h(a, b):\n    return a + b\n", encoding="utf-8")
    skip = tmp_path / "untouched_mod.py"
    skip.write_text("def h(a, b):\n    return a + b\n", encoding="utf-8")

    monkeypatch.setattr(tool, "MutantExecutor", _StubExecutor)
    _StubExecutor.calls = []
    runner = tool.MutationTestRunner(
        threshold=0, parallel=1, only_files={"changed_mod.py"}, max_mutants=5
    )
    import asyncio

    results = asyncio.run(runner.run_directory(str(tmp_path)))
    assert [Path(r.target_file).name for r in results] == ["changed_mod.py"]


# ---------------------------------------------------------------------------
# CLI চুক্তি
# ---------------------------------------------------------------------------


def test_cli_help_boots_and_documents_phase2_flags():
    """Given টুলের CLI
    When --help চলে (আগে argparse %-format বাগে ভাঙত)
    Then নতুন ফ্ল্যাগগুলো ডকুমেন্টেড ও rc=0।"""
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0
    assert "--changed-since" in proc.stdout
    assert "--max-mutants" in proc.stdout
    assert "--advisory" in proc.stdout


def test_cli_bad_changed_since_ref_fails_closed():
    """Given অস্তিত্বহীন git ref
    When --changed-since দিয়ে চলে
    Then rc=2 (fail-closed — অস্পষ্ট ফিল্টারে নীরবে সব mutate করা যাবে না)।"""
    proc = subprocess.run(
        [
            sys.executable,
            str(TOOL_PATH),
            "--target",
            "apps/core/health_check.py",
            "--changed-since",
            "refs/does/not/exist",
            "--advisory",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 2


def test_runner_accepts_timeout_kwarg_from_run_cli(tool):
    """run_cli (mutation_critical_paths) সবসময় timeout= পাঠায় — _nightly-tests
    `--timeout 60` flag-এর সঙ্গে runner-এ param ছিল না → TypeError crash
    (Deep Audit mutation step exit 1, nightly 50776383457)."""
    import inspect

    params = inspect.signature(tool.MutationTestRunner.__init__).parameters
    assert "timeout" in params
    runner = tool.MutationTestRunner(threshold=0, parallel=1, timeout=60)
    assert runner.timeout == 60
    default_runner = tool.MutationTestRunner()
    assert default_runner.timeout == params["timeout"].default
