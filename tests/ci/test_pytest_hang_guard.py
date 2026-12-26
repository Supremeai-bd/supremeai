"""tests/ci/test_pytest_hang_guard.py — অডিট ২০২৬-১২-০৯ (P0-৬, দ্বিতীয় প্রতিকার)।

বাংলা: `gateway/tests` ১৬ মিনিটেও শেষ হয়নি, কারণ `deep_research_stream` কখনো
`[DONE]` দিত না (আসল বাগ আলাদা ফিক্স — `core/api/routes/deep_research.py`)। কিন্তু
বাগটা ৪ মাস লুকিয়ে ছিল **কারণ কোনো টাইমআউট ছিল না**: `pytest-timeout` প্রতিটি CI
জবে হাতে হাতে pip-install হতো, lock-এ কখনো ঢোকেনি, আর সেটিংটাই `pytest.ini`-তে
নয় বরং `core/pyproject.toml`-এ মন্তব্য করা ছিল — যে ফাইল রেপো-রুট থেকে চালালে
pytest **পড়েই না** (root `pytest.ini` জেতে)।

এই টেস্ট তিনটি জিনিস লক করে:
1. root config (`pytest.ini`) সত্যিই `timeout` প্রয়োগ করে — ভুল ফাইলে রাখা সেটিং
   আর কখনো "ঠিক আছে" ভেবে পার পাবে না।
2. `pytest-timeout` ম্যানিফেস্টে ঘোষিত (lock + requirements.txt), তাই প্রোডাকশন/CI
   ইমেজে প্লাগইন সত্যিই উপস্থিত।
3. `pr-battery.args`-এর পুরনো আংশিক সুরক্ষা (`--timeout=90`) আর একমাত্র সুরক্ষা নয়।
"""

from __future__ import annotations

import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _ini_option(name: str) -> str | None:
    """root `pytest.ini`-এর `name = value` (মন্তব্য বাদ) — pytest যা সত্যিই পড়ে।"""
    for line in (ROOT / "pytest.ini").read_text(encoding="utf-8").splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped.startswith(f"{name} ") and "=" in stripped:
            return stripped.split("=", 1)[1].strip()
    return None


def test_root_config_declares_a_timeout():
    """`pytest.ini`-তে ধনাত্মক timeout থাকতেই হবে — এটাই CI-র শেষ প্রতিরক্ষা।"""
    value = _ini_option("timeout")
    assert value is not None, (
        "pytest.ini में timeout নেই — root config pytest.ini, তাই "
        "core/pyproject.toml-এর সেটিং কখনো প্রয়োগ হয় না"
    )
    assert int(value) > 0
    assert _ini_option("timeout_method") == "thread"


def test_timeout_plugin_is_declared_in_every_manifest():
    """প্লাগইন lock-এ না থাকলে প্রোডাকশন ইমেজে সেটিং নিষ্ক্রিয় — এটাই আসল ফাঁদ ছিল।"""
    for rel in ("apps/core/requirements.txt", "apps/core/requirements.lock"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert re.search(r"^pytest-timeout", text, re.MULTILINE), f"{rel}-এ pytest-timeout ঘোষিত নয়"


def test_config_level_timeout_actually_fires(tmp_path):
    """সত্যিকারের প্রমাণ: একটি অনন্ত sleep করা টেস্ট কনফিগ-লেভেল timeout-এ কাটে।

    `-c pytest.ini` দিয়ে রেপোর আসল কনফিগ ব্যবহার করি, কিন্তু ``timeout`` কমিয়ে
    (``-o timeout=2``) যাতে পরীক্ষা নিজে ধীর না হয়। ``pytester`` প্লাগইন ছাড়াই
    সাব-প্রসেসে চালানো হচ্ছে — CI-তে অতিরিক্ত ডিপেন্ডেন্সি লাগবে না।
    """
    probe = tmp_path / "test_probe_hang.py"
    probe.write_text(
        textwrap.dedent(
            """
            import time

            def test_hangs_forever():
                time.sleep(600)
            """
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(probe),
            "-c",
            str(ROOT / "pytest.ini"),
            "-o",
            "timeout=2",
            "-o",
            "addopts=",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        capture_output=True,
        text=True,
        timeout=90,
        cwd=str(tmp_path),
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"timeout প্রয়োগ হয়নি — যোগাশ্রয় কখনো কাটেনি:\n{out[-1500:]}"
    assert "Timeout" in out, f"ব্যর্থতা এল কিন্তু timeout থেকে নয়:\n{out[-1500:]}"
    assert "test_hangs_forever" in out, "কাটা পড়েছে বটে, কিন্তু ভুল টেস্টে"


def test_pr_battery_timeout_is_not_the_only_guard():
    """`pr-battery.args`-এ `--timeout` থাকতে পারে, কিন্তু সেটি ~৪% ফাইলেই সীমাবদ্ধ —
    root pytest.ini-তে ডিফল্ট থাকলে তবেই পুরো রেপো সুরক্ষিত।"""
    battery = (ROOT / "config/ci/pr-battery.args").read_text(encoding="utf-8")
    assert "--timeout" in battery, "pr-battery-র আংশিক সুরক্ষাও হারিয়ে গেছে"
    assert _ini_option("timeout") is not None, "root-ডিফল্ট নেই মানে ৯৬% ফাইল অসুরক্ষিত"


@pytest.mark.parametrize("rel", ["pytest.ini"])
def test_config_file_has_no_commented_out_timeout(rel):
    """মন্তব্য করা সেটিং = নেই সেটিং; নীরব নিষ্ক্রিয়তা যেন ফিরে না আসে।"""
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert not re.search(r"^#\s*timeout\s*=", text, re.MULTILINE), (
        "pytest.ini-তে timeout মন্তব্য করা হয়েছে — কার্যকর নয়"
    )
