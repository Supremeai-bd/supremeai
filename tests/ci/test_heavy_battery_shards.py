"""বাংলা (P5): Heavy Test Battery দুই shard-এ — কোনো ধাপ হারায় না, দ্বিগুণও চলে না, নাম-চুক্তি অটুট।

মাপা: ৬টি সফল PR run-এ Heavy (179–246s) সবসময় শেষে শেষ হত; CodeQL/governance ~২২৫s। battery (pytest +
coverage) ও guards (Phase 0 ratchet/fuzz + advisory) আলাদা হলে Heavy আর critical path-এর একক মালিক নয়।
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
from workflow_split_support import unified_jobs  # noqa: E402

import analyze_pipeline_timing  # noqa: E402
import pr_recovery_gate  # noqa: E402

BATTERY_ONLY = {"Run Full Unit & Component Guard Battery", "Coverage gate (PR lane — floors measured on this battery)",
                "Publish CI Attestation to MCP Tower"}
GUARDS_ONLY = {"Advisory fast-preflight (Phase 6 — experimental, measurement)",
               "Import-time ratchet + contract fuzz (Phase 0)", "Advisory Python similarity evidence",
               "Upload similarity advisory"}


def _job():
    return unified_jobs()["render-heavy-gate-fallback"]


def test_two_shards_keep_the_heavy_check_name_contract():
    job = _job()
    assert job["strategy"]["matrix"] == {"shard": ["battery", "guards"]}
    assert job["strategy"]["fail-fast"] is False  # বাংলা: এক shard লাল হলেও অন্যটির সংকেত হারায় না
    assert "matrix" not in job["name"]  # বাংলা: GitHub নিজেই " (battery)" যোগ করে — prefix অপরিবর্তিত
    for shard in job["strategy"]["matrix"]["shard"]:
        shown = f"{job['name']} ({shard})"
        assert "Heavy Test Battery" in shown
        assert pr_recovery_gate.map_job_name(shown) == "render-heavy-gate-fallback"
        assert shown.startswith("Tier 2: Heavy Test Battery")
    # বাংলা: timing report Heavy-কে prefix-এ তালিকা হিসেবে নেয় — দুই shard-ই আলাদা সারিতে আসে
    run = {"id": 1, "jobs": [{"name": f"{job['name']} ({s})", "conclusion": "success",
                              "started_at": "2026-12-10T00:00:00Z", "completed_at": "2026-12-10T00:01:00Z"}
                             for s in ("battery", "guards")]}
    rows = analyze_pipeline_timing.summarize_run(run)["heavy_jobs"]
    assert [row["name"].rsplit(" ", 1)[1] for row in rows] == ["(battery)", "(guards)"]


def test_every_step_runs_on_exactly_the_intended_shard():
    steps = {step.get("name") or step.get("uses"): step for step in _job()["steps"]}
    assert BATTERY_ONLY | GUARDS_ONLY <= set(steps)
    for name in BATTERY_ONLY:
        cond = str(steps[name]["if"])
        assert "matrix.shard == 'battery'" in cond and "guards" not in cond, name
    for name in GUARDS_ONLY:
        cond = str(steps[name]["if"])
        assert "matrix.shard == 'guards'" in cond and "battery" not in cond, name
    # বাংলা: setup/install দুই shard-এই লাগে (ratchet/fuzz core import করে) — কোনো shard-শর্ত নয়
    install = steps["Install dependencies"]
    assert "if" not in install and "-r core/requirements.lock" in install["run"]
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
    assert set(unscoped) <= {"Install dependencies", "./.github/actions/enforce-lf", *bootstrap}, unscoped
