"""tests/test_smart_common_lib.py — lib.smart_common কমন-লেয়ার চুক্তি টেস্ট।

বাংলা: smart_common এখন ১৯৯+ স্ক্রিপ্টের পাথ/subprocess/CLI বয়লারপ্লেটের SSOT।
এই টেস্ট তার আচরণ-চুক্তি pin করে — ভাঙলে মাইগ্রেট-করা স্ক্রিপ্টগুলোও ভাঙবে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))  # #2567: scripts/ -> ops/ (lib.smart_common lives at ops/lib/)

from lib.smart_common import (  # noqa: E402
    ROOT,
    SCRIPTS,
    SmartCommonError,
    env_bool,
    env_int,
    repo_path,
    retry,
    run,
)

import pytest  # noqa: E402


@pytest.mark.tier1
def test_paths_point_at_real_repo() -> None:
    """ROOT/SCRIPTS আসল চেকআউটে নির্দেশ করে — cwd যেখানেই হোক।"""
    assert (ROOT / "ops").is_dir()  # #2567: scripts/ retired; ops/ is the canonical root
    assert (SCRIPTS / "lib" / "smart_common.py").is_file()
    assert repo_path("ops", "quality", "script_health_auditor.py").is_file()  # #2567: scripts/quality -> ops/quality


@pytest.mark.tier1
def test_run_captures_and_dry_run() -> None:
    """run(): argv-তালিকা চালায়; dry_run=1 হলে না-চলে প্রিভিউ দেয়।"""
    out = run([sys.executable, "-c", "print('pong')"], timeout=30)
    assert out.returncode == 0 and out.stdout.strip() == "pong"

    dry = run(["git", "status"], dry_run=True)
    assert dry.returncode == 0 and "[dry-run]" in dry.stdout


@pytest.mark.tier1
def test_run_transient_retry_then_success() -> None:
    """ট্রানজিয়েন্ট-বার্তা বহনকারী ব্যর্থতা আসলে retry হয় — প্রথম attempt ব্যর্থ,
    দ্বিতীয়টা সফল করে এমন এক-লাইন স্ক্রিপ্টে দেখানো যায় (শেষ rc=0)।"""
    script = (
        "import time, sys, os\n"
        "flag = '/tmp/_smc_retry_flag'\n"
        "if not os.path.exists(flag):\n"
        "    open(flag,'w').close()\n"
        "    print('rate limit hit', file=sys.stderr)\n"
        "    raise SystemExit(1)\n"
        "print('ok')\n"
    )
    flag = Path("/tmp/_smc_retry_flag")
    if flag.exists():
        flag.unlink()
    out = run([sys.executable, "-c", script], retries=2, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "ok"
    if flag.exists():
        flag.unlink()


@pytest.mark.tier1
def test_env_typed_readers() -> None:
    assert env_int("SUPREMEAI_NOT_SET_EVER_1234", 5) == 5
    assert env_bool("SUPREMEAI_NOT_SET_EVER_1234", False) is False
    bad = env_int("SUPREMEAI_NOT_SET_EVER_1234", 7)
    assert bad == 7


@pytest.mark.tier1
def test_check_mode_raises_on_failure() -> None:
    """check=True + ব্যর্থ কমান্ড = SmartCommonError (fail-loud চুক্তি)।"""
    with pytest.raises(SmartCommonError):
        run([sys.executable, "-c", "raise SystemExit(3)"], check=True, retries=0)


@pytest.mark.tier1
def test_retry_decorator_backoff_and_raise() -> None:
    calls = {"n": 0}

    @retry(times=3, base=0.01)
    def flaky() -> int:
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError("transient")
        return 42

    assert flaky() == 42
    assert calls["n"] == 3

    @retry(times=2, base=0.01)
    def always_bad() -> None:
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError):
        always_bad()


@pytest.mark.tier1
def test_self_test_passes() -> None:
    """মডিউলের নিজস্ব --self-test আসলে পাস করে।"""
    result = subprocess.run(
        [sys.executable, str(ROOT / "ops" / "lib" / "smart_common.py")],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-1500:]
