"""Tests for scripts.ci.verify_route_scopes (#2473 route scope verification).

বাংলা: route-scope গার্ডটি fail-closed — সংবেদনশীল prefix-কে public ঘোষণা করা,
ভুল scope, ডুপ্লিকেট prefix, বা ভাঙা manifest সবই ধরা পড়ে।
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

# Load via importlib so the test is independent of whether `scripts` is a regular
# package or a namespace package in the test environment.
_MODULE_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "ci" / "verify_route_scopes.py"
)
_spec = importlib.util.spec_from_file_location("verify_route_scopes_iso", _MODULE_PATH)
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

ROOT = Path(__file__).resolve().parents[2]


def _write(tmp_path: Path, routes: list[dict], extra: str = "") -> Path:
    p = tmp_path / "route-scopes.json"
    p.write_text(json.dumps({"routes": routes}) + extra, encoding="utf-8")
    return p


GOOD = [
    {"prefix": "/health", "scope": "public"},
    {"prefix": "/api/v1/access", "scope": "user"},
    {"prefix": "/api/admin/decisions", "scope": "admin"},
    {"prefix": "/internal/metrics", "scope": "internal"},
]


class TestClassifyScope:
    def test_normalize_collapses_slashes_and_strips_trailing(self):
        assert vs._normalize_prefix("/admin-api//x/") == "/admin-api/x"
        assert vs._normalize_prefix("/a") == "/a"

    def test_non_slash_prefix_is_invalid(self):
        assert vs.classify_scope("admin-api/x", "admin")  # non-empty problems list

    def test_unknown_scope_rejected(self):
        assert vs.classify_scope("/a/b", "superuser") == [
            "scope 'superuser' for '/a/b' not in allowed ('public', 'user', 'agent', 'admin', 'internal')"
        ]

    def test_sensitive_prefix_cannot_be_public(self):
        problems = vs.classify_scope("/admin-api/agent-rules", "public")
        assert any("must not be declared public" in p for p in problems)

    def test_sensitive_prefix_with_admin_is_ok(self):
        assert vs.classify_scope("/admin-api/agent-rules", "admin") == []


class TestValidateManifest:
    def test_valid_manifest_has_no_problems(self):
        assert vs.validate_manifest({"routes": GOOD}) == []

    def test_missing_routes_is_error(self):
        assert vs.validate_manifest({}) == ["manifest must contain a non-empty 'routes' list"]
        assert vs.validate_manifest({"routes": []}) == ["manifest must contain a non-empty 'routes' list"]

    def test_non_object_root_is_error(self):
        assert vs.validate_manifest([]) == ["manifest root must be a JSON object"]

    def test_entry_missing_prefix_or_scope(self):
        problems = vs.validate_manifest({"routes": [{"scope": "public"}]})
        assert any("requires both 'prefix' and 'scope'" in p for p in problems)

    def test_sensitive_public_entry_flagged(self):
        bad = [{"prefix": "/api/admin/x", "scope": "public"}]
        problems = vs.validate_manifest({"routes": bad})
        assert any("must not be declared public" in p for p in problems)

    def test_duplicate_prefix_flagged(self):
        dup = [{"prefix": "/health", "scope": "public"}, {"prefix": "/health", "scope": "user"}]
        problems = vs.validate_manifest({"routes": dup})
        assert any("duplicate prefix" in p for p in problems)


class TestVerifyFromFile:
    def test_verify_good_file_ok(self, tmp_path):
        p = _write(tmp_path, GOOD)
        assert vs.verify(p) == []

    def test_verify_missing_file_error(self, tmp_path):
        assert vs.verify(tmp_path / "nope.json") == [
            f"route-scopes manifest not found: {tmp_path / 'nope.json'}"
        ]

    def test_verify_malformed_json_error(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        assert vs.verify(p)  # non-empty problems

    def test_verify_sensitive_public_from_file(self, tmp_path):
        p = _write(tmp_path, [{"prefix": "/internal/secret", "scope": "public"}])
        problems = vs.verify(p)
        assert any("must not be declared public" in pr for pr in problems)


class TestSeedManifest:
    def test_repo_seed_manifest_passes(self):
        manifest = ROOT / "config" / "ci" / "route-scopes.json"
        assert manifest.is_file(), "seed manifest must exist"
        assert vs.verify(manifest) == [], "seed route-scopes.json must pass its own guard"


def test_cli_exits_nonzero_on_violation(tmp_path, capsys):
    p = _write(tmp_path, [{"prefix": "/admin-api/x", "scope": "public"}])
    assert vs.main(["--manifest", str(p)]) == 1
    assert "route-scope ERROR" in capsys.readouterr().err


def test_cli_exits_zero_on_ok(tmp_path, capsys):
    p = _write(tmp_path, GOOD)
    assert vs.main(["--manifest", str(p)]) == 0
