"""#2369 → #1543 remainder — public-mirror route scope verification + parity contract.

Static (text-level) inventory: never imports route modules, because
``public-mirror/src/**`` is INTENTIONALLY excluded from the mirror scope
(ops/ops/public_mirror_sync.py MIRROR_SCOPE — adding it changes the
cross-repo contract, owner decision).  Nearly every route chain reaches a
``src/`` import (via ``_lib/edgeHelpers.ts``, ``_lib/edge/http.ts`` or
``_lib/honoAdapter.ts`` → ``src/api/app``), so inside this monorepo those
chains cannot resolve — they run in the public repo where ``src/`` exists.
Here we pin the SCOPE itself so any route/test added, removed, re-chained or
de-blocked must consciously update this contract:

1. route-file inventory (Pages Functions filesystem → URL surface);
2. test-file inventory under functions/;
3. every route file exports ``onRequest`` (function / const / re-export) —
   the fallback contract a Pages route must satisfy to serve at all;
4. migration-chain partition (hono / relay / edge-gateway / standalone);
5. mirror-blocked vs runnable test partition (honest reason: src/ gap),
   with runnable tests proven to resolve their full static import closure.
"""

from __future__ import annotations

import re
from pathlib import Path

FUNCTIONS_ROOT = Path(__file__).resolve().parents[2] / "public-mirror" / "functions"

PINNED_ROUTE_FILES = [
    "_middleware.ts",
    "api/[[path]].ts",
    "api/admin/[[path]].ts",
    "api/admin/agent-rules/[[path]].ts",
    "api/admin/control-plane/[[path]].ts",
    "api/agent/execute.ts",
    "api/api-keys/[[path]].ts",
    "api/auth/captcha-config.ts",
    "api/auth/passkey/[[path]].ts",
    "api/auth/totp/[[path]].ts",
    "api/auth/verify-2fa.ts",
    "api/avatar/analyze-face.ts",
    "api/chat.ts",
    "api/chat/title.ts",
    "api/feedback.ts",
    "api/git/oauth/[[path]].ts",
    "api/health.ts",
    "api/i18n/[[path]].ts",
    "api/intent/analyze.ts",
    "api/internal/alerts.ts",
    "api/llm-gateway/latency.ts",
    "api/mcp-tower/[[path]].ts",
    "api/mcp/memory/[[path]].ts",
    "api/media/[[path]].ts",
    "api/media/screenshots.ts",
    "api/models.ts",
    "api/packages.ts",
    "api/platform/config.ts",
    "api/pool/[[path]].ts",
    "api/releases/latest.ts",
    "api/research/[[path]].ts",
    "api/research/deep.ts",
    "api/share/[[path]].ts",
    "api/share/artifact.ts",
    "api/telemetry/client-error.ts",
    "api/transcribe.ts",
    "api/tts.ts",
    "api/tts/edge.ts",
    "api/user/mcp-sync/[[path]].ts",
    "api/user/memories/[[path]].ts",
    "api/user/team/[[path]].ts",
    "api/v1/sync/state.ts",
    "api/v1/sync/stream.ts",
    "api/workspace/browser-live/[[path]].ts",
    "api/workspace/browser-proxy.ts",
    "api/workspace/browser-schedules.ts",
    "api/workspace/browser-token.ts",
    "api/workspace/browser-vault.ts",
    "api/workspace/gmail-session.ts",
    "api/workspace/home-relay.ts",
    "api/workspace/project-run.ts",
    "api/workspace/terminal.ts",
    "v1/chat/completions.ts",
    "v1/models.ts",
    # বাংলা মন্তব্য (#3309): /v1 স্থায়ী ক্যাচ-অল প্রক্সি — sans-/api চুক্তি-গর্তের রুট-কজ প্লাগ
    "v1/[[path]].ts",
]

