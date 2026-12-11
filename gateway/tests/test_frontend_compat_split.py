"""P2 split of gateway/service/frontend_compat.py — pins what moved and what was removed.

- Speech (Edge TTS + STT cascade) lives in ``frontend_compat_speech``; the
  facade registers it at its original position, so paths and order are unchanged.
- The speech module never imports ``frontend_compat`` (one-way, no cycle).
- The "Unified Admin Test Suite" (``/api/admin/test/run``, ``/test/suite``,
  ``/admin/test``, ``/admin/playground``, ``/api/admin/test/ui``) was removed:
  it had no admin guard and returned hard-coded success — gateway "healthy" at
  1.5 ms, three providers "operational" with invented latencies, and a
  synthesized chat reply. Nothing referenced it (no frontend, spec or test).
- ``MCP_TOWER_SERVICES_CATALOG`` (121 lines of data) had no reader anywhere.
"""

from __future__ import annotations

import ast
from pathlib import Path

import service.frontend_compat as fc
import service.frontend_compat_speech as speech

SERVICE = Path(__file__).resolve().parents[1] / "service"


def _routes() -> list[tuple[str, str]]:
    return [(min(r.methods), r.path) for r in fc.router.routes]


def test_speech_routes_are_registered_from_the_split_module() -> None:
    by_path = {r.path: r.endpoint for r in fc.router.routes}
    assert by_path["/api/tts/edge"] is speech.fe_tts_edge
    assert by_path["/api/tts"] is speech.fe_tts_edge
    assert by_path["/api/transcribe"] is speech.fe_transcribe
    # The canonical facade still exposes the names (B2 #2074: the
    # gateway/frontend_compat.py star-import shim was deleted).
    assert fc.fe_tts_edge is speech.fe_tts_edge
    assert fc.fe_transcribe is speech.fe_transcribe


def test_speech_routes_keep_their_original_order() -> None:
    paths = [p for _, p in _routes()]
    i = paths.index("/api/avatar/analyze-face")
    assert paths[i + 1 : i + 4] == ["/api/tts/edge", "/api/tts", "/api/transcribe"]
    assert paths[i + 4] == "/api/llm-gateway/latency"


def test_speech_module_does_not_import_the_facade() -> None:
    tree = ast.parse((SERVICE / "frontend_compat_speech.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    assert not any(m.endswith("frontend_compat") for m in imported), imported


def test_fake_admin_test_harness_is_gone() -> None:
    paths = {p for _, p in _routes()}
    for gone in ("/api/admin/test/run", "/api/admin/test/suite", "/api/admin/test/ui", "/admin/test", "/admin/playground"):
        assert gone not in paths, f"{gone} came back — it must not return hard-coded success"
    src = (SERVICE / "frontend_compat.py").read_text(encoding="utf-8")
    assert "সুপ্রিম এআই সিস্টেম সম্পূর্ণ সচল" not in src  # the synthesized chat reply
    assert "MCP_TOWER_SERVICES_CATALOG" not in src
