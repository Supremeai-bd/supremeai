"""বাংলা: নিরাপত্তা-জাল (root conftest.py) সত্যিই কাজ করে — টেস্টের ভেতর gh-এর কোনো token নেই।

2026-12-03: একটি পুরনো mock-এর কারণে token-ওয়ালা sandbox-এ pytest লাইভ PR label বদলে দিত।
"""

import os
import shutil
import subprocess

import pytest


def test_no_github_token_reaches_tests():
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        assert not os.environ.get(name), name


@pytest.mark.skipif(shutil.which("gh") is None, reason="gh CLI নেই")
def test_gh_cli_is_unauthenticated_inside_tests():
    probe = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20, check=False)
    assert probe.returncode != 0 and not probe.stdout.strip()
