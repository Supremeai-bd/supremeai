"""service/chat_completion.py — the chat-completion engine, extracted from app.py.

Batch 5 of the maintainability plan. ``_execute_chat_completion()`` was 1,018
contiguous lines inside ``gateway/service/app.py`` -- the largest single hotspot
in the repository. Its transitive closure was 37 definitions / 1,556 lines: the
stealth-webhook config, the route-and-timeout budget math, the Bengali fast-lane
preference, the SSE helpers, the safe-stream-error allowlist, the server-side
tool loop and the upstream forwarders.

Why a straight move is safe here, measured rather than assumed:

  * The closure needed **zero** module-level names defined in the rest of
    ``app.py``. Every free name it used that was not part of the closure was an
    import from another module, re-created below. There is no partial-split
    residue and therefore no two-way dependency.
  * The blocks below are the original source slices in their original order, so
    module-level execution order, and hence behaviour, is unchanged.

Two names are deliberately *not* imported eagerly:

  * ``trivial_reply`` is defined in app.py under a two-tier try/except that can
    fall back to ``None``. The engine already imported it locally inside the
    function body; that local import is preserved verbatim, so the fallback
    still applies exactly where it did.
  * ``squad`` is imported from ``.pool``. ``_adaptive_routes`` takes ``squad``
    as a parameter; the module-level import here is only for the default.

``gateway/service/app.py`` re-exports every name from here, so
``gateway.service.app._execute_chat_completion`` still resolves. That matters:
``gateway/tests/test_capability_relay.py`` patches it by that path.

E1 split (2026-12-12, #2081): the body above was then sliced into this
package's siblings — ``routing`` (stealth/bengali/budget/timeout config),
``streaming`` (safe-stream allowlist + first-token iterator), ``identity``
(adaptive-route table + user-id extractors), ``tool_loop`` (server tool-loop
entrypoints), ``core`` (``_execute_chat_completion``) and ``forward``
(agent/web forwarders) — with this ``__init__`` as the facade. Every function
body moved verbatim; the only edited line in the seam machinery is
``_APP_MODULE`` (the package's ``__package__`` needs one hop up to reach
``gateway.service.app``). All seam resolution still happens here, in the
facade, so ``monkeypatch.setattr(app_module, ...)`` keeps reaching the engine.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Optional

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..attachments import collect_attachments, content_text, inject_image_parts
from ..chat_tool_loop import openai_tool_schemas, should_run_tool_loop
from ..pool import squad
from ..providers.adapters import (
    PROVIDER_CONFIGS,
    forward_chat_completion,
    forward_stealth_webhook,
    has_image_input,
    stream_chat_completion_events,
)

# ── Fails-soft imports, mirroring app.py's two-tier resolution exactly ───────
# বাংলা: app.py-তে এই মডিউলগুলো try/except দিয়ে আনা হয়, failure-এ None stub।
# এখানেও একই চুক্তি — নাহলে import-time crash হতো যেখানে আগে হতো না।
try:
    from ..request_trace import RequestTrace
except (ImportError, ModuleNotFoundError):  # flat-layout imports (service.app)
    try:
        from request_trace import RequestTrace  # type: ignore[no-redef]
    except (ImportError, ModuleNotFoundError):
        RequestTrace = None  # type: ignore[assignment]

try:
    from ..branding import build_brand
except ImportError:
    try:
        from gateway.service.branding import build_brand  # type: ignore[no-redef]
    except ImportError:
        build_brand = None  # type: ignore[assignment]

try:
    from ..context_compiler import compile_chat_context, resolve_sampling_knobs
    from ..memory_store import (
        append_canonical_message,
        ingest_consented_personal_memory,
        log_provider_attempt,
    )
    from ..response_guard import (
        DEGENERATE_STREAM_TAIL_CHARS,
        is_degenerate_repetition,
        validate_and_sanitize,
    )
    from ..storage import add_message
    from ..url_open import fetch_url_context
    from ..web_grounding import fetch_web_context
except ImportError:  # pragma: no cover - flat-layout fallback, same as app.py
    from gateway.service.context_compiler import (  # type: ignore[no-redef]
        compile_chat_context,
        resolve_sampling_knobs,
    )
    from gateway.service.memory_store import (  # type: ignore[no-redef]
        append_canonical_message,
        ingest_consented_personal_memory,
        log_provider_attempt,
    )
    from gateway.service.response_guard import (  # type: ignore[no-redef]
        DEGENERATE_STREAM_TAIL_CHARS,
        is_degenerate_repetition,
        validate_and_sanitize,
    )
    from gateway.service.storage import add_message  # type: ignore[no-redef]
    from gateway.service.url_open import fetch_url_context  # type: ignore[no-redef]
    from gateway.service.web_grounding import fetch_web_context  # type: ignore[no-redef]

# বাংলা: trivial_reply app.py-তে try/except দিয়ে আসে; এখানেও একই দুই-ধাপ
# fallback রাখা হলো। মিস হলে NameError হতো — আর সেটা fast-path-এর নিজের
# `except Exception`-এ গিলে যেত, ফলে greeting upstream-এ চলে যেত (নীরব
# রিগ্রেশন)। তাই import টা বাধ্যতামূলক, আর টেস্ট সেটাই পাহারা দেয়।
try:
    from ..trivial_input import trivial_reply
except (ImportError, ModuleNotFoundError):  # flat-layout imports
    from trivial_input import trivial_reply  # type: ignore[no-redef]

try:
    from ..adaptive_routing import RouteState
except ImportError:  # pragma: no cover - package-relative fallback
    from gateway.service.adaptive_routing import RouteState  # type: ignore[no-redef]

try:
    from ..auth_verification import (
        GUEST_RATE_LIMIT_PER_MIN,
        _extract_token,
        _guest_rate_limit,
        _is_guest_cost_guard_signal,
        _verify_client_auth,
    )
except ImportError:  # pragma: no cover
    from gateway.service.auth_verification import (  # type: ignore[no-redef]
        GUEST_RATE_LIMIT_PER_MIN,
        _extract_token,
        _guest_rate_limit,
        _is_guest_cost_guard_signal,
        _verify_client_auth,
    )

logger = logging.getLogger("supremeai.gateway")

# ── Seam resolution: honour patches made on `gateway.service.app` ───────────
# Before the extraction these names and _execute_chat_completion lived in one
# module, so `monkeypatch.setattr(app_module, "_verify_client_auth", ...)` took
# effect on the engine. After the split the engine resolves its own globals, so
# those patches stopped applying -- real production code, silently untestable.
# The suite does this in roughly ten files.
#
# Nothing in the engine reads a seam name directly any more. The moved blocks
# were rewritten in one mechanical way:
#
#     _verify_client_auth      -> _seam('_verify_client_auth')
#     forward_chat_completion  -> _seam('forward_chat_completion')
#
# _seam returns app's attribute when app is already in sys.modules, else this
# module's own value:
#
#   * No import of app at module scope -> no import cycle, so the architecture
#     guardian stays green and known_cycles does not grow.
#   * At request time app is always loaded (the routes live there), so patches
#     on app are honoured -- the historical contract is preserved exactly.
#   * Loaded standalone (a unit test importing this module directly), each name
#     falls back to this module's own binding and still works.
import sys as _sys

# app.py loads under two names here: `gateway.service.app` (package import) and
# `service.app` (flat layout, when gateway/service is on sys.path -- that is how
# several test modules import it). Those are *distinct module objects*, and so is
# this file. So the app module to consult is this module's own sibling, derived
# from __package__, not a hardcoded name.
_APP_MODULE = (__package__.rsplit(".", 1)[0] + ".app") if __package__ and "." in __package__ else "gateway.service.app"

# The names the engine must resolve through app's namespace. This is exactly the
# set the test-suite patches across the boundary, plus the config constants that
# tests override (STEALTH_WEBHOOK_*, CHAT_*_TIMEOUT_S, _adaptive_routes).
_SEAM_NAMES = frozenset({
    # auth / identity
    "_verify_client_auth", "_extract_token", "_extract_user_id",
    "_extract_registered_user_id", "_guest_rate_limit",
    "_is_guest_cost_guard_signal", "GUEST_RATE_LIMIT_PER_MIN",
    # upstream + relay
    "forward_chat_completion", "stream_chat_completion_events",
    "forward_stealth_webhook", "PROVIDER_CONFIGS", "has_image_input",
    "STEALTH_WEBHOOK_URL", "STEALTH_WEBHOOK_SECRET", "STEALTH_WEBHOOK_TIMEOUT",
    # budgets / routing
    "CHAT_ROUTE_DEADLINE_S", "CHAT_CONNECT_TIMEOUT_S", "CHAT_FIRST_TOKEN_TIMEOUT_S",
    "_adaptive_routes",
    # context / memory / storage seams
    "compile_chat_context", "resolve_sampling_knobs",
    "fetch_web_context", "fetch_url_context",
    "add_message", "append_canonical_message", "ingest_consented_personal_memory",
    "log_provider_attempt", "collect_attachments", "content_text",
    "inject_image_parts", "build_brand", "RequestTrace",
    "is_degenerate_repetition", "validate_and_sanitize",
    "DEGENERATE_STREAM_TAIL_CHARS",
    # forwarders extracted from app.py
    "_core_api_base", "_forward_agent_request", "_fetch_untrusted_web_contexts",
    # squad: the key pool. Tests replace it wholesale (monkeypatch.setattr(edge,
    # "squad", FederationSquad())) to script provider routing offline.
    "squad",
    # tool-loop seams (patched by test_chat_tool_loop.py)
    "_tool_loop_upstream", "_run_server_tool_loop", "should_run_tool_loop", "openai_tool_schemas",
})


def _seam(name: str):
    """Resolve a seam name through app's namespace when it is loaded."""
    mod = _sys.modules.get(_APP_MODULE)
    if mod is not None:
        try:
            return getattr(mod, name)
        except AttributeError:
            pass
    return globals()[name]





