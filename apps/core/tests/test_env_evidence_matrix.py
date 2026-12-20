"""P0 — Live env/secrets evidence matrix drift guard (registry floor).

বাংলা: লাইভ এনভায়রনমেন্ট/সিক্রেট এভিডেন্স ম্যাট্রিক্সের ড্রিফট গার্ড —
registry-floor অংশ এখানে; ম্যাট্রিক্স-doc-নির্ভর রো-যাচাইগুলো
``test_env_evidence_matrix_doc.py``-তে (deploy-docs আর্টিফ্যাক্ট গেট সহ —
``core/tests/conftest.py`` collection-gate)।

এই টেস্ট নিশ্চিত করে যে canonical registry (`core/configuration/config_classification.py`)
হঠাৎ ছোট হয়ে গেলে (guard-voiding) টেস্ট ফেইল করবে।
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# বাংলা (M17 repair): backend/ লেআউট আর নেই — registry এখন core/configuration/config_classification.py।
REGISTRY = REPO_ROOT / "core" / "configuration" / "config_classification.py"  # #2199: moved

# Guard-voiding floor: the registry must stay at least this large. If the
# owner intentionally slims the registry, bump these floors in the same PR.
MIN_TOTAL_SPECS = 250
MIN_REQUIRED_SPECS = 30


def _load_registry():
    """Load config_classification.py standalone (metadata-only module)."""
    spec = importlib.util.spec_from_file_location("supremeai_config_classification", REGISTRY)
    assert spec is not None and spec.loader is not None, f"Unable to load {REGISTRY}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def test_registry_meets_size_floor():
    registry = _load_registry()
    specs = registry.CONFIG_SPECS
    assert len(specs) >= MIN_TOTAL_SPECS, (
        f"config registry shrank to {len(specs)} specs (<{MIN_TOTAL_SPECS}); "
        "if intentional, bump MIN_TOTAL_SPECS and re-check matrix coverage"
    )
    required = [s for s in specs if "required" in {c.value for c in s.classes}]
    assert len(required) >= MIN_REQUIRED_SPECS, (
        f"required spec count fell to {len(required)} (<{MIN_REQUIRED_SPECS})"
    )
