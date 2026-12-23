"""Best-only knowledge selector → Tiny Brain ingestion slice (Issue #5).

# বাংলা মন্তব্য: reviewer-promoted knowledge pool থেকে শুধুমাত্র সেরা
# (best-only) records বাছাই করে Tiny Brain-এর ingestion candidate slice
# তৈরি করে। ফিল্টার চেইন (ক্রম অনুযায়ী): status gate → confidence gate →
# schema gate → secret-scan → dedup (SHA-256) → domain-diversity cap →
# deterministic ranking → max-N।
#
# Fail-closed নীতি:
#   * `status` যাচাই না হলে কোনো record pass করে না (শুধু reviewer-promoted)।
#   * confidence অনুপস্থিত/অবৈধ হলে reject — অনুমান করে value নেয় না।
#   * আউটপুট রেকর্ড সবসময় `status="candidate"` — কখনো `trusted` লেখে না;
#     trusted promotion শুধু governed gate-এ (verifiedBy সহ) হবে।
#   * কিছুই silently drop হয় না — প্রতিটি reject-এর সৎ কারণ সামারিতে আসে।
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

# বাংলা: secret hygiene regex reuse — intake lane-এর সাথে এক নীতি, এক প্যাটার্ন।
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops.ci.knowledge_inbox_intake import SECRET_RE

DEFAULT_MIN_CONFIDENCE = 0.7
DEFAULT_DOMAIN_CAP = 3
DEFAULT_MAX_SELECTED = 10

# বাংলা: best-only মানে শুধু reviewer-promoted; pending_verification/quarantined
# কিছুই এখানে আসবে না — অজানা status fail-closed ভাবে reject হবে।
ALLOWED_STATUSES = ("promoted",)
OUTPUT_RECORD_STATUS = "candidate"
SELECTOR_ID = "ops.knowledge.best_only_selector v1"

# বাংলা: এই টেক্সট-ফিল্ডগুলো ছাড়া জ্ঞান রেকর্ড Tiny Brain-এর কাজে লাগে না।
REQUIRED_TEXT_FIELDS = ("domain", "topic", "insight", "reusable_pattern", "source")

DEDUP_SEP = "\x1f"  # বাংলা: unit separator — ফিল্ড জোড়া ভেঙে ভুল key তৈরি আটকায়


def _dedup_key(record: Mapping[str, Any]) -> str:
    """domain+topic+insight থেকে deterministic SHA-256 key (idempotency)।"""
    joined = DEDUP_SEP.join(
        str(record.get(field, "")).strip().lower() for field in ("domain", "topic", "insight")
    )
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _secret_hit(record: Mapping[str, Any]) -> str | None:
    """required text ফিল্ডগুলোতে secret/credential প্যাটার্ন খোঁজে; পেলে ফিল্ডনাম।"""
    for field in REQUIRED_TEXT_FIELDS:
        value = record.get(field)
        if isinstance(value, str) and SECRET_RE.search(value):
            return field
    return None


def select_best(
    records: Iterable[Mapping[str, Any]],
    *,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    domain_cap: int = DEFAULT_DOMAIN_CAP,
    max_selected: int = DEFAULT_MAX_SELECTED,
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, Any]]:
    """Promoted pool থেকে best-only রেকর্ড বাছাই করে।

    Returns:
        (selected, rejected_reason->count, summary) — rejected ম্যাপ হলো
        সৎ অডিট ট্রেইল: কোন কারণে কয়টা বাদ গেল তা নীরবে হারায় না।
    """
    eligible: list[tuple[float, str, str, Mapping[str, Any]]] = []
    rejected: dict[str, int] = {}
    considered = 0
    seen_keys: set[str] = set()

    def _reject(reason: str) -> None:
        rejected[reason] = rejected.get(reason, 0) + 1

    for record in records:
        considered += 1
        if not isinstance(record, Mapping):
            _reject("invalid_type")
            continue

        status = record.get("status")
        if not isinstance(status, str) or status not in ALLOWED_STATUSES:
            _reject("status_not_promoted")
            continue

        confidence = record.get("confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            _reject("confidence_invalid")
            continue
        confidence = float(confidence)
        if not 0.0 <= confidence <= 1.0:
            _reject("confidence_invalid")
            continue
        if confidence < min_confidence:
            _reject("confidence_below_threshold")
            continue

        if not all(_is_nonempty_str(record.get(field)) for field in REQUIRED_TEXT_FIELDS):
            _reject("missing_fields")
            continue

        secret_field = _secret_hit(record)
        if secret_field is not None:
            _reject("secret_detected")
            continue

        key = _dedup_key(record)
        if key in seen_keys:
            _reject("duplicate")
            continue
        seen_keys.add(key)

        # বাংলা: deterministic অর্ডারিং — (confidence desc, topic, source)।
        eligible.append(
            (
                -confidence,
                str(record.get("topic", "")).strip().lower(),
                str(record.get("source", "")).strip().lower(),
                record,
            )
        )

    eligible.sort(key=lambda item: item[:3])

    selected: list[dict[str, Any]] = []
    domain_counts: dict[str, int] = {}
    for index, (_, _, _, record) in enumerate(eligible):
        domain = str(record.get("domain", "")).strip().lower()
        if domain_counts.get(domain, 0) >= domain_cap:
            _reject("domain_cap")
            continue
        domain_counts[domain] = domain_counts.get(domain, 0) + 1
        selected.append(_to_candidate(record, _dedup_key(record)))
        if len(selected) >= max_selected:
            # বাংলা: আরো eligible বাকি থাকলে সৎভাবে জানানো হবে — নীরবে নয়।
            if index + 1 < len(eligible):
                _reject("max_selected")
            break

    summary = {
        "selector": SELECTOR_ID,
        "considered": considered,
        "selected": len(selected),
        "rejected": dict(sorted(rejected.items())),
        "params": {
            "min_confidence": min_confidence,
            "domain_cap": domain_cap,
            "max_selected": max_selected,
        },
    }
    return selected, rejected, summary


def _to_candidate(record: Mapping[str, Any], content_sha256: str) -> dict[str, Any]:
    """নির্বাচিত রেকর্ড → Tiny Brain ingestion candidate (fail-closed shape)।"""
    candidate: dict[str, Any] = {
        "kind": "tiny_brain_knowledge_candidate",
        "status": OUTPUT_RECORD_STATUS,
        "content_sha256": content_sha256,
        "selected_by": SELECTOR_ID,
    }
    for field in REQUIRED_TEXT_FIELDS:
        candidate[field] = str(record.get(field, "")).strip()
    candidate["confidence"] = float(record.get("confidence", 0.0))  # type: ignore[arg-type]
    return candidate


def build_tiny_brain_slice(selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Selected candidates → JSONL-serializable slice (identity + validation)।"""
    for record in selected:
        if record.get("status") != OUTPUT_RECORD_STATUS:
            raise ValueError("slice records must stay fail-closed candidates")
    return selected


