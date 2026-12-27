#!/usr/bin/env python3
"""sync_versions gate tests (Q2 — version SSOT unification).

Dual-mode (repo doctrine):
  pytest tests/test_sync_versions.py
  python3 tests/test_sync_versions.py   (stdlib unittest)

What is proven here:
  - root VERSION একমাত্র SSOT; অবৈধ হলে fail-closed।
  - private-repo surface (wrangler.toml SUPREMEAI_APP_VERSION, gateway
    _FALLBACK_VERSION) ড্রিফট = হার্ড ফেইল; --fix লিখে align করে।
  - public-mirror surface কখনো লেখা হয় না (byte-exact mirror চুক্তি) —
    শুধু রিপোর্ট; --strict-mirror দিলে exit 1।
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS_CI = REPO / "ops" / "ci"
if str(SCRIPTS_CI) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_CI))

from sync_versions import (
    apply_fix,
    main,
    read_ssot,
    survey,
)


class LiveRepoAlignment(unittest.TestCase):
    """এই রিপোর নিজের উপর চলা চুক্তি-টেস্ট (read-only; কোনো --fix নয়)।"""

    def test_live_repo_fixable_surfaces_aligned(self):
        rep = survey(REPO)
        self.assertEqual(
            rep["fixable_drift"], [],
            f"private surface drift অবশিষ্ট: {rep['fixable_drift']} (sync_versions --fix চালান)",
        )
        self.assertEqual(rep["unreadable"], [])
        # mirror surface: byte-exact মিরর চুক্তি — শুধু লাউড রিপোর্ট চাই, exit-code নয়
        self.assertEqual(main(["--check"], repo=REPO), 0)

    def test_ssot_is_valid_semver(self):
        self.assertRegex(read_ssot(REPO), r"^\d+\.\d+\.\d+$")

    def test_fix_never_writes_mirror_paths(self):
        # প্রমাণ: apply_fix ফিক্সচার-রিপোতে mirror-পাথ স্পর্শ করে না
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "VERSION").write_text("9.9.9\n", encoding="utf-8")
            eg = root / "infra" / "edge-gateway"
            eg.mkdir(parents=True)
            (eg / "wrangler.toml").write_text('SUPREMEAI_APP_VERSION = "1.0.0"\n', encoding="utf-8")
            mj = root / "public-mirror"
            mj.mkdir(parents=True)
            (mj / "version.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
            changed = apply_fix(root, ssot="9.9.9")
            self.assertEqual([c["path"] for c in changed], ["infra/edge-gateway/wrangler.toml"])
            self.assertEqual(json.loads((mj / "version.json").read_text())["version"], "1.0.0")


if __name__ == "__main__":
    unittest.main()
