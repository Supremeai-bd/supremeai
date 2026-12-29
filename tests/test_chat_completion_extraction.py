"""Pin the Batch 5 extraction: the engine moved, the contracts did not.

``_execute_chat_completion`` was 1,018 contiguous lines in
``gateway/service/app.py``. Batch 5 moved it plus its 36-definition transitive
closure (1,556 lines) into ``gateway/service/chat_completion.py``.

The dangerous part of a move like this is not the code -- it is the *seams*.
Before the split, engine and app were one namespace, so
``monkeypatch.setattr(app_module, "_verify_client_auth", ...)`` changed what the
engine called. After a naive split the engine resolves its own globals and every
such patch silently stops applying: production code that the suite believes it
is testing but is not. That is exactly what happened on the first attempt here
-- three tool-loop tests and the whole trivial-fast-path suite went green-to-red
because their patches stopped landing, and one of them (``trivial_reply``) was
swallowed by a blanket ``except Exception`` and turned a 200 into a 503.

These tests fail if that silence can return.

E1 split (2026-12-12, #2081): the engine file became the
``gateway/service/chat_completion/`` package — facade ``__init__`` plus
``routing``/``streaming``/``identity``/``tool_loop``/``core``/``forward``
slices and three in-body import shims. The assertions below were extended to
cover the package layout; every moved function body stayed byte-identical.
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
APP = REPO_ROOT / "apps" / "gateway" / "service" / "app.py"
ENGINE = REPO_ROOT / "apps" / "gateway" / "service" / "chat_completion"  # E1: now a package (#2081)


@pytest.fixture(scope="module")
def engine():
    return importlib.import_module("gateway.service.chat_completion")


@pytest.fixture(scope="module")
def app_module():
    return importlib.import_module("gateway.service.app")


def test_app_shrank_and_the_engine_lives_elsewhere():
    app_lines = len(APP.read_text(encoding="utf-8").splitlines())
    assert app_lines < 3600, (
        f"app.py is back to {app_lines} lines; the completion engine belongs in "
        "gateway/service/chat_completion.py"
    )
    assert ENGINE.exists(), "the extracted engine module is gone"


def test_engine_is_still_a_hotspot_not_a_free_pass():
    """Budgeted from day one: the move must not create an unbudgeted monolith."""
    from importlib import util as _util

    sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))
    spec = _util.spec_from_file_location(
        "line_budget_guard_probe", REPO_ROOT / "ops" / "ci" / "line_budget_guard.py"
    )
    mod = _util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # E1 (#2081): the engine became the gateway/service/chat_completion/ package;
    # the flat-file budget entry died and was hard-cut (Rule 12). The engine's
    # real hotspot is now the package core slice, budgeted shrink-only at 1118 —
    # pin THAT, not the dead flat path, or the ratchet is unenforceable.
    assert "apps/gateway/service/chat_completion/core.py" in mod.BUDGETS, (
        "the extracted engine has no line budget; it can grow back unimpeded"
    )


def test_app_reexports_every_public_engine_name(engine, app_module):
    """`gateway.service.app.X` must keep resolving -- tests patch these paths."""
    for name in (
        "_execute_chat_completion",
        "_run_server_tool_loop",
        "_tool_loop_upstream",
        "_safe_stream_error",
        "_adaptive_routes",
        "_route_deadline_for",
    ):
        assert hasattr(engine, name), f"{name} vanished from the engine module"
        assert hasattr(app_module, name), (
            f"{name} is not re-exported from app; `gateway.service.app.{name}` "
            "no longer resolves and any test patching it deceives itself"
        )


@pytest.mark.parametrize(
    "seam",
    [
        "_verify_client_auth",
        "_extract_token",
        "_extract_user_id",
        "forward_chat_completion",
        "stream_chat_completion_events",
        "forward_stealth_webhook",
        "compile_chat_context",
        "add_message",
        "append_canonical_message",
        "squad",
        "_tool_loop_upstream",
        "_run_server_tool_loop",
    ],
)
def test_patching_app_reaches_the_engine(engine, app_module, seam):
    """The whole point of the seam shim: a patch on app changes engine call.

    This is the regression that a naive extraction introduces silently.
    """
    original = getattr(app_module, seam)
    sentinel = object()
    try:
        setattr(app_module, seam, sentinel)
        assert engine._seam(seam) is sentinel, (
            f"patching gateway.service.app.{seam} does not reach the engine; "
            "tests that patch it are not testing what they think"
        )
    finally:
        setattr(app_module, seam, original)


def test_seam_falls_back_to_its_own_binding(engine):
    """Loaded without app in sys.modules, _seam must still resolve."""
    saved = sys.modules.pop("gateway.service.app", None)
    try:
        assert engine._seam("_verify_client_auth") is engine._verify_client_auth
    finally:
        if saved is not None:
            sys.modules["gateway.service.app"] = saved


def test_engine_never_imports_app_at_module_scope():
    """A module-scope import of app would be an import cycle.

    The engine resolves seams lazily through sys.modules instead, so the
    architecture guardian must see no new cycle. E1 (#2081): the engine is
    now a package — every module in it is scanned, not just one file.
    """
    offenders = []
    for py in sorted(ENGINE.glob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in tree.body:  # module scope only
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod.endswith(".app") or mod == "service.app":
                    offenders.append(f"{py.name}: {mod}")
            elif isinstance(node, ast.Import):
                offenders.extend(
                    f"{py.name}: {a.name}" for a in node.names if a.name.endswith(".app")
                )
    assert not offenders, f"module-scope import of app creates a cycle: {offenders}"


def test_e1_package_layout_and_facade_surface(engine):
    """E1 (#2081): chat_completion is a package whose facade re-exports it all.

    The slices hold the moved bodies; the facade must still expose the seam
    machinery, the env-backed constants and every moved name, and its
    ``_APP_MODULE`` must resolve one package level up to ``gateway.service.app``.
    """
    expected = {
        "__init__.py",
        "routing.py",
        "streaming.py",
        "identity.py",
        "tool_loop.py",
        "core.py",
        "forward.py",
        # in-body ``from .X import ...`` shims (bodies stayed byte-identical)
        "route_arbiter.py",
        "auth_identity.py",
        "source_discovery_chat.py",
    }
    present = {p.name for p in ENGINE.glob("*.py")}
    assert expected <= present, f"package slices missing: {sorted(expected - present)}"
    assert engine.__package__ == "gateway.service.chat_completion"
    assert engine._APP_MODULE == "gateway.service.app", (
        "facade _APP_MODULE must keep pointing at gateway.service.app"
    )
    # app's re-export list is the surface every patch-style test depends on
    import importlib

    app_module = importlib.import_module("gateway.service.app")
    for name in (
        "_execute_chat_completion",
        "_run_server_tool_loop",
        "_tool_loop_upstream",
        "_extract_user_id",
        "_forward_agent_request",
        "STEALTH_WEBHOOK_URL",
        "CHAT_ROUTE_DEADLINE_S",
    ):
        e_val = getattr(engine, name, None)
        a_val = getattr(app_module, name, None)
        assert e_val is not None and a_val is not None, (
            f"{name} diverged between facade and app re-export"
        )
        if callable(e_val) and callable(a_val):
            # `is` is too strong: an earlier test may have reloaded the package
            # (reply-path guard does), which recompiles bodies while app keeps
            # its earlier binding — pre-split reload behaved the same way.
            # Same qualname + same bytecode = same function by contract.
            assert (
                getattr(e_val, "__qualname__", None)
                == getattr(a_val, "__qualname__", None)
                and getattr(getattr(e_val, "__code__", None), "co_code", None)
                == getattr(getattr(a_val, "__code__", None), "co_code", None)
            ), f"{name} diverged between facade and app re-export"
        else:
            assert type(e_val) is type(a_val), (
                f"{name} type diverged between facade and app re-export"
            )


def test_every_seam_name_actually_exists():
    """A typo in _SEAM_NAMES must fail here, not at request time."""
    sys.path.insert(0, str(REPO_ROOT))
    engine = importlib.import_module("gateway.service.chat_completion")
    missing = [n for n in engine._SEAM_NAMES if not hasattr(engine, n)]
    assert not missing, f"_SEAM_NAMES lists names the engine does not define: {missing}"
