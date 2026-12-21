"""Canonical configuration metadata for SupremeAI.

This module is intentionally metadata-only: it contains variable names, aliases,
classification and source policy, never secret values.

The goal is to give runtime configuration, CI drift checks and future admin tooling
one stable vocabulary. Secret values remain in Infisical/deployment environments.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


# ── Metadata table + types live in config_specs_data.py ─────────────────────
# বাংলা: ফাইলটা ৩,৩৪২ → ৪৬ লাইন। ৩,২৭৬ লাইনের টেবিলটা আলাদা, কিন্তু re-export
# করা হলো যাতে `from core.configuration.config_classification import CONFIG_SPECS` (এবং
# ConfigSpec/ConfigClass/ConfigSource) আগের মতোই কাজ করে — কোনো call-site
# বদলাতে হয়নি। নির্ভরতা একমুখী: এই মডিউল → data মডিউল, উল্টোটা নয়।
from apps.core.configuration.config_specs_data import (  # noqa: E402
    CONFIG_SPECS,
    ConfigClass,
    ConfigSource,
    ConfigSpec,
)

BY_NAME: dict[str, ConfigSpec] = {spec.name: spec for spec in CONFIG_SPECS}
ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: spec.name for spec in CONFIG_SPECS for alias in spec.aliases
}


def get_config_spec(name: str) -> ConfigSpec | None:
    """Return canonical metadata, resolving a legacy alias when necessary."""
    return BY_NAME.get(ALIAS_TO_CANONICAL.get(name, name))


def canonical_name(name: str) -> str:
    return ALIAS_TO_CANONICAL.get(name, name)


def all_config_names() -> set[str]:
    return set(BY_NAME) | set(ALIAS_TO_CANONICAL)
