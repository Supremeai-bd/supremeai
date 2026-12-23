#!/usr/bin/env python3
"""Failure-trace intake — live-use feedback loop (issue #2373, ladder step 4).

বাংলা: লাইভ ব্যবহারে যেসব প্রম্পটে Tiny Brain ভুল plan দেয়, সেগুলোর
**সংশোধিত** trace এখানে জমা হয় (``failure_traces.jsonl``)। ৫০–১০০টা
জমলে একই Colab notebook দিয়ে retrain + Hugging Face push (README
"Failure feedback loop")।

Fail-closed contract (কোনো fabricated verification নয়):
- F2 schema পুরোটা মানতে হয় (``build_trace_dataset.validate_trace``);
- ``trace_id`` অবশ্যই ``failure:`` prefix-এ;
- ``provenance`` অবশ্যই ``failure_loop:`` দিয়ে শুরু (কোথা থেকে এসেছে তার নিশানা);
- ``consent_to_learn`` true ছাড়া কিছু যায় না (Brain-এর 403 consent gate-এর প্রতিচ্ছবি);
- duplicate ``trace_id`` যায় না।

CLI: ``python ingest_failure_trace.py record.json`` (record = একটি F2 trace object)
  বা ``python ingest_failure_trace.py`` → committed intake validate করে count দেখায়।
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from build_trace_dataset import DatasetError, validate_trace

DEFAULT_INTAKE = HERE / "failure_traces.jsonl"
TRACE_PREFIX = "failure:"
PROVENANCE_PREFIX = "failure_loop:"
#: README threshold: ৫০–১০০ corrected traces জমলেই retrain-এর জন্য প্রস্তুত।
MIN_TRACES_TO_RETRAIN = 50
MAX_TRACES_TO_RETRAIN = 100


def _validate_failure_trace(trace: dict[str, Any], where: str) -> None:
    validate_trace(trace, where)
    trace_id = trace.get("trace_id")
    if not (isinstance(trace_id, str) and trace_id.startswith(TRACE_PREFIX)):
        raise DatasetError(f"{where}: failure traces must use trace_id prefix {TRACE_PREFIX!r}")
    provenance = trace.get("provenance")
    if not (isinstance(provenance, str) and provenance.startswith(PROVENANCE_PREFIX)):
        raise DatasetError(
            f"{where}: failure traces must carry provenance starting with {PROVENANCE_PREFIX!r}"
        )


def load_failure_traces(path: Path | str = DEFAULT_INTAKE) -> list[dict[str, Any]]:
    """Read + fail-closed validate the failure intake (missing/empty → [])."""
    source = Path(path)
    if not source.is_file():
        return []
    traces: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{source.name}:{line_number}"
        try:
            trace = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{where}: invalid JSON: {exc}") from exc
        if not isinstance(trace, dict):
            raise DatasetError(f"{where}: each intake line must be a JSON object")
        _validate_failure_trace(trace, where)
        trace_id = trace["trace_id"]
        if trace_id in seen:
            raise DatasetError(f"{where}: duplicate trace_id {trace_id!r}")
        seen.add(trace_id)
        traces.append(trace)
    return traces


def ingest(record: dict[str, Any], path: Path | str = DEFAULT_INTAKE) -> dict[str, Any]:
    """Validate one corrected failure record and append it to the intake."""
    _validate_failure_trace(record, "record")
    existing = load_failure_traces(path)
    if any(t["trace_id"] == record["trace_id"] for t in existing):
        raise DatasetError(f"record: duplicate trace_id {record['trace_id']!r}")
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def retrain_readiness(path: Path | str = DEFAULT_INTAKE) -> dict[str, Any]:
    """How close the intake is to the 50–100 retrain threshold (honest counts)."""
    count = len(load_failure_traces(path))
    return {
        "traces": count,
        "min_threshold": MIN_TRACES_TO_RETRAIN,
        "max_threshold": MAX_TRACES_TO_RETRAIN,
        "ready": MIN_TRACES_TO_RETRAIN <= count,
        "note": (
            "threshold met — run the shared Colab retrain + HF push"
            if count >= MIN_TRACES_TO_RETRAIN
            else f"{MIN_TRACES_TO_RETRAIN - count} more corrected traces needed"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Failure-trace intake (feedback loop)")
    parser.add_argument("record", nargs="?", help="JSON file with one corrected F2 trace to append")
    args = parser.parse_args(argv)
    try:
        if args.record:
            record = json.loads(Path(args.record).read_text(encoding="utf-8"))
            ingest(record)
            print(f"ingested {record['trace_id']}")
        status = retrain_readiness()
        print(json.dumps(status, ensure_ascii=False))
        return 0
    except (DatasetError, json.JSONDecodeError, OSError) as exc:
        print(f"failure-intake error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
