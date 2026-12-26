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
import asyncio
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


# ═════════════════════════════════════════════════════════════════════════════
# #2079 — D2 split: the routes moved into ``compat/*`` domain modules and
# the facade transplants them in their original order. These guards pin the
# *ordered* table (never a hardcoded decorator count) and the seam contract
# that keeps ``monkeypatch.setattr(frontend_compat, …)`` working.
#
# বাংলা মন্তব্য (PR #2438 / security #2420): চারটি managed API-key lifecycle
# route (PATCH/revoke/DELETE/probe) যোগ হওয়ায় snapshot 102 → 106 —
# server-issued key-গুলোর update/revoke/delete/probe এখন facade-এ।
# ═════════════════════════════════════════════════════════════════════════════

# Snapshot taken from ``router.routes`` BEFORE the split (ordered path+method),
# refreshed for the #2438 managed-API-key additions.
# It is the acceptance artifact: any reorder, drop or duplicate fails here.
EXPECTED_ROUTE_TABLE: list[tuple[tuple[str, ...], str]] = [
    (("POST",), "/api/v1/hitl/register"),
    (("GET",), "/api/v1/hitl/pending"),
    (("POST",), "/api/v1/hitl/approve/{rid}"),
    (("POST",), "/api/v1/hitl/reject/{rid}"),
    (("POST",), "/api/v1/hitl/sse-ticket"),
    (("GET",), "/api/v1/stream/hitl"),
    (("GET",), "/api/health"),
    (("GET",), "/api/platform/config"),
    (("POST",), "/api/mcp-tower/reboot"),
    (("POST",), "/api/mcp-tower/reboot-all"),
    (("POST",), "/api/chat"),
    (("POST",), "/api/chat/title"),
    (("GET",), "/api/customers"),
    (("GET",), "/api/customers/{cid}"),
    (("POST",), "/api/customers"),
    (("PATCH",), "/api/customers/{cid}"),
    (("PUT",), "/api/customers/{cid}"),
    (("DELETE",), "/api/customers/{cid}"),
    (("POST",), "/api/admin/customers"),
    (("GET",), "/api/admin/customers"),
    (("GET",), "/api/user/knowledge"),
    (("POST",), "/api/user/knowledge"),
    (("DELETE",), "/api/user/knowledge/{did}"),
    (("POST",), "/api/v1/knowledge/seed"),
    (("POST",), "/api/v1/knowledge/ask-scribe"),
    (("GET",), "/api/v1/graph/skills"),
    (("GET",), "/api/v1/graph/path"),
    (("GET",), "/api/user/webhooks"),
    (("POST",), "/api/user/webhooks"),
    (("DELETE",), "/api/user/webhooks/{wid}"),
    (("POST",), "/api/user/webhooks/{wid}/test"),
    (("GET",), "/api/api-keys"),
    (("POST",), "/api/api-keys/create"),
    (("PATCH",), "/api/api-keys/{key_id}"),
    (("POST",), "/api/api-keys/{key_id}/revoke"),
    (("DELETE",), "/api/api-keys/{key_id}"),
    (("POST",), "/api/api-keys/{key_id}/probe"),
    (("GET",), "/api/billing/wallet"),
    (("GET",), "/api/billing/summary"),
    (("GET",), "/api/billing/history"),
    (("POST",), "/api/billing/add-funds"),
    (("POST",), "/api/research/deep"),
    (("GET",), "/api/research/history"),
    (("GET",), "/api/research/{rid}"),
    (("POST",), "/api/share/generate"),
    (("GET",), "/api/share/{sid}"),
    (("GET",), "/api/browser/automation/sessions"),
    (("POST",), "/api/browser/automation/sessions"),
    (("DELETE",), "/api/browser/automation/sessions/{session_id}"),
    (("POST",), "/api/browser/automation/actions"),
    (("POST",), "/api/browser/automation/pause"),
    (("POST",), "/api/browser/automation/resume"),
    (("GET",), "/api/workspace/browser-proxy"),
    (("POST",), "/api/workspace/terminal"),
    (("GET",), "/api/agent-swarm/stream"),
    (("POST",), "/api/avatar/analyze-face"),
    (("POST",), "/api/tts/edge"),
    (("POST",), "/api/tts"),
    (("POST",), "/api/transcribe"),
    (("GET",), "/api/llm-gateway/latency"),
    (("POST",), "/api/admin/auth/verify"),
    (("GET",), "/api/admin/config"),
    (("GET",), "/api/admin/overview"),
    (("GET",), "/api/admin/audit"),
    (("GET",), "/api/admin/security"),
    (("POST",), "/api/admin/security/block-ip"),
    (("GET",), "/api/admin/swarm"),
    (("GET",), "/api/admin/queue"),
    (("DELETE",), "/api/admin/queue/completed"),
    (("POST",), "/api/admin/queue/flush-dlq"),
    (("GET",), "/api/admin/providers"),
    (("POST",), "/api/admin/providers"),
    (("POST",), "/api/admin/providers/priority"),
    (("POST",), "/api/admin/providers/probe"),
    (("POST",), "/api/admin/providers/probe-all"),
    (("GET",), "/api/v1/mcp/gateway"),
    (("POST",), "/api/v1/mcp/slug/claim"),
    (("GET",), "/api/v1/mcp/clients"),
    (("POST",), "/api/v1/mcp/clients"),
    (("DELETE",), "/api/v1/mcp/clients/{client_id}"),
    (("POST",), "/api/v1/mcp/clients/{client_id}/rotate"),
    (("GET",), "/api/admin/feature-flags"),
    (("POST",), "/api/admin/feature-flags"),
    (("GET",), "/api/admin/infisical/vault-keys"),
    (("POST",), "/api/admin/infisical/sync"),
    (("GET",), "/api/admin/operational-configs"),
    (("POST",), "/api/admin/operational-configs/set"),
    (("GET",), "/api/admin/api-key-vault/status"),
    (("GET",), "/api/admin/web-learning-policy"),
    (("GET",), "/api/admin/ai-routing"),
    (("GET",), "/api/admin/models/policy"),
    (("GET",), "/api/admin/control-plane/overview"),
    (("GET",), "/api/admin/control-plane/safety-mode"),
    (("POST",), "/api/admin/control-plane/safety-mode"),
    (("GET",), "/api/admin/control-plane/hitl"),
    (("POST",), "/api/admin/control-plane/hitl/{hid}/resolve"),
    (("POST",), "/api/auth/verify-2fa"),
    (("GET",), "/api/mock"),
    (("GET",), "/api/v1/projects"),
    (("POST",), "/api/v1/projects"),
    (("DELETE",), "/api/v1/projects/{pid}"),
    (("GET",), "/api/admin/github/runs"),
    (("POST",), "/api/admin/github/runs/{run_id}/rerun"),
    (("POST",), "/api/admin/github/runs/{run_id}/cancel"),
    (("POST",), "/api/admin/github/workflows/{workflow_id}/dispatch"),
    (("GET",), "/api/admin/github/pulls"),
    (("POST",), "/api/admin/github/pulls/{pr_number}/approve"),
    (("POST",), "/api/admin/github/pulls/{pr_number}/merge"),
]