def load_rows(path: Path) -> list[dict[str, Any]]:
    """JSON single-object, JSON array, অথবা JSONL — তিন ফরম্যাটই নেয়।

    বাংলা: single-object packet (যেমন `ops/ci/knowledge_share/tiny-brain-#4.json`)
    একটাই record — এই ফরম্যাট আগে বাদ পড়লে বাস্তব knowledge-share ফাইল CLI-তে
    ব্যর্থ হতো। JSONL-এর সাথে পার্থক্য করা হয় পুরো টেক্সট parse করে: সফল dict হলে
    single object, ব্যর্থ হলে per-line JSONL।
    """
    raw = path.read_text(encoding="utf-8")
    text = raw.strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("expected a JSON array of records")
        return [row for row in data if isinstance(row, dict)]
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None  # বাংলা: multi-line JSONL — নিচে per-line parse হবে
        if isinstance(data, dict):
            return [data]
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise TypeError(f"line {line_no}: expected a JSON object per line")
        rows.append(row)
    return rows


def write_slice(selected: list[dict[str, Any]], out_path: Path) -> int:
    """Candidate slice JSONL আকারে লেখে; ফাঁকা হলে খালি ফাইল (সৎ আউটপুট)।"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for record in selected:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return len(selected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Best-only selector: promoted knowledge → Tiny Brain candidate slice (Refs #5)"
    )
    parser.add_argument("--from", dest="src", required=True, help="promoted records file (JSON object, array or JSONL)")
    parser.add_argument("--out", dest="out", required=True, help="output slice path (.jsonl)")
    parser.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    parser.add_argument("--domain-cap", type=int, default=DEFAULT_DOMAIN_CAP)
    parser.add_argument("--max-selected", type=int, default=DEFAULT_MAX_SELECTED)
    args = parser.parse_args(argv)

    rows = load_rows(Path(args.src))
    selected, _, summary = select_best(
        rows,
        min_confidence=args.min_confidence,
        domain_cap=args.domain_cap,
        max_selected=args.max_selected,
    )
    written = write_slice(selected, Path(args.out))
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    print(f"[best-only] selected={summary['selected']} written={written} out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
