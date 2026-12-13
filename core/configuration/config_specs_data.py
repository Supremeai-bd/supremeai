"""config_specs_data.py — the config metadata table and its types.

Split out of ``config_classification.py``, which was 3,342 lines of which 3,276
were this table. Nothing here is logic: the enums, the frozen dataclass and 440
``ConfigSpec`` entries loaded from ``config_specs_data.json``.

The dependency is deliberately one-way -- ``config_classification`` imports from
here, and this module imports from nothing in the project.

Entry order is load-bearing: ``BY_NAME`` is built from this tuple and duplicate
detection depends on first appearance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class ConfigClass(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    CONDITIONAL = "conditional"
    SECRET = "secret"
    PUBLIC = "public"


class ConfigSource(StrEnum):
    ENV = "env"
    VAULT = "vault"
    BUILD = "build"
    DEPLOY = "deploy"
    GENERATED = "generated"
    CODE_DEFAULT = "code_default"


@dataclass(frozen=True)
class ConfigSpec:
    name: str
    classes: frozenset[ConfigClass]
    sources: frozenset[ConfigSource]
    scopes: frozenset[str]
    aliases: tuple[str, ...] = ()
    required_when: str | None = None
    description: str = ""

    @property
    def is_secret(self) -> bool:
        return ConfigClass.SECRET in self.classes


def _load_specs() -> tuple[ConfigSpec, ...]:
    raw = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    return tuple(
        ConfigSpec(
            name=row["name"],
            classes=frozenset(ConfigClass(c) for c in row["classes"]),
            sources=frozenset(ConfigSource(s) for s in row["sources"]),
            scopes=frozenset(row["scopes"]),
            aliases=tuple(row.get("aliases") or ()),
            required_when=row.get("required_when"),
            description=row.get("description", ""),
        )
        for row in raw
    )


CONFIG_SPECS: tuple[ConfigSpec, ...] = _load_specs()
