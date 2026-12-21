"""model_binding_store unit tests — DB overlay, never-widen contract, fail-open."""

import json

import pytest

from gateway.service import model_binding_store as store


@pytest.fixture()
def temp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPREMEAI_MODEL_BINDINGS_PATH", str(tmp_path / "bindings.sqlite3"))
    yield store


def _gemini_binding(**overrides):
    payload = {
        "scope": "provider",
        "provider": "gemini",
        "models": ["gemini-flash-lite-latest", "gemini-2.5-flash"],
        "default_model": "gemini-flash-lite-latest",
        "enabled": True,
    }
    payload.update(overrides)
    return payload


def test_upsert_and_resolve_provider_binding(temp_store):
    binding = store.validate_binding_payload(_gemini_binding())
    saved = store.upsert_binding(binding, actor="test")
    assert saved["binding_key"] == "provider:gemini"
    resolved = store.resolve_binding("gemini")
    assert resolved is not None and resolved["default_model"] == "gemini-flash-lite-latest"


def test_key_scope_binding_beats_provider_scope(temp_store):
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    store.upsert_binding(
        store.validate_binding_payload(_gemini_binding(
            scope="key", label="GEMINI_API_KEY_2", models=["gemini-2.5-flash"], default_model="gemini-2.5-flash"
        )),
        actor="test",
    )
    exact = store.resolve_binding("gemini", key_label="GEMINI_API_KEY_2")
    assert exact["binding_key"] == "key:GEMINI_API_KEY_2"
    # বাংলা: key-scope অন্য key-তে ছড়ায় না — exact match ছাড়া provider-scope-ই।
    assert store.resolve_binding("gemini", key_label="GEMINI_API_KEY_3")["binding_key"] == "provider:gemini"


def test_disabled_binding_is_ignored(temp_store):
    store.upsert_binding(store.validate_binding_payload(_gemini_binding(enabled=False)), actor="test")
    assert store.resolve_binding("gemini") is None


def test_bound_models_never_widen_eligible_list(temp_store):
    # বাংলা (never-widen চুক্তি): binding-এ model যোগ করলেও approved-eligible
    # তালিকার বাইরে কিছু serving-এ যেতে পারবে না — শুধু সংকুচিত হয়।
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    eligible = ("gemini-flash-lite-latest", "gemini-2.5-flash")
    assert store.bound_models("gemini", eligible) == eligible
    narrowed = store.bound_models("gemini", ("gemini-flash-lite-latest", "some-paid-model"))
    assert narrowed == ("gemini-flash-lite-latest",)


def test_bound_models_intersection_empty_is_honest_deny(temp_store):
    # বাংলা: intersection খালি = সৎ deny () — বানানো fallback তালিকা নয়।
    store.upsert_binding(store.validate_binding_payload(_gemini_binding(models=["only-this"], default_model="only-this")), actor="test")
    assert store.bound_models("gemini", ("other-model",)) == ()


def test_bound_models_none_means_web_slot_full_list(temp_store):
    # বাংলা: web-slot (eligible নেই) — binding তালিকাই cascade order।
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    assert store.bound_models("gemini", None) == ("gemini-flash-lite-latest", "gemini-2.5-flash")
    assert store.bound_models("gemini", ()) == ("gemini-flash-lite-latest", "gemini-2.5-flash")


def test_no_binding_returns_none_not_empty(temp_store):
    # বাংলা: overlay নেই মানে "overlay নেই" (None) — খালি অনুমোদন (()) নয়।
    assert store.bound_models("groq", ("llama-3",)) is None
    assert store.resolve_binding("groq") is None


def test_validation_rejects_bad_payloads(temp_store):
    with pytest.raises(ValueError):
        store.validate_binding_payload({"scope": "provider", "provider": "gemini", "models": []})
    with pytest.raises(ValueError):
        store.validate_binding_payload({"scope": "provider", "provider": "gemini", "models": ["a"], "default_model": "b"})
    with pytest.raises(ValueError):
        store.validate_binding_payload({"scope": "provider", "provider": "gemini", "models": ["a"], "vision_models": ["x"]})
    with pytest.raises(ValueError):
        store.validate_binding_payload({"scope": "key", "provider": "gemini", "models": ["a"]})  # key-scope needs label
    with pytest.raises(ValueError):
        store.validate_binding_payload({"scope": "bogus", "provider": "gemini", "models": ["a"]})


def test_delete_restores_env_fallback(temp_store):
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    assert store.delete_binding("provider:gemini", actor="test") is True
    assert store.resolve_binding("gemini") is None
    assert store.delete_binding("provider:gemini", actor="test") is False


def test_audit_trail_records_upsert_and_delete(temp_store):
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="audit-test")
    store.delete_binding("provider:gemini", actor="audit-test")
    audit = store.recent_audit(10)
    actions = [row["action"] for row in audit if row["binding_key"] == "provider:gemini"]
    assert "upsert" in actions and "delete" in actions


def test_fail_open_on_corrupt_db(tmp_path, monkeypatch):
    # বাংলা: দূষিত DB ফাইল → খালি overlay, env-default আচরণ — gateway বাঁচে।
    corrupt = tmp_path / "bindings.sqlite3"
    corrupt.write_bytes(b"this is not a sqlite database at all")
    monkeypatch.setenv("SUPREMEAI_MODEL_BINDINGS_PATH", str(corrupt))
    assert store.resolve_binding("gemini") is None
    assert store.bound_models("gemini", ("m",)) is None
    assert store.list_bindings() == []


def test_binding_survives_cache_ttl_and_reopen(temp_store):
    # বাংলা: একই process-এ cache শেষ হলে এবং নতুন connection-ও (প্রতি অপারেশন
    # নতুন conn) সঠিক ডেটা দেয়।
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    store._invalidate()
    rows = store.list_bindings()
    assert len(rows) == 1
    assert json.loads(json.dumps(rows[0]["models"])) == ["gemini-flash-lite-latest", "gemini-2.5-flash"]


def test_status_snapshot_reports_path_and_counts(temp_store):
    store.upsert_binding(store.validate_binding_payload(_gemini_binding()), actor="test")
    snap = store.status_snapshot()
    assert snap["bindings"] == 1 and snap["enabled"] == 1
    assert snap["last_error"] == ""
