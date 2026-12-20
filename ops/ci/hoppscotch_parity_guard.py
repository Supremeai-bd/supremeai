#!/usr/bin/env python3
"""#1922: exact gateway YAML/export parity and curated collection coverage.

বাংলা মন্তব্য: curated collection-এ guest/edge/MCP request-ও আছে; সেগুলো মুছি না।
Canonical gateway operations সবগুলো থাকতে হবে, extra service requests বৈধ।
Run --write to regenerate only the JSON export; --check never writes files.
The tests/ci companion runs this check against committed artifacts in pytest.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
# বাংলা মন্তব্য: #2567 মাইগ্রেশন api-schemas/ → config/api-schemas/ সরিয়েছে; গার্ড পাথ আপডেট করা হলো।
SPEC = Path("config/api-schemas/gateway.openapi.yaml")
EXPORT = Path("config/api-schemas/hoppscotch/gateway.openapi.json")
COLLECTION = Path("config/api-schemas/hoppscotch/supremeai_gateway_collection.json")
METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def requests(folder: dict):
    # বাংলা মন্তব্য: nested folders-সহ coverage; malformed shape fail-closed।
    if not isinstance(folder, dict):
        raise ValueError("collection folder must be an object")
    rows, children = folder.get("requests", []), folder.get("folders", [])
    if not isinstance(rows, list) or not isinstance(children, list):
        raise ValueError("collection requests/folders must be arrays")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("collection request must be an object")
        yield row
    for child in children:
        yield from requests(child)


def check(root: Path = ROOT, *, write: bool = False) -> list[str]:
    spec = yaml.safe_load((root / SPEC).read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        raise ValueError("canonical specification must contain paths")
    # বাংলা মন্তব্য: typed JSON comparison-এ true বনাম 1 বা null বনাম [] লুকায় না।
    canonical = json.dumps(spec, sort_keys=True, ensure_ascii=False)
    if write:
        (root / EXPORT).write_text(
            json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    exported = json.loads((root / EXPORT).read_text(encoding="utf-8"))
    problems = []
    if canonical != json.dumps(exported, sort_keys=True, ensure_ascii=False):
        problems.append("OpenAPI export differs from canonical YAML; run --write")
    collection = json.loads((root / COLLECTION).read_text(encoding="utf-8"))
    covered = {(r.get("method"), r.get("endpoint")) for r in requests(collection)}
    for path, operations in spec["paths"].items():
        if not isinstance(operations, dict):
            raise ValueError("canonical path item must be an object")
        for method in sorted(METHODS.intersection(operations)):
            if (method.upper(), "<<baseUrl>>" + path) not in covered:
                problems.append(f"collection missing {method.upper()} {path}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only check (default)")
    mode.add_argument(
        "--write",
        action="store_true",
        help="Regenerate JSON export, then check coverage",
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        problems = check(args.root, write=args.write)
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        print("ERROR: cannot parse/read gateway specification or collection")
        return 2
    for problem in problems:
        print("FAIL: " + problem)
    if problems:
        return 1
    print("PASS: exact gateway export parity and canonical operation coverage")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
