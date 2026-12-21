"""K3.1 key-surface minimap চুক্তি-টেস্ট (Unified-Key Plan)।

বাংলা: জেনারেটেড মানচিত্রের schema, pending-by-dir বিন্যাস, unified-key consumer
স্ক্যান, self-exclusion (নিজের ফাইল census/লেন-তালিকাকে pollute করতে পারে না),
এবং markdown render — সব hermetic fixture-root-এ প্রমাণিত।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "ops" / "ci" / "key_surface_minimap.py"

sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))

from key_surface_minimap import build_minimap, render_markdown  # noqa: E402


def _fixture_root(tmp_path: Path) -> Path:
    """pytest fixture-root — স্ক্রিপ্টের self-test fixture থেকে ইচ্ছাকৃত ভিন্ন
    লে-আউট (nested svc dir, ভিন্ন ফাইল-নাম/ক্রম): একই চুক্তি, ভিন্ন আকৃতি —
    duplicate-regression guard-এর জন্য কখনো clone নয়।"""
    root = tmp_path
    (root / "ops" / "ci").mkdir(parents=True, exist_ok=True)
    pkey = "_".join(("GROQ", "API", "KEY"))
    (root / "ops" / "ci" / "provider_key_inventory.json").write_text(
        json.dumps({"totals": {"files_with_provider_keys": 2, "pending_migration": 1,
                               "roles": {"send": 1, "config": 1}}}),
        encoding="utf-8",
    )
    svc = root / "core" / "svc"
    svc.mkdir(parents=True, exist_ok=True)
    (svc / "sender.py").write_text(
        "import os\n"
        f"KEY = os.environ[{pkey!r}]\n"
        "def send(key):\n    return key\n",
        encoding="utf-8",
    )
    (root / "core" / "naming.py").write_text(
        f"NAMES = {{'groq': {pkey!r}}}\n", encoding="utf-8"
    )
    (root / "core" / "unified_consumer.py").write_text(
        "token = os.environ['SUPREMEAI_API_KEY']\nroute = (token, 'url')\n",
        encoding="utf-8",
    )
    return root


def test_minimap_schema_and_counts(tmp_path: Path):
    root = _fixture_root(tmp_path)
    mm = build_minimap(root, root / "ops" / "ci" / "provider_key_inventory.json")
    assert mm["schema"] == "key-surface-minimap/1"
    assert mm["totals"]["files_with_provider_keys"] == 2
    assert mm["pending_by_top_dir"].get("core") == 1  # nested svc/ counts under top-dir
    assert mm["trend"]["baseline_pending"] == 1 and mm["trend"]["live_pending"] == 1
    assert "core/unified_consumer.py" in mm["unified_key_consumers"]["files_referencing"]


def test_ci_lanes_exclude_self(tmp_path: Path):
    root = _fixture_root(tmp_path)
    mm = build_minimap(root, root / "ops" / "ci" / "provider_key_inventory.json")
    assert mm["ci_unified_first_lanes"] == []


def test_render_markdown_contains_map(tmp_path: Path):
    root = _fixture_root(tmp_path)
    mm = build_minimap(root, root / "ops" / "ci" / "provider_key_inventory.json")
    md = render_markdown(mm)
    assert "Key-Surface Minimap" in md and "SUPREMEAI_API_KEY" in md and "core" in md


def test_committed_minimap_fresh_and_valid():
    committed = REPO_ROOT / "ops" / "ci" / "key_surface_minimap.json"
    mm = json.loads(committed.read_text(encoding="utf-8"))
    assert mm["schema"] == "key-surface-minimap/1"
    assert mm["trend"]["live_pending"] <= mm["trend"]["baseline_pending"]  # ratchet honest
    # reorg-পরবর্তী canonical path (#2596 E1: artifact পুনর্জন্মে পুরনো path-drift ধরা)
    assert set(mm["chokepoints"]) == {
        "apps/core/llm/llm_gateway/registry.py",
        "infra/edge-gateway/src/lib/providerVault.ts",
    }
    assert "ops/ci/ai_pr_evaluator.py" in mm["ci_unified_first_lanes"]
    assert "ops/ci/key_surface_minimap.py" not in mm["ci_unified_first_lanes"]


def test_self_test_passes():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--self-test"], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