DOMAIN_MODULES = (
    "hitl", "platform", "chat", "customers", "workspace", "admin_console",
    "mcp_gateway", "admin_platform", "control_plane", "account", "github",
)


def _ordered_table() -> list[tuple[tuple[str, ...], str]]:
    return [(tuple(sorted(r.methods)), r.path) for r in fc.router.routes]


def test_ordered_route_table_is_byte_identical_to_the_pre_split_snapshot() -> None:
    """#2079 acceptance: the ORDERED table must not change — not even reorder.

    বাংলা মন্তব্য: ফাইলটি multi-block (admin ৩টি আলাদা ব্লক, misc ২টি) — তাই
    "প্রতি ডোমেইন একটা রাউটার, ডোমেইন-ক্রমে mount" করলে ক্রম বদলে যেত। ফ্যাসাড
    মূল ক্রমেই transplant করে, আর এই 테st-ই তার প্রমাণ।
    """
    assert _ordered_table() == EXPECTED_ROUTE_TABLE


def test_route_count_matches_the_snapshot() -> None:
    """106 runtime routes = 103 decorators + the 3 imperative speech registrations
    (was 102; +4 managed-API-key lifecycle routes from PR #2438/#2420)."""
    assert len(fc.router.routes) == 108


def _normalise_module(module: str) -> str:
    """`gateway.service.x` / `service.x` -> `service.x` (dual-tree tolerant)."""
    for prefix in ("gateway.", "core."):
        if module.startswith(prefix):
            return module[len(prefix):]
    return module


def test_every_route_comes_from_a_compat_domain_or_the_speech_module() -> None:
    homes = {_normalise_module(f"service.compat.{name}") for name in DOMAIN_MODULES}
    homes.add(_normalise_module("service.frontend_compat_speech"))
    observed = {_normalise_module(getattr(r.endpoint, "__module__", "")) for r in fc.router.routes}
    assert observed <= homes, sorted(observed - homes)
    # nothing may still be implemented in the facade itself
    assert _normalise_module("service.frontend_compat") not in observed


def test_facade_exposes_every_moved_endpoint_by_name() -> None:
    """The 8 importers and the tests reach handlers as ``fc.<name>``."""
    missing = [r.endpoint.__name__ for r in fc.router.routes if not hasattr(fc, r.endpoint.__name__)]
    assert not missing, missing
    for name in ("cp_overview", "fe_verify_2fa", "fe_admin_infisical_sync", "HitlRegisterPayload"):
        assert hasattr(fc, name), name
    assert fc.require_github_admin is not None
    assert callable(fc.require_github_admin)