PINNED_TEST_FILES = [
    "_lib/edge/networkPolicyParity.test.ts",
    "_lib/edgeHelpers.test.ts",
    "_lib/githubPullActions.test.ts",
    "_lib/honoAdapter.test.ts",
    "_lib/liveBrowserProtocol.test.ts",
    "_lib/loginSessionStamp.test.ts",
    "_lib/seamContract.test.ts",
    "_lib/turnstile.test.ts",
    "api/[[path]].test.ts",
    "api/admin.test.ts",
    "api/admin/adminAudit.test.ts",
    "api/admin/adminRealData.test.ts",
    "api/admin/agent-rules/[[path]].test.ts",
    "api/admin/control-plane/[[path]].test.ts",
    "api/admin/providerVault.test.ts",
    "api/agent/execute.test.ts",
    "api/auth.test.ts",
    "api/chat.test.ts",
    "api/geminiModelDefaults.test.ts",
    "api/mcp-tower.test.ts",
    "api/pool.test.ts",
    "api/research/deep.test.ts",
    "api/user/memories/userMemories.test.ts",
    "api/user/team/userTeam.test.ts",
    "api/v1/sync/sync.test.ts",
    "api/workspace/browser-live/[[path]].test.ts",
    "api/workspace/browser-proxy.test.ts",
    "api/workspace/browser-schedules.test.ts",
    "api/workspace/browser-token.test.ts",
    "api/workspace/project-run.test.ts",
    "api/workspace/terminal.test.ts",
    "v1/chat/completions.test.ts",
    # বাংলা মন্তব্য (#3309): নতুন /v1 পৃষ্ঠের vitest ব্যাটারি — ক্যাচ-অল + merge-কৃত models চুক্তি-লক
    "v1/[[path]].test.ts",
    "v1/models.test.ts",
]

PINNED_HONO_ROUTES = [
    "api/auth/captcha-config.ts",
    "api/auth/passkey/[[path]].ts",
    "api/avatar/analyze-face.ts",
    "api/chat.ts",
    "api/chat/title.ts",
    "api/feedback.ts",
    "api/git/oauth/[[path]].ts",
    "api/health.ts",
    "api/i18n/[[path]].ts",
    "api/intent/analyze.ts",
    "api/internal/alerts.ts",
    "api/llm-gateway/latency.ts",
    "api/mcp/memory/[[path]].ts",
    "api/media/[[path]].ts",
    "api/media/screenshots.ts",
    "api/models.ts",
    "api/packages.ts",
    "api/platform/config.ts",
    "api/releases/latest.ts",
    "api/research/[[path]].ts",
    "api/research/deep.ts",
    "api/share/[[path]].ts",
    "api/share/artifact.ts",
    "api/telemetry/client-error.ts",
    "api/transcribe.ts",
    "api/tts.ts",
    "api/tts/edge.ts",
    "api/user/mcp-sync/[[path]].ts",
    "api/v1/sync/state.ts",
    "api/v1/sync/stream.ts",
    "api/workspace/browser-live/[[path]].ts",
    "api/workspace/browser-proxy.ts",
    "api/workspace/browser-schedules.ts",
    "api/workspace/browser-vault.ts",
    "api/workspace/gmail-session.ts",
    "api/workspace/home-relay.ts",
    "api/workspace/project-run.ts",
    "api/workspace/terminal.ts",
]

PINNED_RELAY_ROUTES = [
    "api/admin/[[path]].ts",
    "api/admin/control-plane/[[path]].ts",
    "api/agent/execute.ts",
    "api/mcp-tower/[[path]].ts",
    "api/user/memories/[[path]].ts",
    "api/user/team/[[path]].ts",
]

PINNED_EDGE_GATEWAY_ROUTES = [
    "api/api-keys/[[path]].ts",
    "api/auth/totp/[[path]].ts",
    "api/auth/verify-2fa.ts",
    "api/pool/[[path]].ts",
]

