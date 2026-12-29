"""Persistence Schema Catalog + migrations (Tier 3: #1092-এর ধারণা)।

নীতি: session/storage schema-র catalog রাখা, যাতে schema বদলালে পুরনো data
নীরবে না ভাঙে। অজানা version = fail-closed reject; migration chain দিয়ে
পুরনো payload নতুন version-এ তোলা যায়; field মুছে ফেললে breaking হিসেবে চিহ্নিত।

SupremeAI-এ বাস্তব জায়গা: MEMORY_OWNERSHIP_1093.md-এর catalog প্যাটার্নকে
schema-র ওপর প্রসারিত করা (docs/architecture/ + migration ইতিহাস)।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SCHEMA_CATALOG_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

from collections.abc import Callable
from dataclasses import dataclass, field


class SchemaError(ValueError):
    pass


@dataclass
class SchemaVersion:
    version: int
    fields: dict[str, str]  # field নাম -> টাইপ নাম ("str"/"int"/"bool"/"list"/"dict")
    added_in: str = ""


@dataclass
class _Migration:
    from_version: int
    to_version: int
    fn: Callable[[dict], dict]
    description: str = ""


class SchemaCatalog:
    def __init__(self, name: str):
        self.name = name
        self._versions: dict[int, SchemaVersion] = {}
        self._migrations: list[_Migration] = []

    def register(self, version: SchemaVersion) -> None:
        if version.version in self._versions:
            raise SchemaError(f"{self.name} v{version.version} ইতিমধ্যে register করা")
        self._versions[version.version] = version

    def register_migration(self, from_version: int, to_version: int,
                           fn: Callable[[dict], dict], description: str = "") -> None:
        if from_version not in self._versions or to_version not in self._versions:
            raise SchemaError("migration-এর দুই প্রান্তের version-ই register থাকতে হবে")
        self._migrations.append(_Migration(from_version, to_version, fn, description))

    @property
    def latest_version(self) -> int:
        if not self._versions:
            raise SchemaError("catalog খালি")
        return max(self._versions)

    def validate(self, payload: dict, version: int) -> list[str]:
        """ত্রুটির তালিকা ফেরত দেয় (খালি list = ঠিক আছে)। অজানা version = fail-closed।"""
        sv = self._versions.get(version)
        if sv is None:
            return [f"অজানা schema version {version} (catalog: {sorted(self._versions)}) — reject"]
        errors = []
        for fname, ftype in sv.fields.items():
            if fname not in payload:
                errors.append(f"missing field '{fname}'")
            elif ftype == "str" and not isinstance(payload[fname], str):
                errors.append(f"field '{fname}' str নয়")
            elif ftype == "int" and (not isinstance(payload[fname], int) or isinstance(payload[fname], bool)):
                errors.append(f"field '{fname}' int নয়")
            elif ftype == "list" and not isinstance(payload[fname], list):
                errors.append(f"field '{fname}' list নয়")
            elif ftype == "dict" and not isinstance(payload[fname], dict):
                errors.append(f"field '{fname}' dict নয়")
        return errors

    def migrate(self, payload: dict, from_version: int, to_version: int | None = None) -> dict:
        """Migration chain ধরে payload তুলে নেওয়া। পথ না থাকলে fail-closed।"""
        target = to_version or self.latest_version
        if from_version == target:
            errs = self.validate(payload, target)
            if errs:
                raise SchemaError("; ".join(errs))
            return dict(payload)
        current = dict(payload)
        version = from_version
        steps = 0
        while version != target and steps < 50:
            step = next((m for m in self._migrations if m.from_version == version), None)
            if step is None:
                raise SchemaError(f"v{version} -> v{target} migration পথ নেই (fail-closed)")
            current = step.fn(current)
            version = step.to_version
            steps += 1
        errs = self.validate(current, target)
        if errs:
            raise SchemaError("migration-এর পরেও অসম্পূর্ণ: " + "; ".join(errs))
        return current

    def breaking_changes(self, from_version: int, to_version: int) -> list[str]:
        """Field মুছে ফেলা / টাইপ বদলালে breaking হিসেবে তালিকা।"""
        a = self._versions[from_version].fields
        b = self._versions[to_version].fields
        out = []
        for f in a:
            if f not in b:
                out.append(f"field '{f}' মুছে ফেলা হয়েছে")
            elif a[f] != b[f]:
                out.append(f"field '{f}' টাইপ বদলেছে {a[f]}->{b[f]}")
        return out
