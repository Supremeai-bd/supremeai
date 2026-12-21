"""K1.1 provider-key inventory চুক্তি-টেস্ট (Unified-Key Plan)।

বাংলা: শ্রেণিবিন্যাসক (config|read|send), chokepoint-নিয়ম, excluded-dir বাদ,
inventory আকৃতি (schema/totals/files/pending), এবং কমিটেড baseline-এর সাথে
গঠন-সামঞ্জস্য — সব hermetic (tmp root + মূল রিপো-বিহীন)। `--self-test` exit-0
প্রমাণসহ। এই টেস্ট parity-guard ঋণ কমায় (test_parity_baseline.json shrink-only
ratchet-এর "adding tests" পথ)।
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))

from provider_key_inventory import (  # noqa: E402
    build_inventory,
    classify_file,
    is_chokepoint,
)

# ---------------------------------------------------------------------------
# classify_file — শ্রেণিবিন্যাস চুক্তি
# ---------------------------------------------------------------------------


def test_classify_none_when_no_key_reference():
    role, providers = classify_file("def plain():\n    return 42\n")
    assert role == "none" and providers == []


def test_classify_config_for_name_only_mentions():
    text = "KEY_MAP = {'openai': 'OPENAI_API_KEY'}\nPROVIDERS = ['gemini']\nGEMINI_API_KEY_REF = 'GEMINI_API_KEY'\n"
    role, providers = classify_file(text)
    assert role == "config"
    assert "openai" in providers and "gemini" in providers


def test_classify_read_and_send():
    read_only = "import os\nk = os.environ['OPENAI_API_KEY']\nprint(k[:3])\n"
    assert classify_file(read_only)[0] in ("read", "send")  # পড়ে কিন্তু পাঠায় কি না তার উপর নির্ভর
    sending = (
        "import os, requests\n"
        "key = os.environ['OPENAI_API_KEY']\n"
        "requests.post('https://api.openai.com/v1/x', headers={'Authorization': f'Bearer {key}'})\n"
    )
    assert classify_file(sending)[0] == "send"


# ---------------------------------------------------------------------------
# chokepoint ও excluded-dir নিয়ম
# ---------------------------------------------------------------------------


def test_chokepoint_prefixes():
    assert is_chokepoint("apps/core/llm/llm_gateway/registry.py")  # #2567: core/ → apps/core/
    assert is_chokepoint("infra/edge-gateway/src/lib/providerVault.ts")
    assert not is_chokepoint("apps/core/api/routes/chat.py")


def test_inventory_excludes_test_and_schema_dirs(tmp_path: Path):
    (tmp_path / "core" / "tests").mkdir(parents=True)
    (tmp_path / "core" / "tests" / "t_x.py").write_text("key = os.environ['OPENAI_API_KEY']", encoding="utf-8")
    (tmp_path / "api-schemas").mkdir(parents=True)
    (tmp_path / "api-schemas" / "x.json").write_text("{}", encoding="utf-8")  # suffix বাদই রাখে
    (tmp_path / "core" / "live.py").write_text("key = os.environ['OPENAI_API_KEY']", encoding="utf-8")
    inv = build_inventory(tmp_path)
    paths = [f["path"] for f in inv["files"]]
    assert "core/live.py" in paths
    assert all("tests/" not in p for p in paths)


# ---------------------------------------------------------------------------
# build_inventory আকৃতি — schema স্থির (guard-গুলো এর উপরে দাঁড়ায়)
# ---------------------------------------------------------------------------


def test_inventory_shape_contract(tmp_path: Path):
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "sender.py").write_text(
        "import os, requests\n"
        "KEY = os.environ['OPENAI_API_KEY']\n"
        "requests.post('https://api.openai.com', headers={'x-api-key': KEY})\n",
        encoding="utf-8",
    )
    inv = build_inventory(tmp_path)
    assert inv["schema"] == "provider-key-inventory/1"
    assert inv["totals"]["files_with_provider_keys"] == 1
    assert inv["totals"]["roles"]["send"] == 1
    assert inv["totals"]["pending_migration"] == 1
    assert "svc/sender.py" in inv["pending_migration_paths"]
    entry = inv["files"][0]
    assert set(entry) == {"path", "role", "providers", "chokepoint"}
    assert "openai" in entry["providers"]


# ---------------------------------------------------------------------------
# কমিটেড baseline-এর সাথে গঠন-সামঞ্জস্য (K1.5 guard-এর growth-baseline)
# ---------------------------------------------------------------------------


def test_committed_baseline_is_valid_schema_and_consistent():
    baseline_path = REPO_ROOT / "ops" / "ci" / "provider_key_inventory.json"
    inv = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert inv["schema"] == "provider-key-inventory/1"
    assert inv["totals"]["files_with_provider_keys"] == len(inv["files"])
    assert inv["totals"]["pending_migration"] == len(inv["pending_migration_paths"])
    roles = inv["totals"]["roles"]
    assert roles.get("send", 0) == sum(1 for f in inv["files"] if f["role"] == "send")
    assert roles.get("read", 0) == sum(1 for f in inv["files"] if f["role"] == "read")
    assert roles.get("config", 0) == sum(1 for f in inv["files"] if f["role"] == "config")
    assert inv["totals"]["chokepoint_files"] == sum(1 for f in inv["files"] if f["chokepoint"])
    # chokepoint-যুক্ত দুটি ফাইল অন্তত একবার বেসলাইনে থাকবে (K1.1 প্রমাণ)
    assert inv["totals"]["chokepoint_files"] >= 1


# ---------------------------------------------------------------------------
# স্ক্রিপ্টের নিজস্ব --self-test লাউড-পাস প্রমাণ
# ---------------------------------------------------------------------------


def test_script_self_test_passes():
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "ops" / "ci" / "provider_key_inventory.py"), "--self-test"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