PINNED_STANDALONE_ROUTES = [
    "_middleware.ts",
    "api/[[path]].ts",
    "api/admin/agent-rules/[[path]].ts",
    "api/workspace/browser-token.ts",
    "v1/chat/completions.ts",
    "v1/models.ts",
    # বাংলা মন্তব্য (#3309): ক্যাচ-অল কাস্টম standalone চুক্তি — hono/relay/gateway মার্কার বহির্ভূত
    "v1/[[path]].ts",
]

PINNED_MIRROR_BLOCKED_TESTS = [
    "_lib/honoAdapter.test.ts",
    "api/chat.test.ts",
    "api/geminiModelDefaults.test.ts",
    "api/research/deep.test.ts",
    "api/v1/sync/sync.test.ts",
    "api/workspace/browser-live/[[path]].test.ts",
    "api/workspace/browser-proxy.test.ts",
    "api/workspace/browser-schedules.test.ts",
    "api/workspace/project-run.test.ts",
    "api/workspace/terminal.test.ts",
]

PINNED_RUNNABLE_TESTS = [
    "_lib/edge/networkPolicyParity.test.ts",
    "_lib/edgeHelpers.test.ts",
    "_lib/githubPullActions.test.ts",
    "_lib/liveBrowserProtocol.test.ts",
    "_lib/loginSessionStamp.test.ts",
    "_lib/seamContract.test.ts",
    "_lib/turnstile.test.ts",
    "api/[[path]].test.ts",
    "api/admin.test.ts",
    "api/admin/adminAudit.test.ts",
    "api/admin/adminRealData.test.ts",
    "api/admin/agent-rules/[[path]].test.ts",
    "api/admin/control-plane/[[path]].test.ts",
    "api/admin/providerVault.test.ts",
    "api/agent/execute.test.ts",
    "api/auth.test.ts",
    "api/mcp-tower.test.ts",
    "api/pool.test.ts",
    "api/user/memories/userMemories.test.ts",
    "api/user/team/userTeam.test.ts",
    "api/workspace/browser-token.test.ts",
    "v1/chat/completions.test.ts",
    # বাংলা মন্তব্য (#3309): নতুন v1 টেস্টের import closure monorepo-তে রেজলভ করে
    "v1/[[path]].test.ts",
    "v1/models.test.ts",
]

ONREQUEST_RX = re.compile(
    r"\bexport\s+(?:async\s+)?function\s+onRequest\w*\b"
    r"|\bexport\s+const\s+onRequest\w*\b"
    r"|\bexport\s*\{[^}]*\bonRequest\w*\b"
)
IMPORT_RX = re.compile(r"""from\s+['"](\.[^'"]+)['"]""")


def _rel(path: Path) -> str:
    return path.relative_to(FUNCTIONS_ROOT).as_posix()


def _walk() -> list[str]:
    return sorted(
        _rel(p) for p in FUNCTIONS_ROOT.rglob("*.ts") if p.is_file()
    )


def _resolve_spec(from_file: Path, spec: str) -> Path:
    base = (from_file.parent / spec).resolve()
    for candidate in (base, base.with_suffix(".ts"), base.with_suffix(".tsx"), base / "index.ts"):
        if candidate.is_file():
            return candidate
    return base


def _find_unresolved(target: Path, seen: set[Path] | None = None, depth: int = 0) -> Path | None:
    seen = seen if seen is not None else set()
    if depth > 8 or target in seen:
        return None
    seen.add(target)
    if not target.is_file():
        return target
    text = target.read_text(encoding="utf-8", errors="ignore")
    for spec in IMPORT_RX.findall(text):
        resolved = _resolve_spec(target, spec)
        if not resolved.is_file():
            return resolved
        hit = _find_unresolved(resolved, seen, depth + 1)
        if hit is not None:
            return hit
    return None


def _route_files() -> list[str]:
    return [p for p in _walk() if not p.endswith(".test.ts") and "_lib" not in p.split("/")]


