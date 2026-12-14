"""`build_secret_registry.is_fake` decides what counts as a real secret.

If a placeholder is treated as real, the registry claims a secret exists that
nobody can rotate; if a real one is treated as fake, it drops out of the
registry and stops being monitored. Both directions are pinned.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "ci"))

import build_secret_registry as registry  # noqa: E402
from scripts.ci.secret_tools import registry as registry_engine  # noqa: E402


def test_placeholders_are_fake():
    for key in ("TEST_TOKEN", "MOCK_KEY", "PLACEHOLDER_VALUE", "REDACTED_SECRET",
                "TOTALLY_UNKNOWN_KEY", "VAULT_TOKEN", "MY_SECRET"):
        assert registry.is_fake(key), key


def test_real_names_are_not_fake():
    for key in ("GITHUB_TOKEN", "RENDER_API_TOKEN", "SUPABASE_SERVICE_ROLE_KEY",
                "MCP_TOWER_AUTH_TOKEN"):
        assert not registry.is_fake(key), key


def test_matching_is_prefix_only():
    # A real name that merely CONTAINS a placeholder marker stays real.
    assert not registry.is_fake("GITHUB_TOKEN_ROTATION")


# বাংলা (#2197 follow-up): audit ইনপুট রিপোতে নেই — তাই registry-র মৃত path ধরা ও ছাঁটা audit ছাড়াই হয়।
def _fixture(tmp_path):
    (tmp_path / "live.py").write_text("X = 1\n", encoding="utf-8")
    return {
        "A_TOKEN": {"canonical": "A_TOKEN", "file_count": 2, "files": ["live.py", "gone.py"], "refs": 7},
        "B_TOKEN": {"canonical": "B_TOKEN", "file_count": 1, "files": ["gone.py"], "refs": 3},
    }


def test_stale_paths_lists_only_missing_files(tmp_path):
    assert registry_engine.stale_paths(_fixture(tmp_path), tmp_path) == ["A_TOKEN: gone.py", "B_TOKEN: gone.py"]


def test_prune_missing_keeps_entries_and_refs_snapshot(tmp_path):
    reg = _fixture(tmp_path)
    assert registry_engine.prune_missing(reg, tmp_path) == 2
    assert reg["A_TOKEN"]["files"] == ["live.py"] and reg["A_TOKEN"]["file_count"] == 1
    # বাংলা: entry থাকে (vault/alias তথ্য) — refs audit snapshot, বানানো হয় না
    assert reg["B_TOKEN"]["files"] == [] and reg["B_TOKEN"]["file_count"] == 0
    assert (reg["A_TOKEN"]["refs"], reg["B_TOKEN"]["refs"]) == (7, 3)
    assert registry_engine.stale_paths(reg, tmp_path) == []


def test_write_registry_matches_committed_format(tmp_path):
    out = tmp_path / "env_registry.json"
    registry_engine.write_registry({"A": {"files": []}}, str(out))
    assert out.read_text(encoding="utf-8") == '{\n  "A": {\n    "files": []\n  }\n}\n'


def test_committed_registry_has_no_stale_paths():
    import json
    reg = json.loads((REPO_ROOT / "scripts/ci/env_registry.json").read_text(encoding="utf-8"))
    assert registry_engine.stale_paths(reg, REPO_ROOT) == [], "run build_secret_registry.py --prune-missing"
