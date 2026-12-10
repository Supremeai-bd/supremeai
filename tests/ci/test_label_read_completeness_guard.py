"""বাংলা: লেবেল-পাঠের সম্পূর্ণতা (#2049) — "ক্যানন পড়ো, retired ভুলে যাও" রোগের টেস্ট।

আসল ঘটনা: `.github/workflows/pr-queue-controller.yml`-এ একই ফাইলে একবার
`queue:needs-owner-review` ধরা হচ্ছিল (লাইন ১৬৭), আর আট লাইন পরেই (লাইন ১৩৫/১৪৭)
ধরা হচ্ছিল না। ফলে পুরনো নামওয়ালা একটি PR owner-review ছাড়াই landing-eligible
হয়ে যেত। এটা মানুষের মনোযোগের ওপর নির্ভর করা যায় না — তাই মাপা হয়।
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ci"))

import label_read_completeness_guard as guard  # noqa: E402
from label_invariant_guard import Policy  # noqa: E402


def test_guard_self_test_passes():
    """বাংলা: গার্ডের নিজের যুক্তি (ফাঁক ধরা, fixpoint, ছাড়, write-অস্বীকৃতি)।"""
    assert guard.main(["--self-test"]) == 0


def test_no_workflow_reads_the_canon_without_its_retired_twin():
    """বাংলা: রিপো-অবস্থা — প্রতিটি hold-শর্ত ক্যানন আর retired দুই নামই জানে।"""
    assert guard.find_gaps(Policy.load()) == []


def test_no_workflow_writes_a_retired_label():
    """বাংলা: retired নাম পড়া যায়, কিন্তু নতুন করে বসানো যায় না।"""
    assert guard.find_writes_of_retired(Policy.load()) == []


def test_owner_review_twin_is_the_exact_pair_the_user_reported():
    """বাংলা: ব্যবহারকারীর দেওয়া জোড়াটাই SSOT-এ alias হিসেবে আছে এবং দুটোই পড়া হয়।

    `queue:needs-owner-review` আর `hold:owner-review` — একই অর্থ, দুই নাম; এটাই
    বিভ্রান্তি ও conflict-এর মূল। সমাধান নাম মেটানো নয়, **দুটোই পড়া**।
    """
    policy = Policy.load()
    assert policy.canonical("queue:needs-owner-review") == "hold:owner-review"
    assert "queue:needs-owner-review" in policy.retired_names("queue")
    assert "hold:owner-review" in policy.retired_names("queue") | {policy.canonical("hold:owner-review")}


@pytest.mark.parametrize("twin", ["queue:needs-owner-review", "hold:owner-review"])
def test_owner_hold_is_read_under_either_name(twin):
    """বাংলা: owner_approval.yaml-এর `_has()` দুই নামেই সত্য বলে — hold আর অদৃশ্য নয়।"""
    import owner_approval as oa

    pr = {"labels": [{"name": twin}]}
    assert oa._has(pr, oa.NEEDS_OWNER_REVIEW) is True
    pr_clean = {"labels": [{"name": "queue:rank-2"}]}
    assert oa._has(pr_clean, oa.NEEDS_OWNER_REVIEW) is False


@pytest.mark.parametrize("name", ["hold:owner-review", "queue:needs-owner-review"])
def test_removing_a_hold_clears_every_name(name):
    """বাংলা: hold সরানোর সময় দুটো নামই সাফ হয় — নইলে পুরনোটা থেকে আবার ফিরে আসে।"""
    from label_github_io import name_variants

    variants = name_variants(name)
    assert "hold:owner-review" in variants
    assert "queue:needs-owner-review" in variants
    # বাংলা: অ-সংযুক্ত লেবেলের কোনো জোড়া নেই — অকারণে অন্য কিছু মোছা যাবে না।
    assert name_variants("queue:blocked") == ("queue:blocked",)
