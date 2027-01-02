"""Edge /v1 parity guard (Supremeai-bd/supremeai#3309, public mirror #1513).

Root-cause class: Cloudflare Pages SPA fallback silently answered every
``/v1/*`` contract route that had no explicit Pages Function with
HTTP 200 + ``text/html`` index.html — while every gateway-level guard
stayed green. The public OpenAI-SDK surface (``base_url .../v1``) then
broke at the edge, not in CI (the #1471/#1473 false-healthy failure
class, edge layer). This offline guard pins the edge inventory so the
sans-``/api`` core-contract surface can never regress to an SPA shell:

  * GET  /v1/models           -> functions/v1/models.ts           (explicit, relay-based)
  * POST /v1/chat/completions -> functions/v1/chat/completions.ts (explicit)
  * everything else under /v1 -> functions/v1/[[path]].ts         (catch-all proxy)

The sibling guard ``tests/ci/test_public_mirror_route_parity.py`` pins
the *full* mirror inventory; this guard pins the *contract meaning* of
the /v1 slice and cross-checks that the parity contract consciously
lists it. Two independent guards, one truth.

বাংলা সারসংক্ষেপ: sans-/api কোর-কনট্র্যাক্ট পৃষ্ঠ ↔ এজ ফাংশন ইনভেন্টরি পিন —
ভবিষ্যতে নতুন /v1/* রুট যোগ হলেও SPA-শেল-ফলব্যাক আর ফিরতে পারবে না;
route-parity কনট্র্যাক্টে /v1 পিন থাকাও এখানে যাচাই করা হয়।

Offline; pathlib only; house guard style.
"""
from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
V1_DIR = REPO_ROOT / "public-mirror" / "functions" / "v1"
PARITY_CONTRACT = REPO_ROOT / "tests" / "ci" / "test_public_mirror_route_parity.py"

# sans-/api core-contract routes (apps/gateway/tests/test_dual_app_core_contract.py
# CORE_CONTRACT_ROUTES, minus the gateway-internal /health & /healthz probes) and the
# explicit edge function that must serve each one.
CORE_CONTRACT_SANS_API: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("GET", "/v1/models", "models.ts"),
        ("POST", "/v1/chat/completions", "chat/completions.ts"),
    }
)

RELAY_MARKERS = ("relayPagesToEdgeGateway", "onRequestViaEdgeGateway", "fetchImpl(", "fetch(")


def test_sans_api_core_contract_has_explicit_edge_functions() -> None:
    """Every sans-/api core-contract route must have an explicit Pages Function file."""
    missing = sorted(
        f"{method} {path} -> {V1_DIR / rel}"
        for method, path, rel in CORE_CONTRACT_SANS_API
        if not (V1_DIR / rel).is_file()
    )
    assert not missing, f"edge /v1 inventory lost explicit functions: {missing}"


def test_v1_catch_all_proxy_exists() -> None:
    """The permanent SPA-fallback plug functions/v1/[[path]].ts must exist."""
    catch_all = V1_DIR / "[[path]].ts"
    assert catch_all.is_file(), (
        "functions/v1/[[path]].ts catch-all is missing: every future /v1/* route "
        "without an explicit function would regress to the SPA HTML shell (#3309)"
    )


def test_v1_functions_relay_upstream_not_render() -> None:
    """All /v1 edge functions forward upstream; none tries to render content itself."""
    offenders = []
    for ts_file in sorted(V1_DIR.rglob("*.ts")):
        if ts_file.name.endswith(".test.ts"):
            continue
        text = ts_file.read_text(encoding="utf-8")
        rel = ts_file.relative_to(REPO_ROOT).as_posix()
        if not any(marker in text for marker in RELAY_MARKERS):
            offenders.append(f"{rel}: no upstream relay call found")
    assert not offenders, f"/v1 edge functions that do not forward upstream: {offenders}"


def test_v1_catch_all_never_serves_spa_shell() -> None:
    """The catch-all must not import or serve the SPA index.html fallback."""
    catch_all = V1_DIR / "[[path]].ts"
    text = catch_all.read_text(encoding="utf-8")
    assert "index.html" not in text, "v1 catch-all must never serve the SPA shell"
    assert any(marker in text for marker in RELAY_MARKERS), "v1 catch-all must forward upstream"


def test_v1_explicit_models_function_uses_openai_error_envelope() -> None:
    """models.ts rejections speak the OpenAI error envelope (SDK parity), not bare strings."""
    models = (V1_DIR / "models.ts").read_text(encoding="utf-8")
    for needle in ("authentication_error", "invalid_request_error", "missing_api_key"):
        assert needle in models, f"models.ts lost OpenAI error envelope marker: {needle}"


def test_public_mirror_parity_contract_covers_v1_surface() -> None:
    """The pinned route-parity contract consciously lists the /v1 edge surface."""
    contract = PARITY_CONTRACT.read_text(encoding="utf-8")
    for rel in ("v1/[[path]].ts", "v1/models.ts", "v1/chat/completions.ts"):
        assert f'"{rel}"' in contract, f"route-parity contract lost route pin for {rel}"
    for rel in (
        "v1/[[path]].test.ts",
        "v1/models.test.ts",
        "v1/chat/completions.test.ts",
    ):
        assert f'"{rel}"' in contract, f"route-parity contract lost test pin for {rel}"
    for rel in ("v1/[[path]].ts", "v1/models.ts"):
        partition_block = contract.split("PINNED_STANDALONE_ROUTES", 1)[1]
        assert f'"{rel}"' in partition_block, (
            f"route-parity contract lost standalone-partition pin for {rel}"
        )
