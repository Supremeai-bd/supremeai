#!/usr/bin/env python3
"""Private-side quarantine intake for public knowledge-share packets (Phase 4).

# বাংলা মন্তব্য: supremeai-public/knowledge-share/*.json থেকে প্যাকেট পড়ে
# যাচাই (size, flat kebab-case path, schema, secret-scan, duplicate SHA-256)
# করে private knowledge-inbox/public/ quarantine-এ সংরক্ষণ করে।
# কখনোই auto-promote বা code execute করে না — সবসময় parse-as-data।
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_PACKET_BYTES = 16384
KEBAB_JSON_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.json$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
ALLOWED_PROVENANCE_REPO = "Supremeai-bd/supremeai-public"

REQUIRED_FIELDS = (
    "agent_name",
    "domain",
    "topic",
    "insight",
    "pitfalls",
    "reusable_pattern",
    "touched_files",
    "source",
    "confidence",
    "provenance",
)

NON_EMPTY_STR_FIELDS = (
    "agent_name",
    "domain",
    "topic",
    "insight",
    "reusable_pattern",
    "source",
)

# বাংলা মন্তব্য: secret/credential লিক ঠেকাতে deterministic regex স্ক্যান
SECRET_RE = re.compile(
    r"(?:"
    r"ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|gho_[A-Za-z0-9]{20,}"
    r"|sk-[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z\-_]{35}"
    r"|xox[baprs]-[0-9A-Za-z\-]{10,}"
    r"|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
    r")"
)


def validate_packet_bytes(filename: str, raw: bytes) -> tuple[bool, list[str], dict[str, Any] | None]:
    """Validate a single packet file's name, size, JSON schema, and secret hygiene."""
    errors: list[str] = []

    if not KEBAB_JSON_RE.match(filename):
        errors.append(f"invalid_filename:{filename}")
        return False, errors, None

    if len(raw) > MAX_PACKET_BYTES:
        errors.append(f"exceeds_max_bytes:{len(raw)}>{MAX_PACKET_BYTES}")
        return False, errors, None

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"invalid_utf8:{exc}")
        return False, errors, None

    if SECRET_RE.search(text):
        errors.append("secret_pattern_detected")
        return False, errors, None

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        errors.append(f"invalid_json:{exc.msg}")
        return False, errors, None

    if not isinstance(data, dict):
        errors.append("root_not_object")
        return False, errors, None

    for field in REQUIRED_FIELDS:
        if field not in data:
            errors.append(f"missing_field:{field}")

    for field in NON_EMPTY_STR_FIELDS:
        if field in data:
            val = data[field]
            if not isinstance(val, str) or not val.strip():
                errors.append(f"invalid_string:{field}")

    if "confidence" in data:
        conf = data["confidence"]
        valid_num = isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1
        valid_str = isinstance(conf, str) and bool(conf.strip())
        if not (valid_num or valid_str):
            errors.append("invalid_confidence")

    if "provenance" in data:
        prov = data["provenance"]
        if not isinstance(prov, dict):
            errors.append("invalid_provenance:not_object")
        else:
            extra = set(prov.keys()) - {"created_at", "repo"}
            if extra:
                errors.append(f"invalid_provenance:extra_keys={sorted(extra)}")
            created = prov.get("created_at")
            if not isinstance(created, str) or not DATE_RE.match(created):
                errors.append("invalid_provenance:created_at")
            if prov.get("repo") != ALLOWED_PROVENANCE_REPO:
                errors.append("invalid_provenance:repo")

    return len(errors) == 0, errors, data if not errors else None


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def run_intake(
    source_dir: Path,
    inbox_dir: Path,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Quarantine-intake valid packets from source_dir into inbox_dir with SHA-256 receipt."""
    receipt_path = inbox_dir / "receipt.json"
    existing_receipt: dict[str, Any] = {}
    if receipt_path.is_file():
        try:
            existing_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except Exception:
            existing_receipt = {}

    known_hashes: dict[str, str] = dict(existing_receipt.get("packets", {}))
    accepted: list[str] = []
    skipped_duplicate: list[str] = []
    rejected: dict[str, list[str]] = {}

    if not source_dir.is_dir():
        return {
            "status": "error",
            "error": f"source_dir_not_found:{source_dir}",
            "accepted": [],
            "skipped_duplicate": [],
            "rejected": {},
        }

    for entry in sorted(source_dir.iterdir()):
        if entry.is_symlink():
            rejected[entry.name] = ["symlink_forbidden"]
            continue
        if entry.is_dir():
            rejected[entry.name] = ["subdirectory_forbidden"]
            continue

        raw = entry.read_bytes()
        ok, errs, _ = validate_packet_bytes(entry.name, raw)
        if not ok:
            rejected[entry.name] = errs
            continue

        digest = sha256_bytes(raw)
        if known_hashes.get(entry.name) == digest:
            skipped_duplicate.append(entry.name)
            continue

        known_hashes[entry.name] = digest
        accepted.append(entry.name)
        if not dry_run:
            inbox_dir.mkdir(parents=True, exist_ok=True)
            (inbox_dir / entry.name).write_bytes(raw)

    summary = {
        "status": "ok",
        "dry_run": dry_run,
        "auto_promoted": 0,
        "source_dir": str(source_dir),
        "inbox_dir": str(inbox_dir),
        "accepted_count": len(accepted),
        "skipped_duplicate_count": len(skipped_duplicate),
        "rejected_count": len(rejected),
        "accepted": accepted,
        "skipped_duplicate": skipped_duplicate,
        "rejected": rejected,
    }

    if not dry_run:
        inbox_dir.mkdir(parents=True, exist_ok=True)
        receipt_payload = {
            "schema_version": 1,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "promotion_policy": "human_only_zero_auto_promote",
            "packets": dict(sorted(known_hashes.items())),
        }
        receipt_path.write_text(
            json.dumps(receipt_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quarantine intake for public knowledge-share packets.")
    parser.add_argument("--source", type=Path, required=True, help="Path to supremeai-public/knowledge-share")
    parser.add_argument(
        "--inbox",
        type=Path,
        default=Path("knowledge-inbox/public"),
        help="Target quarantine directory (default: knowledge-inbox/public)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate without writing files")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any packet is rejected")
    args = parser.parse_args(argv)

    result = run_intake(args.source, args.inbox, dry_run=args.dry_run)
    print(
        json.dumps(
            {
                "status": result["status"],
                "dry_run": result.get("dry_run"),
                "auto_promoted": result.get("auto_promoted", 0),
                "accepted_count": result.get("accepted_count", 0),
                "skipped_duplicate_count": result.get("skipped_duplicate_count", 0),
                "rejected_count": result.get("rejected_count", 0),
                "rejected": result.get("rejected", {}),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    if result["status"] != "ok":
        return 1
    if args.strict and result.get("rejected_count", 0) > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
