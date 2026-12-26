"""বাংলা (P5): Heavy Test Battery দুই shard-এ — কোনো ধাপ হারায় না, দ্বিগুণও চলে না, নাম-চুক্তি অটুট।

মাপা: ৬টি সফল PR run-এ Heavy (179–246s) সবসময় শেষে শেষ হত; CodeQL/governance ~২২৫s। battery (pytest +
coverage) ও guards (Phase 0 ratchet/fuzz + advisory) আলাদা হলে Heavy আর critical path-এর একক মালিক নয়।
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "ops" / "ci"))
import yaml  # noqa: E402

BATTERY_ONLY = {
    "Run Full Unit & Component Guard Battery",
    "Upload battery coverage shard (combined by coverage-gate)",
}
# বাংলা: advisory fast-preflight PR থেকে সরানো হয়েছে; combined coverage gate আলাদা job (coverage-gate)।
GUARDS_ONLY = {"Import-time ratchet + contract fuzz (Phase 0)",
               "Critical Security & Architecture Guards Suite"}
BATTERY_SHARDS = ["battery-1", "battery-2", "battery-3"]


def _job():
    return yaml.safe_load((ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))["jobs"]["tests"]


def test_battery_split_into_three_shards_plus_guards_keeps_the_name_contract():
    job = _job()
    assert job["strategy"]["matrix"] == {"shard": [*BATTERY_SHARDS, "guards"]}
    assert job["strategy"]["fail-fast"] is True  # বাংলা: এক shard লাল হলে বাকি shard/workflow fail-fast cancel হয়
    for shard in job["strategy"]["matrix"]["shard"]:
        assert shard in (*BATTERY_SHARDS, "guards")


def test_every_step_runs_on_exactly_the_intended_shard():
    steps = {step.get("name") or step.get("uses"): step for step in _job()["steps"]}
    assert BATTERY_ONLY | GUARDS_ONLY <= set(steps)
    for name in BATTERY_ONLY:
        cond = str(steps[name]["if"])
        assert "startsWith(matrix.shard, 'battery')" in cond and "guards" not in cond, name
    for name in GUARDS_ONLY:
        cond = str(steps[name]["if"])
        assert "matrix.shard == 'guards'" in cond and "battery" not in cond, name
    # বাংলা: setup/install দুই shard-এই লাগে (ratchet/fuzz core import করে) — কোনো shard-শর্ত নয়
    install = steps["Install dependencies"]
    assert "if" not in install and "-r apps/core/requirements.lock" in install["run"]
    unscoped = [n for n, s in steps.items() if "matrix.shard" not in str(s.get("if", ""))]
    # বাংলা (#2080 Phase 3): shard-নিরপেক্ষ ধাপ = dependency ইনস্টল + বুটস্ট্র্যাপ।
    # আগে এখানে **সরাসরি** `actions/setup-python@` খোঁজা হতো, কিন্তু preflight এখন
    # `./.github/actions/python-setup` কম্পোজিট ব্যবহার করে (একই pinned setup-python
    # ভেতরে) — তাই টেস্টটা নিজের আকৃতির কারণেই লাল হচ্ছিল (main-এ আগে থেকেই)।
    bootstrap = {
        n
        for n in steps
        if str(n).startswith(("actions/checkout@", "actions/setup-python@", "./.github/actions/"))
    }
    assert set(unscoped) <= {"Fail-closed on fast-gate result (not skip)", "Fail-fast cancel workflow on failure", "Install dependencies", "./.github/actions/enforce-lf", *bootstrap}, unscoped
