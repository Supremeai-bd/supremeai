"""Guards for the app.py route split (gateway/service/*_routes.py + route_seam).

বাংলা মন্তব্য: route-গুলো app.py থেকে APIRouter মডিউলে সরানো হয়েছে; app-স্তরের নাম তারা
``_seam("name")`` দিয়ে call-time-এ app মডিউল থেকে পড়ে। তিনটি regression এখানে আটকানো হয়:
  ১. app.py-র কোনো "unused" import মুছে ফেললে সংশ্লিষ্ট seam runtime-এ AttributeError দেবে;
  ২. route মডিউল মডিউল-স্কোপে app import করলে import cycle হবে;
  ৩. app-এ monkeypatch সরানো route-এ না পৌঁছালে test-গুলো ভুল জিনিস পরীক্ষা করবে।
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway.service import app as edge
from gateway.service import route_seam

SERVICE = Path(__file__).resolve().parents[1] / "service"
ROUTE_MODULES = sorted(SERVICE.glob("*_routes.py"))
SEAM_RE = re.compile(r'_seam\("([A-Za-z_][A-Za-z0-9_]*)"\)')


def test_split_modules_exist_and_are_included():
    names = {p.stem for p in ROUTE_MODULES}
    assert len(names) >= 11, names
    for stem in names:
        assert hasattr(edge, f"_{stem}_router"), f"app.py no longer includes {stem}.router"


@pytest.mark.parametrize("path", ROUTE_MODULES, ids=lambda p: p.stem)
def test_every_seam_name_resolves_on_app(path):
    """An app.py import that looks unused may be a seam — removing it must fail here, not in prod."""
    missing = sorted({n for n in SEAM_RE.findall(path.read_text(encoding="utf-8")) if not hasattr(edge, n)})
    assert not missing, f"{path.name} reads app.{missing} via _seam but app.py no longer defines them"


@pytest.mark.parametrize("path", ROUTE_MODULES + [SERVICE / "route_seam.py"], ids=lambda p: p.stem)
def test_route_modules_never_import_app_at_module_scope(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not (mod.endswith(".app") or mod in {"app", "service.app"}), f"{path.name}: module-scope app import"
            assert not any(a.name == "app" for a in node.names), f"{path.name}: module-scope app import"
        if isinstance(node, ast.Import):
            assert not any(a.name.endswith("service.app") for a in node.names), f"{path.name}: module-scope app import"


def test_seam_reads_the_current_app_binding(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(edge, "squad", sentinel)
    assert route_seam.seam("squad") is sentinel


def test_patch_on_app_reaches_a_moved_route(monkeypatch):
    """`_verify_client_auth` patched on app decides auth for a route that now lives in agent_proxy_routes."""
    from unittest.mock import AsyncMock

    forward = AsyncMock(return_value={"tools": []})
    monkeypatch.setattr(edge, "_forward_agent_request", forward)
    client = TestClient(edge.app)
    monkeypatch.setattr(edge, "_verify_client_auth", lambda *_a, **_k: False)
    assert client.get("/api/v1/agent/tools").status_code == 401
    forward.assert_not_awaited()
    monkeypatch.setattr(edge, "_verify_client_auth", lambda *_a, **_k: True)
    assert client.get("/api/v1/agent/tools").status_code == 200
    forward.assert_awaited()
