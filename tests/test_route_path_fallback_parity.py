"""# বাংলা মন্তব্য (অডিট 2026-12-30, round-3): gateway-এর route-normalizer
**fallback** (core import-যোগ্য না হলে) এখন canonical
(core.observability.metrics_registry.normalize_route_path) নিয়মের হুবহু কপি —
আগে fallback-এ resource-id ও hex-token নিয়ম ছিল না (PII/cardinality লিক)।
এই parity-test fallback-এর আসল কোড AST দিয়ে বের করে চালায় এবং canonical-এর
সাথে একই ফল দেয় কি না লক করে।"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from core.observability.metrics_registry import normalize_route_path as canonical

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "apps" / "gateway" / "metrics_exporter.py"

CORPUS = [
    "",
    "/",
    "/health",
    "/tasks/123e4567-e89b-12d3-a456-426614174000",
    "/users/42/details",
    "/keys/key_abc123def456",
    "/reports/deadbeef0123456789abcdef",
    "/v1/chat/chatcmpl-abc_123?stream=true",
    "/sessions/sess_ABC-9/x",
    "/a/b",
]


def _load_fallback() -> object:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            for handler in node.handlers:
                if isinstance(handler.type, ast.Name) and handler.type.id == "ImportError":
                    for stmt in handler.body:
                        if isinstance(stmt, ast.FunctionDef) and stmt.name == "normalize_route_path":
                            ns: dict = {"re": re}
                            mod = ast.Module(body=handler.body, type_ignores=[])
                            exec(compile(mod, str(SRC), "exec"), ns)  # noqa: S102  # nosemgrep: semgrep.supremeai-no-raw-eval - নিজস্ব ফাইলের fallback শাখা পরীক্ষা
                            return ns["normalize_route_path"]
    raise AssertionError("metrics_exporter.py-তে ImportError-fallback normalize_route_path পাওয়া যায়নি")


def test_fallback_matches_canonical_on_corpus() -> None:
    fallback = _load_fallback()
    for path in CORPUS:
        assert fallback(path) == canonical(path), (
            f"fallback≠canonical for {path!r}: {fallback(path)!r} vs {canonical(path)!r}"
        )


def test_fallback_redacts_resource_ids_and_hex_tokens() -> None:
    # বাংলা: আগের fallback এই দুটো লিক করত — এখন অবশ্যই রিড্যাক্ট হবে
    fallback = _load_fallback()
    assert "key_abc123def456" not in fallback("/keys/key_abc123def456")
    assert "deadbeef0123456789abcdef" not in fallback("/reports/deadbeef0123456789abcdef")
