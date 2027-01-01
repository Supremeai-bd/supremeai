"""Model catalog parity: /v1/models ↔ api_key_types.json ↔ arbiter cascades (plan 0.4).

বাংলা: আগে `supreme-tiny-brain` চারটি key-type-এ allowed ছিল কিন্তু
/v1/models ক্যাটালগে অনুপস্থিত — typed key তালিকায় কখনো দেখত না, অথচ
chat ডাকলে generic cascade দিয়ে নীরবে চলত। এই test তিন তালিকার
সেট-সমানতা পিন করে: কোনো model এক জায়গায় যোগ/বাদ হলে অন্য জায়গাতেও
মেলাতে হবে, নাহলে CI লাল।
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from gateway.service import (
    app as edge,  # route_seam sys.modules নিবন্ধন + squad monkeypatch-এর জন্য
)
from gateway.service import key_type_policy as ktp
from gateway.service import model_routes
from gateway.service.route_arbiter import (
    MODEL_LATENCY_THRESHOLDS_MS,
    MODEL_PROVIDER_CASCADES,
    RELAY_ONLY_MODELS,
    DynamicRouteArbiter,
)

# বাংলা: এই দুটো মডেল সচেতনভাবে generic default sequence (1800ms) ব্যবহার করে —
# auto = adaptive router-এর নাম, turbo = provider-agnostic failover নাম। relay-only
# মডেল arbiter-এ cascade-এর আগেই short-circuit হয়। বাকি সব catalog model-এর
# explicit cascade + threshold বাধ্যতামূলক (tiny-brain আগে এখানেই বাদ ছিল)।
_GENERIC_DEFAULT_MODELS = {"auto", "supremeai-turbo"}


@pytest.fixture(autouse=True)
def _squad_none(monkeypatch):
    """list_models seam দিয়ে app.squad পড়ে — নেই squad-এ healthy_total=0-ই যথেষ্ট।"""
    monkeypatch.setattr(edge, "squad", None)
    ktp.load_catalog(force=True)
    yield
    ktp.load_catalog(force=True)


def _catalog_ids() -> set[str]:
    request = SimpleNamespace(state=SimpleNamespace(api_key_auth=None, key_record=None))
    payload = asyncio.run(model_routes.list_models(request))
    return {item["id"] for item in payload["data"]}


def _key_type_model_union() -> set[str]:
    union: set[str] = set()
    for entry in ktp.load_catalog().values():
        union.update(entry["models"])
    return union


def test_models_catalog_equals_key_type_union():
    catalog_ids = _catalog_ids()
    key_type_union = _key_type_model_union()
    assert catalog_ids == key_type_union, (
        f"catalog-only={sorted(catalog_ids - key_type_union)} "
        f"key-type-only={sorted(key_type_union - catalog_ids)}"
    )


def test_tiny_brain_present_in_catalog_and_key_types():
    assert "supreme-tiny-brain" in _catalog_ids()
    assert "supreme-tiny-brain" in _key_type_model_union()


def test_every_catalog_model_has_arbiter_cascade_and_threshold():
    for model_id in _catalog_ids():
        if model_id in RELAY_ONLY_MODELS or model_id in _GENERIC_DEFAULT_MODELS:
            continue
        assert MODEL_PROVIDER_CASCADES.get(model_id), f"{model_id} cascade missing"
        assert MODEL_LATENCY_THRESHOLDS_MS.get(model_id), f"{model_id} threshold missing"
    # plan 0.4-এর মূল পিন: tiny-brain generic-default-এ নেমে যাওয়া চলবে না
    assert MODEL_PROVIDER_CASCADES["supreme-tiny-brain"]
    assert MODEL_LATENCY_THRESHOLDS_MS["supreme-tiny-brain"] == 1500.0


def test_tiny_brain_arbiter_decision_is_api_pool_spark_class():
    decision = DynamicRouteArbiter().choose_best_route(
        "supreme-tiny-brain", None, {}, stealth_available=False
    )
    assert decision.route_type == "api-pool"
    assert decision.target_latency_ms == 1500.0


def test_typed_audit_key_sees_tiny_brain_in_filtered_models():
    request = SimpleNamespace(
        state=SimpleNamespace(
            api_key_auth={"key_type": "task-audit-lowtoken"}, key_record=None
        )
    )
    payload = asyncio.run(model_routes.list_models(request))
    ids = {item["id"] for item in payload["data"]}
    assert ids == {"supreme-spark", "supreme-tiny-brain"}
