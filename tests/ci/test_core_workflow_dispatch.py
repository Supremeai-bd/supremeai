#!/usr/bin/env python3
"""tests/ci/test_core_workflow_dispatch.py — dispatch পেলোড-বিল্ডার চুক্তি।

বাংলা: core_workflow_dispatch.py প্রাইভেট রিপোর PR CI পাবলিক runner-এ
repository_dispatch দিয়ে পাঠায়। build_payload-ই তার একমাত্র pure অংশ —
ওই চুক্তি (validation + shape) এখানে পিন করা; নেটওয়ার্ক কিছুই লাগে না।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "ci" / "core_workflow_dispatch.py"


def _load():
    spec = importlib.util.spec_from_file_location("core_workflow_dispatch", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cwd_mod():
    # বাংলা: import-সাইড-ইফেক্ট যাতে প্রসেস-গ্লোবাল না হয় — sys.modules পরিষ্কার রেখে লোড
    saved = {k: v for k, v in sys.modules.items() if k.startswith("core_workflow_dispatch")}
    for k in saved:
        del sys.modules[k]
    yield _load()
    sys.modules.update(saved)


GOOD_SHA = "a" * 40


class TestBuildPayload:
    def test_happy_path_shape(self, cwd_mod):
        p = cwd_mod.build_payload(123, GOOD_SHA, "b" * 40, "Supremeai-bd/supremeai")
        assert p["event_type"] == "core-pr-ci"
        cp = p["client_payload"]
        assert cp["pr_number"] == "123"
        assert cp["sha"] == GOOD_SHA
        assert cp["base_sha"] == "b" * 40
        assert cp["head_repo"] == "Supremeai-bd/supremeai"

    def test_empty_base_sha_allowed(self, cwd_mod):
        # বাংলা: base_sha ঐচ্ছিক — খালি মানে merge-base অজানা, "" যায়
        p = cwd_mod.build_payload(1, GOOD_SHA, "", "o/r")
        assert p["client_payload"]["base_sha"] == ""

    @pytest.mark.parametrize("bad_pr", [0, -1, "12", None])
    def test_invalid_pr_number_rejected(self, cwd_mod, bad_pr):
        with pytest.raises(ValueError, match="pr_number"):
            cwd_mod.build_payload(bad_pr, GOOD_SHA, "", "o/r")

    @pytest.mark.parametrize("bad_sha", ["", "xyz", GOOD_SHA[:6], None])
    def test_invalid_sha_rejected(self, cwd_mod, bad_sha):
        # বাংলা: চুক্তি = ^[0-9a-f]{7,40}$ — ৬-ক্যারেক্টার ডাব-ছোট, বৈধ নয়
        with pytest.raises(ValueError, match="sha"):
            cwd_mod.build_payload(7, bad_sha, "", "o/r")

    def test_invalid_base_sha_rejected(self, cwd_mod):
        with pytest.raises(ValueError, match="base_sha"):
            cwd_mod.build_payload(7, GOOD_SHA, "nope", "o/r")

    def test_invalid_head_repo_rejected(self, cwd_mod):
        with pytest.raises(ValueError, match="head_repo"):
            cwd_mod.build_payload(7, GOOD_SHA, "", "supremeai")
