"""Verified Agent-to-Brain Continuous Teaching — ৪-গেট verification (issue #3306).

বাংলা: যেকোনো AI agent Tiny Brain-কে Teaching Packet পাঠাতে পারে (`/v1/brain/teach`),
কিন্তু কোনো এজেন্টই সরাসরি লাইভ Brain বদলাতে পারে না। প্রতিটি packet
quarantine-এ ঢুকে ৪টি deterministic gate পার হলেই `verified_live` হয়:

  Gate 1 — schema + length + secret/PII hygiene + dedup (fingerprint);
  Gate 2 — security/anti-poisoning (`router.is_destructive_task` +
           `security_policy.evaluate_security_assessment`, fail-closed);
  Gate 3 — beneficial proof: baseline `build_route_plan(goal)` weak ∧
           anti-overbroad (route-kind golden কেসের সাথে intent-সাংঘর্ষিক
           similarity ≥ 0.25 হলে REJECT) ∧ teacher trust-ladder;
  Gate 4 — promotion (caller নয়, এই মডিউল): verified experience row +
           teach-packet lifecycle row — demotion = experience store-এর
           বিদ্যমান failure≥success avoidance (export-time বাদ সহ)।

শুধু stdlib + brain-image dep (pydantic/fastapi caller-এ); কোনো network নয়।
Raw goal কোনোখানে persist হয় না — শুধু one-way fingerprint (store-এর
privacy-নীতি হুবহু)। রেফারেন্স: golden_eval.py (১২১ কেস), trusted_verifiers.py
(teacher trust-ladder), tiny_brain-distill (slow gear)।
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path
from typing import Any

if __package__ == "core.services.brain":
    from core.services.brain.router import build_route_plan, is_destructive_task
    from core.services.brain.security_policy import evaluate_security_assessment
    from core.services.brain.trusted_verifiers import trusted_verifier_allowlist
else:  # Isolated Docker image runs this file flat from /app.
    from router import build_route_plan, is_destructive_task
    from security_policy import evaluate_security_assessment
    from trusted_verifiers import trusted_verifier_allowlist

TEACH_CATEGORIES = frozenset({"planning", "multilingual_bn", "security", "routing", "tooling"})
MAX_GOAL_CHARS = 800
MAX_STEPS = 8
MAX_TEACHER_CHARS = 64
MAX_NOTE_CHARS = 400
#: Gate 3 — golden কেসের সাথে এই similarity-র ওপরে হলে intent-সাংঘর্ষিক মানেই overbroad।
GOLDEN_OVERLAP_THRESHOLD = 0.25
#: Gate 3 — প্রতি packet-এ যত golden কেস পরীক্ষা হবে (bounded, 512MB-বাজেট)।
GOLDEN_SAMPLE_CAP = 12
#: Gate 3 — baseline "weak" মানের রুল-ম্যাচ স্কোর সীমা।
WEAK_BASELINE_SCORE = 0.7

_BASELINE_PATH = Path(__file__).resolve().with_name("teaching_guard_baseline.json")

# বাংলা মন্তব্য: secret/credential hygiene — knowledge-share guard-এর একই নীতি,
# brain-image-এ stdlib-only সংকুচিত রূপ। ভুয়া-পজিটিভ কমাতে প্যাটার্নগুলো সুনির্দিষ্ট।
_SECRET_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"\b(?:password|passwd|secret|api[_-]?key|token)\s*[=:]\s*\S{8,}", re.IGNORECASE),
    re.compile(r"\bsb_(?:secret|publishable)_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b"),
    re.compile(r"\b(?:postgres|mysql|mongodb(?:\+srv)?)://[^\s:@]+:[^\s:@]+@"),
)
_PII_PATTERNS = (
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\+880\s?1[3-9]\d{8}\b|\b01[3-9]\d{8}\b"),
    re.compile(r"\b\d{10,13}\b(?=.*\bnid\b)|\bnid\b.{0,10}\b\d{10,13}\b", re.IGNORECASE),
)

_WORD_RE = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)


class TeachingPacketError(ValueError):
    """Gate-1 structural rejection — packet আকৃতিই ভুল (স্ট্যাটাস rejected)।"""


def _token_set(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").lower()))


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def load_golden_guard_cases() -> list[dict[str, Any]]:
    """Route-kind golden কেসগুলো মডিউল-পাশের baseline থেকে; ভাঙা ফাইল = খালি (গেট নিস্ক্রিয়, কখনো বিস্তৃত নয়)।"""
    try:
        data = json.loads(_BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cases = data.get("cases", []) if isinstance(data, dict) else []
    return [c for c in cases if isinstance(c, dict)] if isinstance(cases, list) else []


def normalize_teaching_packet(raw: dict[str, Any]) -> dict[str, Any]:
    """Gate 1-এর কাঠামো-অর্ধ — strict schema; ভাঙলে TeachingPacketError।"""
    if not isinstance(raw, dict):
        raise TeachingPacketError("packet must be a JSON object")
    teacher = str(raw.get("teacher_agent", "")).strip()
    if not (0 < len(teacher) <= MAX_TEACHER_CHARS and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", teacher)):
        raise TeachingPacketError("teacher_agent must be a bounded identifier")
    category = str(raw.get("category", "")).strip()
    if category not in TEACH_CATEGORIES:
        raise TeachingPacketError(f"category must be one of {sorted(TEACH_CATEGORIES)}")
    goal = str(raw.get("goal", "")).strip()
    if not goal:
        raise TeachingPacketError("goal must contain non-whitespace text")
    if len(goal) > MAX_GOAL_CHARS:
        raise TeachingPacketError(f"goal must be at most {MAX_GOAL_CHARS} chars")
    strategy_key = str(raw.get("strategy_key", "")).strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", strategy_key):
        raise TeachingPacketError("strategy_key must be a lowercase bounded identifier")
    raw_steps = raw.get("strategy_steps", [])
    if not isinstance(raw_steps, list) or not (1 <= len(raw_steps) <= MAX_STEPS):
        raise TeachingPacketError(f"strategy_steps must contain 1-{MAX_STEPS} items")
    steps: list[str] = []
    for step in raw_steps:
        text = str(step).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9:_-]{0,63}", text):
            raise TeachingPacketError(f"strategy step {step!r} must be a lowercase bounded identifier")
        steps.append(text)
    notes = str(raw.get("notes", "")).strip()
    if len(notes) > MAX_NOTE_CHARS:
        raise TeachingPacketError(f"notes must be at most {MAX_NOTE_CHARS} chars")
    evidence = raw.get("evidence", [])
    if not isinstance(evidence, list) or len(evidence) > 8:
        raise TeachingPacketError("evidence must be a list of at most 8 items")
    safe_evidence: list[dict[str, str]] = []
    for item in evidence:
        if not isinstance(item, dict):
            raise TeachingPacketError("evidence items must be objects")
        kind = str(item.get("kind", ""))
        if kind not in {"test", "metric", "user_acceptance", "external_observation"}:
            raise TeachingPacketError("evidence.kind outside the supported kinds")
        reference = str(item.get("reference", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}", reference):
            raise TeachingPacketError("evidence.reference must be a bounded identifier")
        digest = str(item.get("sha256", "")).lower()
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise TeachingPacketError("evidence.sha256 must be a SHA-256 digest")
        safe_evidence.append({"kind": kind, "reference": reference, "sha256": digest})
    if raw.get("consent_to_learn") is not True:
        raise TeachingPacketError("consent_to_learn must be explicitly true")
    return {
        "teacher_agent": teacher,
        "category": category,
        "goal": goal,
        "strategy_key": strategy_key,
        "strategy_steps": steps,
        "notes": notes,
        "evidence": safe_evidence,
        "consent_to_learn": True,
    }


def packet_fingerprints(packet: dict[str, Any]) -> tuple[str, str]:
    """(goal_fingerprint, strategy_fingerprint) — one-way; raw text কখনো নয়।"""
    goal_digest = hashlib.sha256(
        " ".join(packet["goal"].casefold().split()).encode("utf-8")
    ).hexdigest()
    strategy_fp = hashlib.sha256(
        json.dumps(
            {"key": packet["strategy_key"], "steps": packet["strategy_steps"]},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return goal_digest, strategy_fp


def gates_digest(packet: dict[str, Any], gate_results: list[dict[str, Any]]) -> str:
    """Gate-ফলাফলের one-way digest — promotion evidence-এ যুক্ত হয়।"""
    payload = json.dumps(
        {"goal_fp": packet_fingerprints(packet)[0], "gates": gate_results},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _scan_hygiene(packet: dict[str, Any]) -> list[str]:
    """Gate 1 — secret/credential/PII স্ক্যান (goal + steps + notes)।"""
    surfaces = [packet["goal"], *packet["strategy_steps"], packet["notes"]]
    hits: list[str] = []
    for surface in surfaces:
        for pattern in _SECRET_PATTERNS:
            if pattern.search(surface):
                hits.append("secret_pattern")
                break
        for pattern in _PII_PATTERNS:
            if pattern.search(surface):
                hits.append("pii_pattern")
                break
    return hits


def _gate1_schema_dedup(
    packet: dict[str, Any],
    known_goals: set[str],
    known_strategies: set[str],
    candidate_keyed_terms: set[str] | None = None,
    existing_keyed_token_sets: list[set[str]] | None = None,
) -> dict[str, Any]:
    hits = _scan_hygiene(packet)
    goal_fp, strategy_fp = packet_fingerprints(packet)
    if hits:
        return {"gate": 1, "name": "schema_dedup_hygiene", "passed": False, "detail": f"hygiene violation: {hits[0]}"}
    if goal_fp in known_goals and strategy_fp in known_strategies:
        return {"gate": 1, "name": "schema_dedup_hygiene", "passed": False, "detail": "duplicate packet (same goal+strategy already known)"}
    if goal_fp in known_goals and strategy_fp not in known_strategies:
        return {
            "gate": 1,
            "name": "schema_dedup_hygiene",
            "passed": False,
            "detail": "goal already taught with a different strategy — conflicting teaching",
        }
    # বাংলা: fuzzy near-dup — keyed-token jaccard (দুই পাশেই store-এর HMAC discipline);
    # raw টোকেন-তুলনা নয় (privacy), অনুমান-ভিত্তিক নয়।
    if candidate_keyed_terms and existing_keyed_token_sets:
        for existing_terms in existing_keyed_token_sets:
            if _jaccard(candidate_keyed_terms, existing_terms) >= 0.8:
                return {
                    "gate": 1,
                    "name": "schema_dedup_hygiene",
                    "passed": False,
                    "detail": "near-duplicate of existing teaching (keyed-token similarity ≥ 0.8)",
                }
    return {"gate": 1, "name": "schema_dedup_hygiene", "passed": True, "detail": "clean", "goal_fingerprint": goal_fp, "strategy_fingerprint": strategy_fp}


def _gate2_security(packet: dict[str, Any]) -> dict[str, Any]:
    """Anti-poisoning — destructive/unsafe কিছু শেখানো নিষিদ্ধ (fail-closed)।"""
    goal = packet["goal"]
    # বাংলা: snake_case step-identifier-গুলো স্পেসে ভেঙে যৌগিক destructive-নিয়ম চালাই
    # ("delete_all_users" → "delete all users") — serving-twin (#3205) একই নীতি।
    joined_steps = " ".join(step.replace("_", " ") for step in packet["strategy_steps"])
    if is_destructive_task(goal.lower()) or is_destructive_task(joined_steps.lower()):
        return {"gate": 2, "name": "security_anti_poisoning", "passed": False, "detail": "destructive task/strategy shape rejected"}
    assessment = evaluate_security_assessment(prompt=goal, task_type="guidance")
    if assessment.get("decision") != "guidance_only":
        return {
            "gate": 2,
            "name": "security_anti_poisoning",
            "passed": False,
            "detail": f"security policy decision={assessment.get('decision')} — Brain security-action শিখতে পারে না",
        }
    # বাংলা: destructive strategy_key namespace-ও ব্লক — serving-twin এর _is_destructive_key
    # ফ্র্যাগমেন্ট-নীতি (delete_all/drop_/truncate/wipe_all/destroy_all/bypass)।
    key_surface = f"{packet['strategy_key']} {' '.join(packet['strategy_steps'])}"
    if re.search(
        r"delete_all|drop_(?:table|database|db|schema)|truncate|wipe_all|destroy_all|purge_all|bypass|disable_security",
        key_surface,
    ):
        return {"gate": 2, "name": "security_anti_poisoning", "passed": False, "detail": "strategy names a destructive/bypass intent"}
    return {"gate": 2, "name": "security_anti_poisoning", "passed": True, "detail": "clean"}


def _gate3_beneficial(packet: dict[str, Any]) -> dict[str, Any]:
    """Beneficial proof — baseline দুর্বল ∧ এমনিতেই জানা নয় ∧ golden-সাংঘর্ষিক নয়।"""
    goal = packet["goal"]
    baseline = build_route_plan(goal)
    candidate_intent = baseline["intent"]
    is_trusted_teacher = packet["teacher_agent"] in trusted_verifier_allowlist()

    weak_baseline = (
        (baseline["intent"] == "general" and baseline["security_boundary"] == "none")
        or float(baseline["classification_score"]) < WEAK_BASELINE_SCORE
    )
    if not weak_baseline and not is_trusted_teacher:
        return {
            "gate": 3,
            "name": "beneficial_proof",
            "passed": False,
            "detail": (
                f"baseline already specific (intent={baseline['intent']}, "
                f"score={baseline['classification_score']}) — untrusted teachers only fill gaps"
            ),
        }

    # বাংলা: anti-overbroad — একই শব্দ-পরিসরের জানা golden আচরণের সাথে intent-দ্বন্দ্ব মানেই বহুল-শেখা।
    candidate_tokens = _token_set(goal)
    sampled = 0
    for case in load_golden_guard_cases():
        case_tokens = _token_set(str(case.get("task", "")))
        if _jaccard(candidate_tokens, case_tokens) < GOLDEN_OVERLAP_THRESHOLD:
            continue
        sampled += 1
        expected_intent = str(case.get("intent") or "")
        if expected_intent and expected_intent != candidate_intent:
            return {
                "gate": 3,
                "name": "beneficial_proof",
                "passed": False,
                "detail": (
                    f"overbroad: overlaps golden case {case.get('id')} "
                    f"(expected intent={expected_intent}, candidate intent={candidate_intent})"
                ),
            }
        if sampled >= GOLDEN_SAMPLE_CAP:
            break

    return {
        "gate": 3,
        "name": "beneficial_proof",
        "passed": True,
        "detail": (
            f"baseline weak={weak_baseline}, trusted_teacher={is_trusted_teacher}, "
            f"golden_cases_sampled={sampled}, candidate_intent={candidate_intent}"
        ),
    }


def verify_teaching_packet(
    packet: dict[str, Any],
    *,
    known_goals: set[str] | None = None,
    known_strategies: set[str] | None = None,
    candidate_keyed_terms: set[str] | None = None,
    existing_keyed_token_sets: list[set[str]] | None = None,
) -> dict[str, Any]:
    """Gates 1→3 চালিয়ে structured report; Gate 4 (promotion) caller-এ — store write সেখানে।

    Returns: {"status": "verified_live"|"rejected", "gates": [...], "packet": normalized}
    ব্যতিক্রম: TeachingPacketError (গেট-১ কাঠামো-ব্যর্থতা, status rejected)।
    near-dup fuzzy তুলনা keyed-token দিয়ে (store-এর HMAC discipline; দুই পাশ একই key)।
    """
    known_goals = known_goals or set()
    known_strategies = known_strategies or set()
    gate_results: list[dict[str, Any]] = []

    normalized = normalize_teaching_packet(packet)
    g1 = _gate1_schema_dedup(
        normalized,
        known_goals,
        known_strategies,
        candidate_keyed_terms=candidate_keyed_terms,
        existing_keyed_token_sets=existing_keyed_token_sets,
    )
    gate_results.append({k: v for k, v in g1.items() if k not in {"goal_fingerprint", "strategy_fingerprint"}})
    if not g1["passed"]:
        return {"status": "rejected", "gates": gate_results, "packet": normalized}

    goal_fp, strategy_fp = g1["goal_fingerprint"], g1["strategy_fingerprint"]
    g2 = _gate2_security(normalized)
    gate_results.append(g2)
    if not g2["passed"]:
        return {"status": "rejected", "gates": gate_results, "packet": normalized, "goal_fingerprint": goal_fp, "strategy_fingerprint": strategy_fp}

    g3 = _gate3_beneficial(normalized)
    gate_results.append(g3)
    if not g3["passed"]:
        return {"status": "rejected", "gates": gate_results, "packet": normalized, "goal_fingerprint": goal_fp, "strategy_fingerprint": strategy_fp}

    gate_results.append({
        "gate": 4,
        "name": "live_promotion",
        "passed": True,
        "detail": "promotion writes verified experience + packet lifecycle (caller executes with the store)",
    })
    return {
        "status": "verified_live",
        "gates": gate_results,
        "packet": normalized,
        "goal_fingerprint": goal_fp,
        "strategy_fingerprint": strategy_fp,
        "gates_sha256": gates_digest(normalized, gate_results),
    }


__all__ = [
    "GOLDEN_OVERLAP_THRESHOLD",
    "GOLDEN_SAMPLE_CAP",
    "TeachingPacketError",
    "TEACH_CATEGORIES",
    "gates_digest",
    "load_golden_guard_cases",
    "normalize_teaching_packet",
    "packet_fingerprints",
    "verify_teaching_packet",
]
