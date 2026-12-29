"""# বাংলা মন্তব্য (অডিট 2026-12-30): reorg-পরে মৃত (vacuous-green) হয়ে যাওয়া
দুটি ratchet পুনর্জীবিত হয়েছে — silent_failure_guard-এর scan_dirs আর
hand-rolled-retry গার্ডের ROOTS আসল পথে ফিরেছে। এই liveness-test নিশ্চিত করবে
যেন ভবিং #2567-মতো reorg-এ আবার কোনো গার্ডের স্ক্যান-রুট না-থাকা পথে গিয়ে
নীরবে মরে না যায় — মৃত গার্ড সবুজ দেখায়, আটকায় না।
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_retry_ratchet_roots_all_exist() -> None:
    mod = _load("hrr_liveness", "tests/test_no_new_handrolled_retry.py")
    missing = [r for r in mod.ROOTS if not (REPO_ROOT / r).is_dir()]
    assert not missing, f"hand-rolled-retry ratchet এখন মৃত ROOTS স্ক্যান করছে: {missing}"


def test_pricing_loader_ratchet_roots_all_exist() -> None:
    mod = _load("pld_liveness", "tests/test_no_new_pricing_loader_duplicates.py")
    missing = [r for r in mod.ROOTS if not (REPO_ROOT / r).is_dir()]
    assert not missing, f"pricing-loader ratchet এখন মৃত ROOTS স্ক্যান করছে: {missing}"


def test_silent_failure_guard_scan_dirs_exist() -> None:
    src = (REPO_ROOT / "ops" / "ci" / "silent_failure_guard.py").read_text(encoding="utf-8")
    m = re.search(r"scan_dirs = \[(.+?)\]", src, re.S)
    assert m, "silent_failure_guard.py-তে scan_dirs literal পাওয়া যায়নি"
    # প্রতিটি উপাদান (যেমন REPO_ROOT / "apps" / "core") — প্রতি-উপাদানের quoted
    # parts জোড়া দিয়ে একটি পথ বানানো হয়; সব পথ-ই বাস্তবে থাকতে হবে।
    for element in m.group(1).split(","):
        parts = re.findall(r'"([^"]+)"', element)
        if not parts:
            continue
        joined = "/".join(parts)
        assert (REPO_ROOT / joined).is_dir(), (
            f"silent_failure_guard-এর scan_dirs এখন না-থাকা পথ: {joined} — গার্ড vacuous-green"
        )