def _test_files() -> list[str]:
    return [p for p in _walk() if p.endswith(".test.ts")]


def test_route_file_inventory_matches_pinned_scope():
    assert sorted(_route_files()) == sorted(PINNED_ROUTE_FILES)


def test_test_file_inventory_matches_pinned_scope():
    assert sorted(_test_files()) == sorted(PINNED_TEST_FILES)


def test_every_route_file_exports_onrequest():
    """Fallback contract: a Pages route without onRequest serves nothing."""
    offenders = [
        rel
        for rel in _route_files()
        if not ONREQUEST_RX.search(
            (FUNCTIONS_ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        )
    ]
    assert offenders == []


def test_migration_chain_partition_matches_pins():
    hono, relay, gw, standalone = [], [], [], []
    for rel in _route_files():
        text = (FUNCTIONS_ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        if "onRequestViaHono" in text or "honoAdapter" in text:
            hono.append(rel)
        elif "PagesRelay" in text:
            relay.append(rel)
        elif "onRequestViaEdgeGateway" in text:
            gw.append(rel)
        else:
            standalone.append(rel)
    assert sorted(hono) == sorted(PINNED_HONO_ROUTES)
    assert sorted(relay) == sorted(PINNED_RELAY_ROUTES)
    assert sorted(gw) == sorted(PINNED_EDGE_GATEWAY_ROUTES)
    assert sorted(standalone) == sorted(PINNED_STANDALONE_ROUTES)


def test_mirror_blocked_vsRunnable_partition_matches_pins():
    blocked, runnable = [], []
    for rel in _test_files():
        unresolved = _find_unresolved(FUNCTIONS_ROOT / rel)
        (blocked if unresolved is not None else runnable).append(rel)
    assert sorted(blocked) == sorted(PINNED_MIRROR_BLOCKED_TESTS)
    assert sorted(runnable) == sorted(PINNED_RUNNABLE_TESTS)


def test_runnable_tests_resolve_full_static_import_closure():
    broken = [
        rel
        for rel in PINNED_RUNNABLE_TESTS
        if _find_unresolved(FUNCTIONS_ROOT / rel) is not None
    ]
    assert broken == []


def test_blocked_tests_are_blocked_by_missing_path_not_logic_bug():
    not_blocked = [
        rel
        for rel in PINNED_MIRROR_BLOCKED_TESTS
        if _find_unresolved(FUNCTIONS_ROOT / rel) is None
    ]
    assert not_blocked == []


# বাংলা মন্তব্য (#3309): sans-/api OpenAI-প্যারিটি `/v1/*` প্রক্সি-পৃষ্ঠ — প্রতিটি ফাইল যে গেটওয়ে
# পাথে ফরওয়ার্ড করে সেই চুক্তি-পাথ নিজের উৎসে ঘোষণা করতে বাধ্য (HTML-shell ফলব্যাক আর ফিরে
# আসতে না পারে)। নতুন v1-প্রক্সি যোগ করতে হলে এই তালিকা + PINNED_ROUTE_FILES +
# PINNED_STANDALONE_ROUTES — তিনটি সচেতন-পিন একসাথে আপডেট করতে হবে।
PINNED_V1_PROXY_ROUTES = [
    "v1/chat/completions.ts",
    "v1/models.ts",
]


def test_v1_proxy_surface_declares_gateway_contract_path():
    # বাংলা: তালিকার প্রতিটি ফাইল route-inventory পিনেও থাকতে হবে (পিন-তালিকা বিচ্যুতি আটকাওয়া)
    assert set(PINNED_V1_PROXY_ROUTES) <= set(PINNED_ROUTE_FILES)
    offenders = []
    for rel in PINNED_V1_PROXY_ROUTES:
        text = (FUNCTIONS_ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        contract_path = "/v1/" + rel.removeprefix("v1/").removesuffix(".ts")
        if contract_path not in text:
            offenders.append(rel)
    assert offenders == []
