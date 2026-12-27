"""Tiny Brain dataset/experience schema registry — versioned, fail-closed।

বাংলা: trainer v1→v2→v3 feature বদলের মতোই dataset schema বিবর্তিত হয়।
এই module miner-এর output row আর experience record-এর contract লক করে:
অজানা version = fail-closed error (চুপচাপ parse নয়), field সরানো/type বদলানো =
breaking change হিসেবে চিহ্নিত। Isolated Tiny Brain service-এর জন্য stdlib-only
(experience_store-এর একই সিদ্ধান্ত) — monorepo-র `core.storage.schema_catalog` থেকে
ইচ্ছাকৃতভাবে আলাদা ছোট registry, যাতে 512MB image-এ import ভারী না হয়।
"""

from __future__ import annotations

import re
from typing import Any

SCHEMA_VERSION = 1

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
_DIGEST_RE = re.compile(r"^[a-fA-F0-9]{64}$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

OUTCOMES = frozenset({"success", "failure", "partial"})
EVIDENCE_KINDS = frozenset({"test", "metric", "user_acceptance", "external_observation"})

# field -> expected python type name (breaking-change detection-এর ভিত্তি)
EXPERIENCE_RECORD_FIELDS: dict[str, str] = {
    "decision_id": "str",
    "tenant_id": "str",
    "goal": "str",
    "strategy": "dict",
    "outcome": "str",
    "consent_to_learn": "bool",
    "verified": "bool",
    "verified_by": "str",
    "verification_evidence": "list",
}

DATASET_ROW_FIELDS: dict[str, str] = {
    "schema_version": "int",
    "decision_id": "str",
    "tenant_id": "str",
    "goal_sha256": "str",
    "strategy": "dict",
    "outcome": "str",
    "verified": "bool",
    "consent_to_learn": "bool",
    "ts": "number",
}


def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def _check_strategy(strategy: Any, errors: list[str]) -> None:
    if not isinstance(strategy, dict):
        errors.append("strategy must be an object")
        return
    key = str(strategy.get("key") or "")
    if not _ID_RE.fullmatch(key):
        errors.append("strategy.key must be a bounded identifier")
    steps = strategy.get("steps")
    if steps is not None:
        if not isinstance(steps, list) or len(steps) > 8:
            errors.append("strategy.steps must be a list of at most 8 items")
        elif any(not isinstance(s, str) or not _ID_RE.fullmatch(s) for s in steps):
            errors.append("strategy.steps must be bounded identifiers")


def _check_evidence(evidence: Any, errors: list[str]) -> None:
    if not isinstance(evidence, list) or len(evidence) > 8:
        errors.append("verification_evidence must be a list of at most 8 items")
        return
    for item in evidence:
        if not isinstance(item, dict):
            errors.append("verification_evidence items must be objects")
            return
        if str(item.get("kind") or "") not in EVIDENCE_KINDS:
            errors.append("verification_evidence kind unsupported")
            return
        if not _ID_RE.fullmatch(str(item.get("reference") or "")):
            errors.append("verification_evidence reference must be a bounded identifier")
            return
        if not _DIGEST_RE.fullmatch(str(item.get("sha256") or "").lower()):
            errors.append("verification_evidence sha256 must be a SHA-256 digest")
            return


def validate_experience_record(record: Any) -> list[str]:
    """ExperienceRecordRequest-সামঞ্জস্য যাচাই — খালি তালিকা মানে বৈধ।"""
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be an object"]
    for field in EXPERIENCE_RECORD_FIELDS:
        if field not in record:
            errors.append(f"missing field: {field}")
    if errors:
        return errors
    if not _UUID_RE.fullmatch(str(record["decision_id"])):
        errors.append("decision_id must be a UUID")
    if not _ID_RE.fullmatch(str(record["tenant_id"] or "")):
        errors.append("tenant_id must be a bounded identifier")
    if not str(record["goal"]).strip():
        errors.append("goal must be non-empty")
    if len(str(record["goal"])) > 12_000:
        errors.append("goal exceeds 12000 chars")
    _check_strategy(record["strategy"], errors)
    if record["outcome"] not in OUTCOMES:
        errors.append(f"outcome must be one of {sorted(OUTCOMES)}")
    if not isinstance(record["consent_to_learn"], bool):
        errors.append("consent_to_learn must be bool")
    if not isinstance(record["verified"], bool):
        errors.append("verified must be bool")
    if not _ID_RE.fullmatch(str(record["verified_by"] or "")):
        errors.append("verified_by must be a bounded identifier")
    _check_evidence(record["verification_evidence"], errors)
    if record["verified"] and record["outcome"] in {"success", "failure"}:
        if not record["verification_evidence"]:
            errors.append("verified success/failure requires verification evidence")
    return errors


def validate_dataset_row(row: Any) -> list[str]:
    """Miner JSONL row যাচাই — অজানা schema_version fail-closed।"""
    errors: list[str] = []
    if not isinstance(row, dict):
        return ["row must be an object"]
    version = row.get("schema_version")
    if version != SCHEMA_VERSION:
        return [f"unsupported schema_version: {version!r} (expected {SCHEMA_VERSION})"]
    for field in DATASET_ROW_FIELDS:
        if field not in row:
            errors.append(f"missing field: {field}")
    if errors:
        return errors
    if not _UUID_RE.fullmatch(str(row["decision_id"])):
        errors.append("decision_id must be a UUID")
    if not _ID_RE.fullmatch(str(row["tenant_id"] or "")):
        errors.append("tenant_id must be a bounded identifier")
    if not _DIGEST_RE.fullmatch(str(row["goal_sha256"] or "").lower()):
        errors.append("goal_sha256 must be a SHA-256 digest")
    _check_strategy(row["strategy"], errors)
    if row["outcome"] not in OUTCOMES:
        errors.append(f"outcome must be one of {sorted(OUTCOMES)}")
    if not isinstance(row["verified"], bool):
        errors.append("verified must be bool")
    if not isinstance(row["consent_to_learn"], bool):
        errors.append("consent_to_learn must be bool")
    if not isinstance(row["ts"], (int, float)) or isinstance(row["ts"], bool):
        errors.append("ts must be a number")
    if "goal" in row:
        errors.append("raw goal must never appear in a dataset row (privacy)")
    return errors


def breaking_changes(old_fields: dict[str, str], new_fields: dict[str, str]) -> list[str]:
    """Field সরানো বা type বদলানো = breaking; নতুন field যোগ করা নয়।"""
    changes: list[str] = []
    for name, old_type in old_fields.items():
        if name not in new_fields:
            changes.append(f"removed field: {name}")
        elif new_fields[name] != old_type:
            # int -> number widening compatible ধরা হয়
            if not (old_type == "int" and new_fields[name] == "number"):
                changes.append(f"type changed: {name} {old_type} -> {new_fields[name]}")
    return changes
