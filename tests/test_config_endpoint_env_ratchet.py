"""Scattered endpoint-env ratchet in ops/ci/check_config_control_plane.py.

বাংলা মন্তব্য: রানটাইম কোডে (core/, gateway/) canonical endpoint ENV সরাসরি os.getenv দিয়ে
পড়া ধরা হয়; টেস্ট ও canonical reader ফাইল বাদ। SUPABASE_URL-এর ক্যাপ 0 — নতুন পাঠ FAIL।
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def guard():
    spec = importlib.util.spec_from_file_location(
        "check_config_control_plane", ROOT / "ops" / "ci" / "check_config_control_plane.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_runtime_reads_are_counted_but_tests_and_readers_are_exempt(guard, tmp_path):
    _write(tmp_path, "apps/core/api/routes/x.py", 'import os\nurl = os.getenv("SUPABASE_URL")\n')
    _write(tmp_path, "apps/gateway/service/y.py", "import os\nu = os.environ['SUPABASE_URL']\n")
    _write(tmp_path, "apps/core/tests/test_x.py", 'import os\nos.getenv("SUPABASE_URL")\n')
    _write(tmp_path, "apps/gateway/tests/test_y.py", 'import os\nos.getenv("SUPABASE_URL")\n')
    _write(tmp_path, "apps/core/utils/environment.py", 'import os\nos.getenv("SUPABASE_URL")\n')
    _write(tmp_path, "apps/gateway/service/supabase_settings.py", 'import os\nos.getenv("SUPABASE_URL")\n')
    _write(tmp_path, "ops/ci/tool.py", 'import os\nos.getenv("SUPABASE_URL")\n')  # outside runtime roots

    hits = guard.scattered_endpoint_reads(tmp_path)

    assert hits["SUPABASE_URL"] == ["apps/core/api/routes/x.py:2", "apps/gateway/service/y.py:2"]


def test_a_new_scattered_read_fails_the_ratchet(guard, tmp_path):
    _write(tmp_path, "apps/core/finops/z.py", 'import os\nos.environ.get("SUPABASE_URL", "")\n')
    failures = guard.endpoint_env_failures(guard.scattered_endpoint_reads(tmp_path))
    assert len(failures) == 1
    assert "SUPABASE_URL" in failures[0]
    assert "apps/core/finops/z.py:2" in failures[0]


def test_live_tree_respects_the_caps(guard):
    assert guard.endpoint_env_failures(guard.scattered_endpoint_reads()) == []


@pytest.mark.parametrize(
    "module_name",
    ["gateway.service.supabase_settings", "core.utils.environment"],
)
def test_canonical_readers_normalise(module_name, monkeypatch):
    if module_name.startswith("core."):
        pytest.importorskip("pydantic_settings")
    module = pytest.importorskip(module_name)
    monkeypatch.setenv("SUPABASE_URL", "  https://proj.supabase.co/  ")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", " legacy ")
    assert module.supabase_url() == "https://proj.supabase.co"
    assert module.supabase_service_key() == "legacy"
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "role")
    assert module.supabase_service_key() == "role"
    monkeypatch.delenv("SUPABASE_URL")
    assert module.supabase_url() == ""
    assert os.environ.get("SUPABASE_URL") is None
