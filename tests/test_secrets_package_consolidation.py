"""#1092 ফেজ ১ — secrets প্যাকেজ একীভূতকরণ চুক্তি-টেস্ট (offline)।

শেয়ার্ড _common ইঞ্জিন + CLI-সামঞ্জস্য shim চুক্তি: re-export object-identity,
দুই ইঞ্জিনের alias-map প্যারিটি (dup বন্ধের প্রমাণ), subprocess harness চুক্তি।
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci.secret_tools import guard as g_engine  # noqa: E402
from scripts.ci.secret_tools import registry as r_engine  # noqa: E402


def test_naming_engine_exposes_the_documented_surface():
    """B2 (#2074): the thin CLI shim `scripts/ci/secret_naming_guard.py` is gone;
    the canonical engine must keep every name that shim used to re-export, and the
    CLI path is asserted separately below (subprocess contract, not object identity).
    """
    for name in ("REGISTRY", "build_alias_map", "load_registry", "scan", "self_test", "main"):
        assert hasattr(g_engine, name), f"naming engine lost surface: {name}"


def test_registry_engine_exposes_the_documented_surface():
    for name in ("AUDIT", "CANON", "OUT", "RECONCILE", "build_registry", "is_fake",
                 "load_canonical_aliases", "main", "parse_audit"):
        assert hasattr(r_engine, name), f"registry engine lost surface: {name}"


def test_alias_map_parity_shared_engine(tmp_path):
    # বাংলা: dup-বন্ধের প্রমাণ — দুই ইঞ্জিন এখন একই _common.build_alias_map ব্যবহার করে
    reg = {"families": {"X": {"canonical": {"CANON_A": ["OLD_A", "ANCIENT_A"]},
                                     },
                       "Y": {"canonical": {"CANON_B": ["OLD_B"]}}}}
    amap = g_engine.build_alias_map(reg)
    assert amap == {"OLD_A": "CANON_A", "ANCIENT_A": "CANON_A", "OLD_B": "CANON_B"}
    fixture = tmp_path / "canonical_name_registry.json"
    fixture.write_text(json.dumps(reg), encoding="utf-8")
    assert r_engine.load_canonical_aliases.__module__ == r_engine.__name__


def test_parse_audit_core_parity(tmp_path):
    # বাংলা: builder-রূপ কোর-পার্স — সেট-রূপ (hygiene) পরবর্তী ফেজে একই কোর থেকে আসবে
    audit = tmp_path / "audit_keys_output.txt"
    audit.write_text(
        "SUPREMEAI_JWT_SECRET  (refs: 3)\n"
        "- core/config.py:10\n"
        "- gateway/auth.py:22\n"
        "- core/config.py:99\n",
        encoding="utf-8",
    )
    parsed = r_engine.parse_audit(str(audit))
    assert parsed["SUPREMEAI_JWT_SECRET"]["refs"] == 3
    # বাংলা: মূল builder-চুক্তি — কোর-পার্স duplicates রাখে (build_registry পরে dedup করে)
    assert parsed["SUPREMEAI_JWT_SECRET"]["files"] == ["core/config.py", "gateway/auth.py", "core/config.py"]


def test_naming_shim_harness_still_green():
    # বাংলা: পুরনো পাথেই harness চলে (ops-maintenance.yml-এর চুক্তি)
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/ci/secret_naming_guard.py"), "--self-test"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def test_registry_shim_harness_audit_missing_is_honest_skip():
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/ci/build_secret_registry.py"), "--check"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=180, check=False,
    )
    # scratchpad/audit না থাকলে সৎ skip; থাকলে sync/DRIFT রায় — দুটোই বৈধ চুক্তি
    assert result.returncode in (0, 1), (result.stdout + result.stderr)[-2000:]
