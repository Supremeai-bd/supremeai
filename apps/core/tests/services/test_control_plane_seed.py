"""Control-plane placeholder seed ⇄ registry sync (Refs #1742).

বাংলা: 20261206 seed-এ প্রতিটা মান registry দিয়ে validate হয়, আর code default-এর সমান
(plans/ai_models catalog বাদে — সেগুলো code-এর derived মানের সমান)। তাই seed চালালে
runtime আচরণ বদলায় না; admin production-এর আগে নিজে মান সেট করবেন, আর
ON CONFLICT DO NOTHING থাকায় seed কখনো admin-এর মান overwrite করে না।
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.feature_flags import _DB_FLAG_NAMES
from core.services import ai_models_catalog, plans_ssot
from core.services.config_registry import REGISTRY

SEED = (
    Path(__file__).resolve().parents[3]
    / "core/database/migrations/20261206_control_plane_placeholder_seed.sql"
)
ROW_RE = re.compile(
    r"^  \('([^']+)', '((?:[^']|'')*)'::jsonb, '[^']*', '(?:[^']|'')*', 'seed:20261206'\)", re.M
)
LEGACY_CODE_FALLBACKS = {
    "guardian_ai_temperature": {"temperature": 0.0},
    "daily_learner_max_tokens": {"max_tokens": 2000, "temperature": 0.3},
    "self_improve_max_tokens": {"max_tokens": 2048, "temperature": 0.2},
    "swarm_max_tokens": {"max_tokens": 1024, "temperature": 0.3},
}


def _seed_rows() -> dict[str, object]:
    text = SEED.read_text(encoding="utf-8")
    return {m.group(1): json.loads(m.group(2).replace("''", "'")) for m in ROW_RE.finditer(text)}


def test_seed_is_idempotent_and_never_overwrites():
    text = SEED.read_text(encoding="utf-8")
    assert text.count("ON CONFLICT (key) DO NOTHING") == 1
    assert text.count("ON CONFLICT (feature_name) DO NOTHING") == 1
    assert "DO UPDATE" not in text


def test_every_registry_key_with_default_is_seeded_with_that_default():
    rows = _seed_rows()
    for key, definition in REGISTRY.items():
        if definition.default is None:
            continue
        assert key in rows, f"{key} missing from seed"
        expected = (
            list(definition.default)
            if isinstance(definition.default, tuple)
            else definition.default
        )
        assert rows[key] == expected, key


def test_seed_values_validate_and_keys_are_registered():
    for key, value in _seed_rows().items():
        assert key in REGISTRY, key
        REGISTRY[key].validate(value)


def test_catalog_seeds_match_code_derived_values():
    rows = _seed_rows()
    for plan, limits in plans_ssot.CODE_TIER_LIMITS.items():
        for field, value in limits.items():
            assert rows["plans.catalog"][plan][field] == value
    assert float(rows["plans.catalog"]["pro"]["price_usd"]) == float(
        plans_ssot.get_plan("pro")["price_usd"]
    )
    assert rows["ai_models.catalog"] == ai_models_catalog.default_models()
    for key, value in LEGACY_CODE_FALLBACKS.items():
        assert rows[key] == value


def test_integration_flags_seeded_off():
    text = SEED.read_text(encoding="utf-8")
    for name in _DB_FLAG_NAMES.values():
        assert f"('{name}', false, 0," in text


def test_retired_flags_removed_after_seed():
    """browser_use/openhands: seed-এ থাকলেও 20261208 পরে চলে row মুছে দেয়, আর runtime আর পড়ে না।"""
    retire = SEED.with_name("20261208_retire_browser_use_openhands_flags.sql")
    assert retire.name > SEED.name  # lexical order = apply order
    sql = retire.read_text(encoding="utf-8")
    for name in ("browser_use_enabled", "openhands_enabled"):
        assert name not in _DB_FLAG_NAMES.values()
        assert f"'{name}'" in sql