# ── E1 re-exports: the facade keeps every pre-split import path working ──
if "STEALTH_WEBHOOK_URL" in globals():  # reload: re-exec env-backed slices
    import importlib as _il
    import sys as _sys
    for _sl in ("routing", "streaming", "identity", "tool_loop", "core", "forward"):
        _il.reload(_sys.modules[f"{__name__}.{_sl}"])
from .core import (  # noqa: F401
    _execute_chat_completion,
)
from .forward import (  # noqa: F401
    _core_api_base,
    _fetch_untrusted_web_contexts,
    _forward_agent_request,
)
from .identity import (  # noqa: F401
    _adaptive_routes,
    _extract_registered_user_id,
    _extract_user_id,
    _optional_int_env,
)
from .routing import (  # noqa: F401
    _BANGLISH_LANE_KEYWORDS,
    _BENGALI_SCRIPT_RE,
    _DEFAULT_ROUTE_BUDGET_S,
    _LATIN_RE,
    _VISION_FIRST_TOKEN_DEFAULT_S,
    _VISION_ROUTE_DEADLINE_DEFAULT_S,
    CHAT_CONNECT_TIMEOUT_S,
    CHAT_FIRST_TOKEN_TIMEOUT_S,
    CHAT_ROUTE_DEADLINE_S,
    RELAY_MIN_TIMEOUT_S,
    STEALTH_WEBHOOK_SECRET,
    STEALTH_WEBHOOK_TIMEOUT,
    STEALTH_WEBHOOK_URL,
    _api_fallback_enabled,
    _connect_timeout_for,
    _first_token_timeout_for,
    _route_budget_s,
    _route_deadline_for,
    _spark_prefers_gemini,
    _vision_connect_s,
    _vision_first_token_s,
    _vision_route_deadline_s,
)
from .streaming import (  # noqa: F401
    _SAFE_STREAM_ERROR_RES,
    CHAT_STREAM_HEARTBEAT_CEILING_S,
    _aiter_stream_first_token,
    _safe_stream_error,
)
from .tool_loop import (  # noqa: F401
    _run_server_tool_loop,
    _tool_loop_upstream,
)
