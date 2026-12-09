"""Dedicated tests for scripts/lib/auto_discovery.py (SCRIPT-INTELLIGENCE LIB v9).

বাংলা মন্তব্য: ৫২২-লাইনের এই কোর লাইবের নিজস্ব কোনো টেস্ট ছিল না —
test_script_index_freshness.py শুধু এর ফাইলটাই ক্লোনে কপি করে (আচরণ নয়)।
ফলে lib ভাঙলে consumer স্ক্রিপ্ট (index generator, guards) নিঃশব্দে ভুল
ইনভেন্টরি বানাতো। এখন discovery চুক্তিগুলো (fail-loud, env-override,
tracked-only, AST-based routes) সরাসরি লক করা হলো — hermetic, নেটওয়ার্ক/DB ছাড়া।
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from lib.auto_discovery import (
    DiscoveryError,
    discover_core_modules,
    discover_fastapi_routes,
    discover_files,
    discover_py_files,
    discover_service_urls,
    existing_paths,
    find_repo_root,
    get_layout,
    require,
)

# --------------------------------------------------------------------------- #
# Repo layout / root
# --------------------------------------------------------------------------- #

def test_find_repo_root_from_this_file_is_repo_root():
    root = find_repo_root(start=Path(__file__))
    assert (root / "scripts" / "lib" / "auto_discovery.py").is_file()


def test_find_repo_root_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPREMEAI_REPO_ROOT", str(tmp_path))
    assert find_repo_root() == tmp_path.resolve()


def test_find_repo_root_env_override_invalid_is_fail_loud(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_REPO_ROOT", "/nonexistent/dir/xyz")
    with pytest.raises(DiscoveryError):
        find_repo_root()


def test_get_layout_has_scripts_and_docs():
    layout = get_layout()
    assert layout.scripts is not None and layout.scripts.is_dir()
    assert layout.docs is not None and layout.docs.is_dir()


# --------------------------------------------------------------------------- #
# File discovery
# --------------------------------------------------------------------------- #

def test_discover_py_files_tracked_only_excludes_untracked(tmp_path, monkeypatch):
    # বাংলা: git repo নয় এমন tmp গাছে git ls-files ব্যর্থ → rglob fallback।
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("no", encoding="utf-8")
    monkeypatch.setenv("DISCOVER_PY_ROOT", str(tmp_path))
    files = discover_py_files(base=tmp_path, env="DISCOVER_PY_ROOT")
    names = {f.name for f in files}
    assert names == {"a.py", "b.py"}


def test_discover_files_glob_with_negation(tmp_path):
    (tmp_path / "keep.json").write_text("{}", encoding="utf-8")
    (tmp_path / "drop.json.bak").write_text("{}", encoding="utf-8")
    found = discover_files(tmp_path, ("*.json", "!*.bak"))
    assert [p.name for p in found] == ["keep.json"]


def test_existing_paths_drops_stale_entries(tmp_path):
    live = tmp_path / "live.py"
    live.write_text("ok\n", encoding="utf-8")
    out = existing_paths([live, tmp_path / "deleted_long_ago.py"])
    assert [p.name for p in out] == ["live.py"]


def test_require_fails_loud_on_empty_discovery():
    # বাংলা: খালি ফলাফলে নিঃশব্দে green হওয়া নিষিদ্ধ — DiscoveryError আশা করি।
    with pytest.raises(DiscoveryError):
        require([], "guards")


# --------------------------------------------------------------------------- #
# AST route discovery
# --------------------------------------------------------------------------- #

def test_discover_fastapi_routes_finds_decorated_routes(tmp_path, monkeypatch):
    pkg = tmp_path / "api"
    pkg.mkdir()
    (pkg / "health.py").write_text(
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "\n"
        "@router.get('/live')\n"
        "async def live():\n"
        "    return {'ok': True}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DISCOVER_ROUTES_ROOT", str(tmp_path))
    routes = discover_fastapi_routes(root=tmp_path)
    assert [(r.method, r.path) for r in routes] == [("get", "/live")]


def test_discover_fastapi_routes_ignores_unrelated_decorators(tmp_path):
    (tmp_path / "plain.py").write_text(
        "app = object()\n"
        "@app.custom('x')\n"
        "def f():\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert discover_fastapi_routes(root=tmp_path) == []


# --------------------------------------------------------------------------- #
# Core module roles + service urls
# --------------------------------------------------------------------------- #

def test_discover_core_modules_finds_config_role():
    core = discover_core_modules()
    # বাংলা: এই রিপোতে config role টি অবশ্যই থাকা চাই — না থাকলে layout বদলেছে।
    assert "config" in core, f"config role missing: {list(core)}"


def test_discover_service_urls_env_pin_wins(monkeypatch):
    monkeypatch.setenv(
        "PRE_MERGE_SERVICE_URLS",
        '{"primary": "https://example.invalid"}',
    )
    disc = discover_service_urls()
    assert disc.urls() == {"primary": "https://example.invalid"}


def test_discover_service_urls_fail_loud_when_nothing_discoverable(monkeypatch):
    for var in ("PRE_MERGE_SERVICE_URLS", "RENDER_SERVICES", "RENDER_PRIMARY_URL"):
        monkeypatch.delenv(var, raising=False)
    # বাংলা: এই রিপোতে render.yaml আছে; বাহ্যিক উৎস সরিয়ে fail-loud পথ যাচাই করি।
    import lib.auto_discovery as ad

    monkeypatch.setattr(ad, "discover_files", lambda *a, **k: [])
    with pytest.raises(DiscoveryError):
        discover_service_urls(fail_loud=True)