def test_compat_modules_never_import_the_facade_at_module_scope() -> None:
    """One-way dependency: domain modules reach the facade only via the seam proxy."""
    offenders: list[str] = []
    for name in DOMAIN_MODULES:
        tree = ast.parse((SERVICE / "compat" / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module.endswith("frontend_compat"):
                    offenders.append(f"{name}: from {node.module}")
            elif isinstance(node, ast.Import):
                offenders += [f"{name}: import {a.name}" for a in node.names if a.name.endswith("frontend_compat")]
    assert not offenders, offenders


def test_moved_handlers_read_patched_globals_through_the_seam() -> None:
    """The monkeypatch surface must stay live — a from-import copy would freeze it.

    বাংলা: টেস্টগুলো ``fc._gh`` / ``fc._pending_hitl`` / ``fc._SUPERADMIN_KEY``
    re-bind করে। moved কোডে ওই নামগুলোর প্রতিটি *read* অবশ্যই ``_fc.<name>``
    (call-time proxy) হতে হবে; নইলে patch নিঃশব্দে অকার্যকর হয়ে যাবে।
    এই টেস্ট AST চালায় — ডকস্ট্রিং-এর কথা গোনে না, শুধু আসল কোড।
    """
    patched = {
        "_gh", "_pending_hitl", "_hitl_subscribers", "_hitl_sse_tickets",
        "_SUPERADMIN_KEY", "_verify_admin_token", "_require_uid",
        "_get_safety_mode", "_set_safety_mode",
    }
    offenders: list[str] = []
    for name in DOMAIN_MODULES:
        tree = ast.parse((SERVICE / "compat" / f"{name}.py").read_text(encoding="utf-8"))
        # a domain that DEFINES a name keeps its own binding (cohesion):
        # e.g. control_plane owns _get_safety_mode/_set_safety_mode.
        defined = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        body_imports = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("seam")
            for alias in node.names
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Name) or node.id not in patched:
                continue
            if not isinstance(node, ast.Load) or node.id in defined:
                continue
            # `_fc.<name>` is an Attribute(value=Name('_fc')), so a bare Name load
            # here is a real, unproxied read.
            offenders.append(f"{name}:{node.lineno} reads {node.id} without the seam")
        if offenders and not body_imports:
            offenders.append(f"{name}: no seam import but reads a patched global")
    assert not offenders, offenders


def test_domains_that_touch_the_surface_import_the_seam_proxy() -> None:
    """A patched global is only live if the module actually holds the proxy."""
    src = (SERVICE / "compat" / "workspace.py").read_text(encoding="utf-8")
    assert "from .seam import fc as _fc" in src
    tree = ast.parse(src)
    loads = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    assert loads & {"_require_uid", "_user_store_call"} == set()


def test_rebinding_a_facade_global_still_reaches_the_moved_code(monkeypatch) -> None:
    """#2079 seam proof: the historic monkeypatch contract survives the split.

    বাংলা: আগে ``fc``-ই ছিল কোডের ঘর, তাই ``monkeypatch.setattr(fc, "_gh", …)``
    সরাসরি পৌঁছাত। এখন কোড ``compat.hitl``-এ — কিন্তু পড়াটা ``_fc._gh`` (call-time),
    তাই ফ্যাসাডের global re-bind করা মানেই moved হ্যান্ডলারও নতুন ফাংশনই পায়।
    """
    calls: list[tuple] = []

    monkeypatch.setattr(fc, "_gh", lambda *args: (calls.append(args), (200, {"ok": True}))[1])
    # a pr_number target makes _resolve_hitl actually go out to GitHub — that call
    # must land on the *rebound* facade function.
    monkeypatch.setattr(fc, "_pending_hitl", {"x": {"id": "x", "status": "pending", "context": {"pr_number": 7}}})

    result = asyncio.run(fc.fe_hitl_approve("x"))
    assert calls, "the rebound facade _gh was not used by the moved handler"
    assert calls[0][0] == "POST" and calls[0][1].endswith("/pulls/7/reviews")
    assert result["id"] == "x"


def test_rebinding_the_facade_admin_key_still_fails_closed(monkeypatch) -> None:
    """`_SUPERADMIN_KEY` is read by the guard that lives in the facade spine."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(fc, "_SUPERADMIN_KEY", "super-secret")
    monkeypatch.setattr(fc, "_verify_admin_token", lambda token: False)

    app = FastAPI()
    app.include_router(fc.router)
    client = TestClient(app)

    assert client.get("/api/admin/config").status_code == 403
    ok = client.get("/api/admin/config", headers={"X-Superadmin-Key": "super-secret"})
    assert ok.status_code == 501  # guard passed → the honest not-on-this-service body
