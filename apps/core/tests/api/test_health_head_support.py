"""অডিট 2026-12-31 (#3149) — health endpoint-গুলোর HEAD সাপোর্ট চুক্তি।

বাংলা: প্রোডাকশন-মনিটরিং (UptimeRobot HTTP monitor) HEAD প্রোব ব্যবহার করে।
FastAPI-র ``@router.get`` শুধু GET-ই ম্যাচ করে — HEAD পাঠালে 405 Method Not
Allowed — ফলে সুস্থ সার্ভিসও মনিটরে "down" দেখাত (লাইভ-প্রমাণ 2026-12-31: একই
৭ সেকেন্ডে ৬টি মনিটর 405-এ পড়েছিল, অথচ GET 200)। এই টেস্ট প্রতিটি অ্যাপের
ক্যানোনিক্যাল হেলথ-সারফেসে GET+HEAD জোড়া পিন করে, যাতে নতুন রুট যোগ হলে
HEAD সঙ্গী ছাড়া মার্জ-ই হতে না পারে।

কেন সোর্স-স্তরের চুক্তি: এই টেস্ট কোনো DB/Redis/বাহ্যিক ডিপেন্ডেন্সি ছাড়াই
hermetic — শুধু রুট-ডেকোরেটর ঘোষণা AST-স্তরে যাচাই করে।
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]

# (file, route-paths that must exist with BOTH GET and HEAD)
# বাংলা: প্রতিটি এন্ট্রি = (সোর্স ফাইল, [GET+HEAD দুটোই লাগবে এমন পথ])
HEALTH_SURFACE: list[tuple[str, list[str]]] = [
    # গেটওয়ে (api-blue/green) — UptimeRobot মনিটর /healthz, /readyz দেখে
    ("apps/gateway/service/app.py", ["/health", "/healthz", "/readyz", "/release"]),
    # ওয়ার্কার (blue/green) — মনিটর /health দেখে; Dockerfile HEALTHCHECK /health/live
    ("apps/core/execution/worker_service.py", [
        "/health", "/health/live", "/health/ready", "/health/degraded", "/release",
    ]),
    # ফুল কোর অ্যাপ — app_builder /health ও /api/v1/health প্রিফিক্সে mount করে
    ("apps/core/api/routes/health_routes.py", ["", "/full", "/aggregated", "/ready", "/live", "/release"]),
    # লাইভ ব্রাউজার নোড — মনিটর /health দেখে
    ("apps/browser/server.py", ["/health"]),
]


def _route_methods(source: str, app_var: str) -> dict[str, set[str]]:
    """AST থেকে `<app_var>.<method>("<path>")` ডেকোরেটরের পথ→সেট(মেথড) ম্যাপ।

    বাংলা: দুই রূপই চেনা হয় — একক-মেথড ডেকোরেটর (``app.get``/``app.head``) এবং
    বহু-মেথড ``app.api_route("<path>", methods=[...])`` (gateway-এর DRY রূপ)।
    """
    tree = ast.parse(source)
    table: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                continue
            call = dec.func
            if not (isinstance(call.value, ast.Name) and call.value.id == app_var):
                continue
            if not (dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str)):
                continue
            path = dec.args[0].value
            method = call.attr
            if method == "api_route":
                # বহু-মেথড রূপ: methods=["GET", "HEAD"] keyword থেকে সব মেথড নেওয়া
                methods_kw = next((kw for kw in dec.keywords if kw.arg == "methods"), None)
                if methods_kw is not None and isinstance(
                    methods_kw.value, (ast.List, ast.Tuple)
                ):
                    for elt in methods_kw.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            table.setdefault(path, set()).add(elt.value.upper())
            elif method in {"get", "head", "post", "put", "delete", "patch"}:
                table.setdefault(path, set()).add(method.upper())
    return table


@pytest.mark.parametrize(("rel_path", "routes"), HEALTH_SURFACE)
def test_every_health_route_accepts_head(rel_path: str, routes: list[str]) -> None:
    """প্রতিটি ক্যানোনিক্যাল হেলথ পথে GET ও HEAD দুটোই থাকতে হবে।"""
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    app_var = "router" if rel_path.endswith("health_routes.py") else "app"
    table = _route_methods(source, app_var)
    missing = [p for p in routes if {"GET", "HEAD"} - table.get(p, set())]
    assert not missing, (
        f"{rel_path}: এই হেলথ পথে GET+HEAD দুটোই নেই (HEAD ছাড়া মনিটরিং 405 খায়): {missing}; "
        f"পাওয়া গেল: { {p: sorted(m) for p, m in table.items() if p in routes} }"
    )


def test_gateway_health_family_paths_all_head_enabled() -> None:
    """গেটওয়ে-র /health ফ্যামিলির প্রতিটি প্রকাশিত পথেই HEAD (নতুন পথ যোগ হলে সুরক্ষা)।"""
    source = (REPO_ROOT / "apps/gateway/service/app.py").read_text(encoding="utf-8")
    table = _route_methods(source, "app")
    health_paths = [p for p in table if p in {"/health", "/healthz", "/api/health", "/api/v1/health", "/v1/health"}]
    assert health_paths, "gateway /health ফ্যামিলি হারিয়ে গেছে?"
    for p in health_paths:
        assert "HEAD" in table[p], f"gateway {p}: HEAD অনুপস্থিত — মনিটরিং 405 পাবে"
