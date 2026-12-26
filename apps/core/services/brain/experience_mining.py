"""Session event log থেকে Tiny Brain experience/dataset mining।

বাংলা: `core.session_events` append-only log-এর event গুলোকে verified
experience record-এ রূপ দেয় — ঠিক `ExperienceRecordRequest`-এর shape-এ,
যাতে `experience_store.record()` সরাসরি খেতে পারে। তিনটে label source:

1. **turn outcome** — `turn/end` status (success/failure/partial);
2. **plan approve/reject** — Plan→Approve gate-এর সিদ্ধান্ত (label হিসেবে);
3. **fork pairs** — একই prefix থেকে branch হওয়া দুটো session-এর divergent
   outcome = preference pair (chosen vs rejected)।

সততা নিয়ম: goal বা outcome নেই এমন session চুপচাপ বাদ (label ছাড়া experience
নয়); verified শুধু তখনই, যখন payload-এ বৈধ sha256 evidence থাকে; dataset row-তে
raw goal কখনো যায় না (শুধু sha256 fingerprint — miner-এর privacy philosophy)।

Stdlib-only — isolated Tiny Brain image-এও চলবে।
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

try:  # package import (monorepo) / top-level import (isolated brain image)
    from .dataset_schema import SCHEMA_VERSION, validate_dataset_row, validate_experience_record
except ImportError:  # pragma: no cover - isolated runtime path
    from dataset_schema import SCHEMA_VERSION, validate_dataset_row, validate_experience_record  # type: ignore[no-redef]

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
_DIGEST_RE = re.compile(r"^[a-fA-F0-9]{64}$")
_EVIDENCE_KINDS = frozenset({"test", "metric", "user_acceptance", "external_observation"})

_SUCCESS_WORDS = frozenset({"success", "ok", "completed", "done", "succeeded"})
_FAILURE_WORDS = frozenset({"failure", "fail", "failed", "error", "rejected"})
_PARTIAL_WORDS = frozenset({"partial", "timeout", "timed_out"})


def _as_dict(event: Any) -> dict[str, Any]:
    if isinstance(event, Mapping):
        payload = event.get("payload") or {}
        return {
            "session_id": str(event.get("session_id") or ""),
            "seq": int(event.get("seq") or 0),
            "type": str(event.get("type") or ""),
            "payload": dict(payload) if isinstance(payload, Mapping) else {},
            "ts": float(event.get("ts") or 0.0),
        }
    payload = getattr(event, "payload", {}) or {}
    return {
        "session_id": str(getattr(event, "session_id", "") or ""),
        "seq": int(getattr(event, "seq", 0) or 0),
        "type": str(getattr(event, "type", "") or ""),
        "payload": dict(payload) if isinstance(payload, Mapping) else {},
        "ts": float(getattr(event, "ts", 0.0) or 0.0),
    }


def _group_sessions(events: Any) -> dict[str, list[dict[str, Any]]]:
    if isinstance(events, Mapping):
        grouped: dict[str, list[dict[str, Any]]] = {}
        for sid, seq in events.items():
            grouped[str(sid)] = sorted((_as_dict(e) for e in seq), key=lambda e: e["seq"])
        return grouped
    grouped = {}
    for e in events:
        d = _as_dict(e)
        grouped.setdefault(d["session_id"], []).append(d)
    for seq in grouped.values():
        seq.sort(key=lambda e: e["seq"])
    return grouped


def _bounded_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if _ID_RE.fullmatch(text) else None


def _goal(events: Sequence[dict[str, Any]]) -> str:
    for e in events:
        if e["type"] in {"turn/start", "goal/set", "session/start"}:
            for key in ("goal", "task", "text", "prompt"):
                value = str(e["payload"].get(key) or "").strip()
                if value:
                    return value[:12_000]
    return ""


def _tenant(events: Sequence[dict[str, Any]]) -> str:
    for e in events:
        tenant = _bounded_id(e["payload"].get("tenant_id"))
        if tenant:
            return tenant
    return "anonymous"


def _strategy(events: Sequence[dict[str, Any]], session_id: str) -> dict[str, Any]:
    steps: list[str] = []
    key: str | None = None
    for e in events:
        if key is None:
            key = _bounded_id(e["payload"].get("strategy_key"))
        if e["type"].startswith("tool/"):
            for field in ("tool", "name", "tool_name", "id"):
                step = _bounded_id(e["payload"].get(field))
                if step and step not in steps:
                    steps.append(step)
                    break
        if len(steps) >= 8:
            break
    if key is None:
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:12]
        key = f"mined-{digest}"
    return {"key": key, "steps": steps[:8]}


def _outcome(events: Sequence[dict[str, Any]]) -> tuple[str | None, dict[str, Any]]:
    """(outcome, end_payload) — outcome না থাকলে (None, {})।"""
    end_payload: dict[str, Any] = {}
    plan_rejected = False
    plan_approved = False
    for e in events:
        if e["type"] == "turn/end":
            end_payload = e["payload"]
        elif e["type"].startswith("plan/"):
            if "reject" in e["type"]:
                plan_rejected = True
            elif "approve" in e["type"]:
                plan_approved = True
    status = str(end_payload.get("status") or end_payload.get("outcome") or "").lower()
    if status in _SUCCESS_WORDS:
        return "success", end_payload
    if status in _FAILURE_WORDS:
        return "failure", end_payload
    if status in _PARTIAL_WORDS:
        return "partial", end_payload
    if plan_rejected:
        return "failure", end_payload
    if plan_approved:
        return "partial", end_payload
    return None, end_payload


def _evidence(payload: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = payload.get("verification_evidence")
    if not isinstance(raw, list):
        return []
    safe: list[dict[str, str]] = []
    for item in raw[:8]:
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or "")
        reference = _bounded_id(item.get("reference"))
        digest = str(item.get("sha256") or "").lower()
        if kind in _EVIDENCE_KINDS and reference and _DIGEST_RE.fullmatch(digest):
            safe.append({"kind": kind, "reference": reference, "sha256": digest})
    return safe


def mine_experience_records(events: Any, *, strict: bool = False) -> list[dict[str, Any]]:
    """Session events → ExperienceRecordRequest-সামঞ্জস্য record তালিকা।

    Goal বা outcome ছাড়া session বাদ যায় (label নেই = experience নয়);
    অবৈধ record `strict` ছাড়া বাদ, strict হলে ValueError।
    """
    records: list[dict[str, Any]] = []
    for session_id in sorted(_group_sessions(events)):
        seq = _group_sessions(events)[session_id] if False else None  # placeholder (rewritten below)
        del seq
        break
    grouped = _group_sessions(events)
    for session_id in sorted(grouped):
        seq = grouped[session_id]
        goal = _goal(seq)
        outcome, end_payload = _outcome(seq)
        if not goal or outcome is None:
            continue
        strategy = _strategy(seq, session_id)
        evidence = _evidence(end_payload)
        verified = bool(evidence) and outcome in {"success", "failure"}
        consent = any(
            isinstance(e["payload"].get("consent_to_learn"), bool) and e["payload"]["consent_to_learn"]
            for e in seq
        )
        verified_by = _bounded_id(end_payload.get("verified_by")) or "session_miner"
        max_seq = max((e["seq"] for e in seq), default=0)
        decision_id = str(
            uuid.uuid5(uuid.NAMESPACE_OID, f"{session_id}:{max_seq}:{strategy['key']}:{outcome}")
        )
        record = {
            "decision_id": decision_id,
            "tenant_id": _tenant(seq),
            "goal": goal,
            "strategy": strategy,
            "outcome": outcome,
            "consent_to_learn": consent,
            "verified": verified,
            "verified_by": verified_by,
            "verification_evidence": evidence if verified else [],
        }
        errors = validate_experience_record(record)
        if errors:
            if strict:
                raise ValueError(f"session {session_id}: {errors}")
            continue
        records.append(record)
    return records


def persistence_ready(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """`experience_store.record()` খেতে প্রস্তুত subset: consent + schema-valid।"""
    return [
        r for r in records
        if r.get("consent_to_learn") and not validate_experience_record(r)
    ]


def extract_plan_labels(events: Any) -> list[dict[str, Any]]:
    """Plan approve/reject সিদ্ধান্তগুলো label হিসেবে তোলে।"""
    labels: list[dict[str, Any]] = []
    for session_id, seq in sorted(_group_sessions(events).items()):
        steps: list[str] = []
        for e in seq:
            if e["type"].startswith("plan/"):
                raw_steps = e["payload"].get("steps")
                if isinstance(raw_steps, list):
                    for s in raw_steps:
                        if isinstance(s, Mapping):
                            step = _bounded_id(s.get("tool") or s.get("name") or s.get("title"))
                            if step and step not in steps:
                                steps.append(step)
                if "reject" in e["type"] or "approve" in e["type"]:
                    labels.append({
                        "session_id": session_id,
                        "decision": "rejected" if "reject" in e["type"] else "approved",
                        "reason": str(e["payload"].get("reason") or "")[:200],
                        "steps": steps[:8],
                        "ts": e["ts"],
                    })
    return labels


def _signature(event: dict[str, Any]) -> tuple[str, str]:
    return event["type"], json.dumps(event["payload"], sort_keys=True, ensure_ascii=False)


def extract_preference_pairs(events: Any) -> list[dict[str, Any]]:
    """Fork branch pair: একই prefix, divergent outcome → chosen/rejected।"""
    grouped = _group_sessions(events)
    pairs: list[dict[str, Any]] = []
    ids = sorted(grouped)
    for i, a_id in enumerate(ids):
        for b_id in ids[i + 1:]:
            a_seq, b_seq = grouped[a_id], grouped[b_id]
            prefix = 0
            for ea, eb in zip(a_seq, b_seq, strict=False):
                if _signature(ea) != _signature(eb):
                    break
                prefix += 1
            if prefix == 0:
                continue
            a_outcome, _ = _outcome(a_seq)
            b_outcome, _ = _outcome(b_seq)
            if {a_outcome, b_outcome} != {"success", "failure"}:
                continue
            chosen_id, rejected_id = (a_id, b_id) if a_outcome == "success" else (b_id, a_id)
            pairs.append({
                "prefix_len": prefix,
                "chosen_session": chosen_id,
                "rejected_session": rejected_id,
                "chosen": _strategy(grouped[chosen_id], chosen_id),
                "rejected": _strategy(grouped[rejected_id], rejected_id),
            })
    return pairs


def _canonical_jsonl(rows: Sequence[dict[str, Any]]) -> bytes:
    lines = [json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":")) for r in rows]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")


def dataset_manifest(train: Sequence[dict[str, Any]], eval_rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "n_train": len(train),
        "n_eval": len(eval_rows),
        "train_sha256": hashlib.sha256(_canonical_jsonl(train)).hexdigest(),
        "eval_sha256": hashlib.sha256(_canonical_jsonl(eval_rows)).hexdigest(),
    }


def verify_dataset(
    train: Sequence[dict[str, Any]],
    eval_rows: Sequence[dict[str, Any]],
    manifest: Mapping[str, Any],
) -> bool:
    """Manifest-এর সাথে মিললে True — tamper/corruption হলে False (silent নয়, caller সিদ্ধান্ত নেবে)।"""
    expected = dataset_manifest(train, eval_rows)
    return (
        manifest.get("schema_version") == expected["schema_version"]
        and manifest.get("n_train") == expected["n_train"]
        and manifest.get("n_eval") == expected["n_eval"]
        and manifest.get("train_sha256") == expected["train_sha256"]
        and manifest.get("eval_sha256") == expected["eval_sha256"]
    )


def build_training_dataset(
    events: Any, *, eval_fraction: float = 0.2
) -> dict[str, Any]:
    """Events → privacy-minimized JSONL rows (time-split) + integrity manifest।

    Row-তে raw goal থাকে না — শুধু goal_sha256। Eval = সর্বশেষ ভাগ (সময়ের দিক
    দিয়ে), যাতে ভবিষ্যতের session দিয়ে মাপা যায় (miner-এর leakage-নিরাপদ নীতি)।
    """
    if not 0.0 < eval_fraction < 1.0:
        raise ValueError("eval_fraction must be in (0, 1)")
    grouped = _group_sessions(events)
    records = mine_experience_records(grouped)
    ts_by_decision: dict[str, float] = {}
    for record in records:
        # decision_id থেকে session খুঁজতে seq-এর শেষ event ts ব্যবহার করি
        ts_by_decision[record["decision_id"]] = 0.0
    # ts পুনর্নির্ধারণ: একই mining logic দিয়ে session অনুযায়ী ম্যাপ
    for session_id, seq in grouped.items():
        outcome, _ = _outcome(seq)
        if outcome is None or not _goal(seq):
            continue
        strategy = _strategy(seq, session_id)
        max_seq = max((e["seq"] for e in seq), default=0)
        did = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{session_id}:{max_seq}:{strategy['key']}:{outcome}"))
        ts_by_decision[did] = seq[-1]["ts"] if seq else 0.0
    rows: list[dict[str, Any]] = []
    for record in records:
        row = {
            "schema_version": SCHEMA_VERSION,
            "decision_id": record["decision_id"],
            "tenant_id": record["tenant_id"],
            "goal_sha256": hashlib.sha256(record["goal"].encode("utf-8")).hexdigest(),
            "strategy": record["strategy"],
            "outcome": record["outcome"],
            "verified": record["verified"],
            "consent_to_learn": record["consent_to_learn"],
            "ts": ts_by_decision.get(record["decision_id"], 0.0),
        }
        errors = validate_dataset_row(row)
        if errors:
            raise ValueError(f"mined dataset row invalid: {errors}")
        rows.append(row)
    rows.sort(key=lambda r: (r["ts"], r["decision_id"]))
    n_eval = int(len(rows) * eval_fraction)
    if len(rows) >= 2 and n_eval == 0:
        n_eval = 1
    eval_rows = rows[len(rows) - n_eval:] if n_eval else []
    train_rows = rows[: len(rows) - n_eval] if n_eval else rows
    return {"train": train_rows, "eval": eval_rows, "manifest": dataset_manifest(train_rows, eval_rows)}


def to_jsonl(rows: Sequence[dict[str, Any]]) -> str:
    """Canonical JSONL text (manifest hash-এর একই রূপ)।"""
    return _canonical_jsonl(rows).decode("utf-8")
