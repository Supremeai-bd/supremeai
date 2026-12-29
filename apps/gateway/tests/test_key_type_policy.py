"""Typed client-key catalog + enforcement tests (#2596 E2).

বাংলা: তিনটা চুক্তি এখানে পিন করা —
1. ক্যাটালগ SSOT (config/api_key_types.json) fail-closed parse হয়, ছয়টা
   preset-ই বৈধ, train-ছাড়া সব type-এর models অকাঁটা।
2. Serving-এনফোর্সমেন্ট — typed key নিজের model-এ যায়, বাইরের মডেলে সৎ 403;
   ক্যাটালগ ভাঙা হলে সৎ 503 (নীরব allow নয়)। Untyped পথ অপরিবর্তিত।
3. Mint/loader — generate_gateway_keys --type প্রিসেট বানায়, loader key_type
   গ্রহণ করে + type-ডিফল্ট budget বসায়, widening প্রত্যাখ্যান করে।
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from gateway.service import key_type_policy as ktp


@pytest.fixture(autouse=True)
def _real_catalog(monkeypatch):
    """Every test reads the shipped catalog unless it overrides explicitly."""
    monkeypatch.delenv(ktp.CATALOG_ENV, raising=False)
    ktp.load_catalog(force=True)
    yield
    # বাংলা: teardown আগে env ফিরিয়ে দিই (monkeypatch-এর নিজের teardown পরে চলে,
    # তাই এখানেই undo না করলে bad-catalog পথে force-reload ValueError ছুঁড়ত)।
    monkeypatch.undo()
    ktp.load_catalog(force=True)


# ── 1. Catalog SSOT ──────────────────────────────────────────────────────────


def test_catalog_parses_with_all_six_types():
    catalog = ktp.load_catalog()
    assert set(catalog) == {
        "unified", "vision", "task-coding", "task-chat", "task-audit-lowtoken", "train",
    }
    for name, entry in catalog.items():
        assert entry["lane"] in ("serving", "train")
        assert entry["scopes"], f"{name} needs scopes"
        if name != "train":
            assert entry["models"], f"{name} needs at least one model"
        assert len(set(entry["models"])) == len(entry["models"])


def test_catalog_is_the_shipped_file_not_an_invented_default():
    path = ktp._catalog_path()
    assert path.name == "api_key_types.json" and path.is_file()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "gateway-key-types/1"


def test_train_type_has_no_serving_models_but_is_valid():
    entry = ktp.type_entry("train")
    assert entry is not None
    assert entry["models"] == ()
    assert entry["lane"] == "train"


def test_unknown_type_is_none_not_exception():
    assert ktp.type_entry("does-not-exist") is None


def _write_catalog(tmp_path: Path, types: dict) -> Path:
    path = tmp_path / "api_key_types.json"
    path.write_text(json.dumps({
        "schema_version": "gateway-key-types/1",
        "types": types,
    }), encoding="utf-8")
    return path


def test_corrupt_catalog_fails_closed(tmp_path, monkeypatch):
    bad = tmp_path / "api_key_types.json"
    bad.write_text('{"schema_version": "wrong"}', encoding="utf-8")
    monkeypatch.setenv(ktp.CATALOG_ENV, str(bad))
    with pytest.raises(ValueError):
        ktp.load_catalog(force=True)


def test_catalog_rejects_unknown_fields(tmp_path, monkeypatch):
    bad = tmp_path / "api_key_types.json"
    bad.write_text(json.dumps({
        "schema_version": "gateway-key-types/1",
        "types": {"weird": {"scopes": ["chat"], "models": ["auto"], "no_such_field": 1}},
    }), encoding="utf-8")
    monkeypatch.setenv(ktp.CATALOG_ENV, str(bad))
    with pytest.raises(ValueError, match="unknown fields"):
        ktp.load_catalog(force=True)


def test_catalog_rejects_serving_type_with_empty_models(tmp_path, monkeypatch):
    bad = tmp_path / "api_key_types.json"
    bad.write_text(json.dumps({
        "schema_version": "gateway-key-types/1",
        "types": {"broken": {"scopes": ["chat"], "models": []}},
    }), encoding="utf-8")
    monkeypatch.setenv(ktp.CATALOG_ENV, str(bad))
    with pytest.raises(ValueError, match="serving lane needs at least one model"):
        ktp.load_catalog(force=True)


# ── 2. Serving enforcement (honest deny) ─────────────────────────────────────


class _State:
    def __init__(self, record):
        self.api_key_auth = record
        self.key_record = None


class _Request:
    def __init__(self, record):
        self.state = _State(record)


def test_untyped_request_passes_through_untouched():
    req = _Request(None)
    ktp.enforce_model_permission(req, {"model": "supreme-deep"})  # no raise


def test_typed_key_in_type_model_passes():
    req = _Request({"key_type": "task-chat"})
    ktp.enforce_model_permission(req, {"model": "supreme-spark"})  # no raise


def test_typed_key_outside_models_is_honest_403():
    from fastapi import HTTPException

    req = _Request({"key_type": "task-audit-lowtoken"})
    with pytest.raises(HTTPException) as exc:
        ktp.enforce_model_permission(req, {"model": "supreme-deep"})
    assert exc.value.status_code == 403
    assert "task-audit-lowtoken" in exc.value.detail


def test_train_key_denies_every_serving_model():
    from fastapi import HTTPException

    req = _Request({"key_type": "train"})
    with pytest.raises(HTTPException) as exc:
        ktp.enforce_model_permission(req, {"model": "supreme-spark"})
    assert exc.value.status_code == 403


def test_unknown_key_type_denies_rather_than_widens():
    from fastapi import HTTPException

    req = _Request({"key_type": "not-in-catalog"})
    with pytest.raises(HTTPException) as exc:
        ktp.enforce_model_permission(req, {"model": "auto"})
    assert exc.value.status_code == 403


def test_broken_catalog_is_honest_503(tmp_path, monkeypatch):
    from fastapi import HTTPException

    missing = tmp_path / "nope.json"
    monkeypatch.setenv(ktp.CATALOG_ENV, str(missing))
    req = _Request({"key_type": "unified"})
    with pytest.raises(HTTPException) as exc:
        ktp.enforce_model_permission(req, {"model": "supreme-core"})
    assert exc.value.status_code == 503


def test_tool_iteration_is_not_rechecked():
    # inner loop re-uses an already-admitted request — no double enforcement
    req = _Request({"key_type": "train"})
    ktp.enforce_model_permission(req, {"model": "supreme-spark", "_tool_iteration": True})


def test_modelless_body_uses_router_default_and_passes():
    req = _Request({"key_type": "task-chat"})
    ktp.enforce_model_permission(req, {})  # no raise


def test_models_list_filtering():
    models = [{"id": "supreme-spark"}, {"id": "supreme-deep"}, {"id": "auto"}]
    full = ktp.filter_models_list(None, models)
    assert full == models  # untyped: unchanged
    vision = ktp.filter_models_list({"key_type": "vision"}, models)
    assert [m["id"] for m in vision] == ["supreme-deep"]
    train = ktp.filter_models_list({"key_type": "train"}, models)
    assert train == []  # train keys see nothing servable


def test_static_pool_record_shape_is_supported():
    from gateway.config import ApiKeyRecord

    record = ApiKeyRecord(owner="x", scopes=frozenset({"chat"}), key_type="vision")
    req = _Request(None)
    req.state.key_record = record  # gateway/main.py surface
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        ktp.enforce_model_permission(req, {"model": "supreme-spark"})
    assert exc.value.status_code == 403


# ── 3. Loader + mint presets ─────────────────────────────────────────────────


def _policy_with_key(meta: dict) -> dict:
    return {
        "schema_version": "gateway-routing/1",
        "chains": {"auto": [{"provider": "groq", "model": "llama-3.1-8b-instant"}]},
        "default_chain": "auto",
        "rate_limit": {"window_seconds": 60, "max_requests": 30},
        "api_keys": {"supremeai-key-typed-000000001": meta},
    }


def test_loader_accepts_key_type_and_applies_type_default_budget():
    from gateway.config import parse_routing_policy

    cfg = parse_routing_policy(
        _policy_with_key({
            "owner": "typed",
            "scopes": ["chat"],
            "env": "SUPREMEAI_API_KEY_TYPED",
            "key_type": "unified",
        }),
        env={"SUPREMEAI_API_KEY_TYPED": "secret"},
    )
    record = cfg.api_keys["supremeai-key-typed-000000001"]
    assert record.key_type == "unified"
    # unified's catalog default (60/60s) applies without an explicit rate_limit
    assert record.max_requests == 60
    assert record.window_seconds == 60


def test_loader_rejects_unknown_key_type():
    from gateway.config import ConfigError, parse_routing_policy

    with pytest.raises(ConfigError, match="unknown key_type"):
        parse_routing_policy(
            _policy_with_key({"owner": "typed", "scopes": ["chat"], "key_type": "nope"}),
            env={},
        )


def test_loader_rejects_scope_widening(tmp_path, monkeypatch):
    from gateway.config import ConfigError, parse_routing_policy

    # বাংলা: shipped catalog-এর সব type-ই পূর্ণ scope দেয়, তাই narrowing-violation
    # প্রমাণ করতে একটা সরু type-এর catalog লাগে (env override — আসল ফাইল অক্ষত)।
    path = _write_catalog(tmp_path, {
        "narrow": {"scopes": ["chat"], "models": ["supreme-spark"]},
    })
    monkeypatch.setenv(ktp.CATALOG_ENV, str(path))
    ktp.load_catalog(force=True)
    with pytest.raises(ConfigError, match="may only narrow"):
        parse_routing_policy(
            _policy_with_key({"owner": "typed", "scopes": ["models"], "key_type": "narrow"}),
            env={},
        )


def test_loader_rejects_key_type_on_unknown_field_drift():
    from gateway.config import ConfigError, parse_routing_policy

    policy = _policy_with_key({"owner": "typed", "scopes": ["chat"], "key_type": "vision"})
    policy["api_keys"]["supremeai-key-typed-000000001"]["rogue"] = 1
    with pytest.raises(ConfigError):
        parse_routing_policy(policy, env={})


def test_mint_tool_type_preset_fills_scopes_and_budget():
    import sys as _sys
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[3]
    if str(root) not in _sys.path:
        _sys.path.insert(0, str(root))
    from ops.ci.generate_gateway_keys import (
        build_keys,
        policy_block,
        resolve_type_preset,
    )

    scopes, max_req, window = resolve_type_preset(
        "task-audit-lowtoken", scopes_override=None, max_requests=None, window_seconds=None
    )
    assert scopes == ("chat", "models")
    assert max_req == 20 and window == 60

    keys = build_keys(1, scopes=scopes, owner_prefix="audit", max_requests=max_req,
                      window_seconds=window, key_type="task-audit-lowtoken")
    entry, block = keys[0], policy_block(keys)
    assert entry["key_type"] == "task-audit-lowtoken"
    assert list(block.values())[0]["key_type"] == "task-audit-lowtoken"
    assert list(block.values())[0]["rate_limit"] == {"max_requests": 20, "window_seconds": 60}


def test_mint_tool_rejects_narrowing_violation_of_scopes(tmp_path, monkeypatch):
    import sys as _sys
    from pathlib import Path as _Path

    root = _Path(__file__).resolve().parents[3]
    if str(root) not in _sys.path:
        _sys.path.insert(0, str(root))
    from ops.ci.generate_gateway_keys import resolve_type_preset

    path = _write_catalog(tmp_path, {
        "narrow": {"scopes": ["chat"], "models": ["supreme-spark"]},
    })
    monkeypatch.setenv(ktp.CATALOG_ENV, str(path))
    ktp.load_catalog(force=True)
    with pytest.raises(ValueError, match="only narrow"):
        resolve_type_preset(
            "narrow", scopes_override=("models",), max_requests=None, window_seconds=None
        )


def test_admin_summary_lists_every_type():
    summary = ktp.admin_summary()
    assert "error" not in summary
    assert set(summary["types"]) == {
        "unified", "vision", "task-coding", "task-chat", "task-audit-lowtoken", "train",
    }
    assert summary["types"]["vision"]["model_count"] == len(summary["types"]["vision"]["models"])
