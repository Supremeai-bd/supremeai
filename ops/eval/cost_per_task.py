#!/usr/bin/env python3
"""scripts/eval/cost_per_task.py — Aggregate cost per successful task from telemetry (#1363, AIQ-090).

CONTRACT:
  - Offline, stdlib only; no live telemetry/DB/billing integration.
  - Each row is an attempt with incremental cost/counters (not cumulative totals).
    Legacy status/cost_usd/tokens_input/output and durable success/actual_cost/
    estimated_cost/input_tokens/output_tokens are supported.
  - Group by (tenant_id, task_id), otherwise (tenant_id, request_id). IDs must
    identify ONE logical task including its retries; session/type never group.
    Missing tenant means an input-local namespace: caller MUST tenant-scope a
    feed before omitting tenant_id. Missing task/request IDs remain independent.
  - Explicit event_id/attempt_id dedup within a tenant; conflicting duplicate
    evidence is rejected. No attempt ID means no speculative deduplication.
  - Primary KPI = ALL spend / logical successful outcomes. Separate successful
    attempt-only average is provided. A logical task succeeds if any attempt does.
    per_task retains successful tasks only, with all their attempts' overhead.
  - Missing cost/denominator is JSON null, NOT free. Actual zero beats estimates;
    estimated_attempts/cost_basis label estimates. known_cost_usd is partial spend.
    Token pricing requires an explicit price (zero allowed); no invented default.
    tool_cost_usd, when supplied, must be incremental and NOT included in base cost.
  - Invalid/negative/nonfinite numeric evidence fails closed; no raw values logged.
  - Output summary + per_task; CLI exit 0 success, 2 input/schema error.

Task telemetry record schema (all fields optional):
  {
    "task_id": str,
    "status": "success" | "failed" | "completed" | ...,
    "cost_usd": float,
    "tokens_input": int,
    "tokens_output": int,
    "retries": int,
    "tool_calls": int,
    "model_fallbacks": int,
    "duration_ms": int,
    "task_type": str
  }
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from typing import Any

SUCCESS_STATUSES = {"success", "completed", "ok", "done", "passed"}
FAILED_STATUSES = {"failed", "error", "timeout", "cancelled", "canceled"}


def _number(value: Any, *, count: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("invalid numeric evidence")
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError("invalid numeric evidence") from exc
    if not math.isfinite(number) or number < 0 or (count and not number.is_integer()):
        raise ValueError("invalid numeric evidence")
    return number


def _identifier(value: Any) -> str | None:
    if value is None:
        return None
    if type(value) not in (str, int):
        raise ValueError("invalid task identity")
    text = str(value)
    if not text or len(text) > 256:
        raise ValueError("invalid task identity")
    return text


def is_success(rec: dict[str, Any]) -> bool | None:
    value = rec.get("success")
    if value is not None:
        if not isinstance(value, bool):
            raise ValueError("success must be a boolean")
        return value
    status = rec.get("status")
    if status is not None and not isinstance(status, str):
        raise ValueError("invalid status")
    status = (status or "").strip().lower()
    return (
        True
        if status in SUCCESS_STATUSES
        else False
        if status in FAILED_STATUSES
        else None
    )


def _cost(rec: dict[str, Any], price: float | None) -> tuple[float | None, str, float]:
    tool_cost = _number(rec.get("tool_cost_usd", 0))
    # বাংলা মন্তব্য: actual zero বৈধ; missing actual হলেই estimate নেওয়া যায়।
    for field, basis in (
        ("actual_cost", "actual"),
        ("cost_usd", "actual"),
        ("estimated_cost", "estimated"),
    ):
        if rec.get(field) is not None:
            amount = _number(rec[field])
            break
    else:
        if price is None or not all(
            rec.get(side + "_tokens") is not None
            or rec.get("tokens_" + side) is not None
            for side in ("input", "output")
        ):
            return None, "unknown", tool_cost
        amount = sum(_tokens(rec, side) for side in ("input", "output")) / 1000 * price
        basis = "estimated"
    # Explicit incremental tool cost only; tool_calls দিয়ে price অনুমান নয়।
    total = _number(amount + tool_cost)
    return total, basis, total


def _tokens(rec: dict[str, Any], side: str) -> int:
    value = rec.get(side + "_tokens")
    if value is None:
        value = rec.get("tokens_" + side)
    return int(_number(0 if value is None else value, count=True))


def task_cost(rec: dict[str, Any], cost_per_1k: float | None = None) -> float | None:
    price = None if cost_per_1k is None else _number(cost_per_1k)
    return _cost(rec, price)[0]


def _sum_cost(rows: list[dict[str, Any]]) -> float | None:
    if any(row["cost"] is None for row in rows):
        return None
    total = math.fsum(row["cost"] for row in rows)
    if not math.isfinite(total):
        raise ValueError("cost overflow")
    return round(total, 6)


def _attempt(rec: dict[str, Any], index: int, price: float | None) -> dict[str, Any]:
    tenant = _identifier(rec.get("tenant_id"))
    identity_field = next(
        (k for k in ("task_id", "request_id") if rec.get(k) is not None), None
    )
    identity = _identifier(rec[identity_field]) if identity_field else None
    group = (tenant, identity_field, identity) if identity_field else ("row", index)
    event_field = next(
        (k for k in ("event_id", "attempt_id") if rec.get(k) is not None), None
    )
    event = (
        (tenant, event_field, _identifier(rec[event_field])) if event_field else None
    )
    amount, basis, known_cost = _cost(rec, price)
    return {
        "group": group,
        "event": event,
        "task_id": identity,
        "success": is_success(rec),
        "cost": amount,
        "basis": basis,
        "known_cost": known_cost,
        "task_type": rec.get("task_type")
        if isinstance(rec.get("task_type"), str)
        else None,
        "tokens_input": _tokens(rec, "input"),
        "tokens_output": _tokens(rec, "output"),
        **{
            k: int(_number(0 if rec.get(k) is None else rec[k], count=True))
            for k in ("retries", "tool_calls", "model_fallbacks")
        },
    }


def aggregate(records: list[Any], cost_per_1k: float | None = None) -> dict[str, Any]:
    price = None if cost_per_1k is None else _number(cost_per_1k)
    groups: dict[tuple, list[dict[str, Any]]] = {}
    seen: dict[tuple, dict[str, Any]] = {}
    attempts: list[dict[str, Any]] = []
    duplicates = 0
    for index, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        if rec.get("feedback") and rec.get("success") is None and "status" not in rec:
            continue  # বাংলা মন্তব্য: feedback event কোনো inference attempt নয়।
        row = _attempt(rec, index, price)
        if row["event"] is not None:
            # Explicit attempt/event IDs ছাড়া identical-looking retries dedup নয়।
            # Missing logical ID-তে index-derived group dedup signature-এ নেই।
            signature = {
                k: v
                for k, v in row.items()
                if k != "group" or row["task_id"] is not None
            }
            if row["event"] in seen:
                if seen[row["event"]] != signature:
                    raise ValueError("conflicting duplicate attempt")
                duplicates += 1
                continue
            seen[row["event"]] = signature
        attempts.append(row)
        groups.setdefault(row["group"], []).append(row)

    successful = []
    successful_rows = []
    failed = unknown = 0
    for rows in groups.values():
        if any(row["success"] is True for row in rows):
            successful_rows.extend(rows)
            successful.append(
                {
                    "task_id": rows[0]["task_id"],
                    "cost_usd": _sum_cost(rows),
                    "task_type": rows[0]["task_type"],
                    **{
                        k: sum(row[k] for row in rows)
                        for k in ("retries", "tool_calls", "model_fallbacks")
                    },
                }
            )
        elif any(row["success"] is None for row in rows):
            unknown += 1
        else:
            failed += 1
    success_attempts = [row for row in attempts if row["success"] is True]
    total, success_attempt_cost = _sum_cost(attempts), _sum_cost(success_attempts)
    n_success = len(successful)
    bases = {row["basis"] for row in attempts}
    return {
        "total_tasks": len(groups),
        "successful_tasks": n_success,
        "failed_tasks": failed,
        "unknown_outcome_tasks": unknown,
        "total_attempts": len(attempts),
        "duplicate_attempts": duplicates,
        "success_rate": round(n_success / len(groups), 4)
        if groups and not unknown
        else None,
        "total_cost_usd": total,
        "known_cost_usd": _sum_cost([{"cost": row["known_cost"]} for row in attempts]),
        "unknown_cost_attempts": sum(row["cost"] is None for row in attempts),
        "estimated_attempts": sum(row["basis"] == "estimated" for row in attempts),
        "cost_basis": next(iter(bases))
        if len(bases) == 1
        else "mixed"
        if bases
        else "unknown",
        # All spend / logical successes includes failed retries AND failed-only tasks.
        "cost_per_successful_task_usd": round(total / n_success, 6)
        if total is not None and n_success and not unknown
        else None,
        "cost_per_successful_attempt_usd": round(
            success_attempt_cost / len(success_attempts), 6
        )
        if success_attempt_cost is not None and success_attempts
        else None,
        "total_tokens_input": sum(row["tokens_input"] for row in attempts),
        "total_tokens_output": sum(row["tokens_output"] for row in attempts),
        **{
            out: sum(row[key] for row in successful_rows)
            for out, key in (
                ("retry_overhead_on_successes", "retries"),
                ("tool_call_overhead_on_successes", "tool_calls"),
                ("model_fallback_overhead_on_successes", "model_fallbacks"),
            )
        },
        "cost_per_1k_tokens_usd": price,
        "per_task": successful,
    }


def _read_input(path: str | None) -> list[Any]:
    if path is None or path == "-":
        raw = sys.stdin.read()
    else:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    raw = raw.strip()
    if not raw:
        return []
    if raw.startswith("["):
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError("top-level JSON must be an array")
        return data
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        out.append(json.loads(line))
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Aggregate cost per successful task from telemetry"
    )
    p.add_argument(
        "--input", "-i", default=None, help="Input JSON/JSONL file (default stdin)"
    )
    p.add_argument(
        "--output", "-o", default=None, help="Output JSON report file (default stdout)"
    )
    p.add_argument(
        "--cost-per-1k",
        type=float,
        default=None,
        help="Explicit estimate per 1k tokens when cost evidence missing",
    )
    p.add_argument("--self-test", action="store_true", help="Run offline unit probes")
    args = p.parse_args(argv)

    if args.self_test:
        return _self_test()

    try:
        records = _read_input(args.input)
        report = aggregate(records, args.cost_per_1k)
    except (OSError, ValueError, OverflowError):
        print("ERROR: invalid/unreadable cost telemetry or price", file=sys.stderr)
        return 2

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
            f.write("\n")
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _self_test() -> int:
    recs = [
        {
            "task_id": "t1",
            "status": "success",
            "cost_usd": 0.05,
            "tokens_input": 100,
            "tokens_output": 50,
            "retries": 1,
            "tool_calls": 2,
            "model_fallbacks": 0,
        },
        {
            "task_id": "t2",
            "status": "failed",
            "cost_usd": 0.02,
            "tokens_input": 30,
            "tokens_output": 10,
            "retries": 3,
            "tool_calls": 1,
            "model_fallbacks": 1,
        },
        {
            "task_id": "t3",
            "status": "completed",
            "cost_usd": 0.10,
            "tokens_input": 200,
            "tokens_output": 80,
            "retries": 0,
            "tool_calls": 4,
            "model_fallbacks": 0,
        },
    ]
    r = aggregate(recs)
    assert r["total_tasks"] == 3  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert r["successful_tasks"] == 2  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert r["failed_tasks"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert abs(r["cost_per_successful_task_usd"] - 0.085) < 1e-9  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert r["retry_overhead_on_successes"] == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert r["tool_call_overhead_on_successes"] == 6  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    # token pricing fallback
    r2 = aggregate(
        [
            {
                "task_id": "t",
                "status": "success",
                "tokens_input": 1000,
                "tokens_output": 1000,
            }
        ],
        cost_per_1k=0.5,
    )
    assert abs(r2["cost_per_successful_task_usd"] - 1.0) < 1e-9  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    # empty input
    r3 = aggregate([])
    assert r3["total_tasks"] == 0 and r3["cost_per_successful_task_usd"] is None  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("[self-test] cost_per_task: all probes passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
