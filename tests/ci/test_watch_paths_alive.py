"""#2631: WATCH_PATHS/EARLY_CHECKS-এর প্রতিটি prefix বাস্তব ট্রিতে বেঁচে আছে।

বাংলা মন্তব্য (#2631): #2297 reorg-এ সময় core/ → apps/core/ সরে গিয়েছিল, কিন্তু
run_guards.WATCH_PATHS-এর পুরনো prefix-গুলো রয়ে গিয়েছিল — ৬৮টা guard চুপচাপ
নিভে গিয়েছিল (path-filter কখনো match করত না) আর HEAD 0d050a38-এ ৬টা টেস্ট লাল
ছিল (test_run_guards + test_early_guard_split)। এই টেস্ট সেই ক্লাসের নীরব মৃত্যু
আটকায়: কোনো watch prefix বা EARLY_CHECKS script ভবিষ্যতের reorg-এ পেছনে পড়লে
fail-closed হবে — নীরব স্কিপ নয়।

Roadmap সংযোগ (9.5+ roadmap Phase 0 / #2631): "WATCH_PATHS-এর কোনো dead prefix
নেই; নতুন top-level restructure হলে guard test fail করবে।"
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops" / "ci"))

import run_guards  # noqa: E402


def _tracked_paths() -> set[str]:
    out = subprocess.run(  # nosec B603 B607 - git ls-files, static argv, repo-local
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return {ln.strip() for ln in out.stdout.splitlines() if ln.strip()}


def test_every_watch_prefix_is_alive():
    """প্রতিটি WATCH_PATHS prefix ট্র্যাকড ট্রির কোনো না কোনো পথের সাথে মেলে।"""
    tracked = _tracked_paths()
    dead: dict[str, list[str]] = {}
    for guard, paths in run_guards.WATCH_PATHS.items():
        for prefix in paths:
            if not any(t == prefix or t.startswith(prefix) for t in tracked):
                dead.setdefault(guard, []).append(prefix)
    assert not dead, (
        "dead WATCH_PATHS prefixes — a reorg moved the tree and these guards "
        f"now silently never run (fix ops/ci/run_guards.py): {dead}"
    )


def test_early_check_scripts_exist():
    """EARLY_CHECKS-এর স্ট্রিং roster-এর আসল ops/ci স্ক্রিপ্টের সাথে মিলবে।"""
    for check in run_guards.EARLY_CHECKS:
        script = ROOT / check.split()[0]
        assert script.is_file(), f"EARLY_CHECKS references a missing script: {check}"
