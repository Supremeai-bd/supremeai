"""Privacy-minimized, tenant-scoped reuse of verified problem-solving outcomes.

This module deliberately uses only the Python standard library so the isolated
512MB Brain image does not need the monorepo's database stack. Production
persistence uses the existing ``decision_metadata`` PostgREST table and needs
an explicitly provisioned service-role key plus a stable HMAC key. If either
configuration is absent, learning is disabled rather than silently writing to
an ephemeral container filesystem.

Stored records contain tenant-keyed goal-token fingerprints, bounded strategy
identifiers, outcome, and opaque verification evidence references—not raw prompts,
responses, or evidence payloads. Recalled strategies are advisory and must
never grant capability or execution authority.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

if __package__:
    from . import semantic_encoder
else:
    semantic_encoder = importlib.import_module("semantic_encoder")

logger = logging.getLogger("supremeai.tiny_brain.experience")

_WORD_RE = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
_DIGEST_RE = re.compile(r"^[a-fA-F0-9]{64}$")


class ExperienceStoreUnavailable(RuntimeError):
    """Raised when durable experience persistence is not configured or fails."""


def _safe_id(value: str, field: str) -> str:
    candidate = str(value or "").strip()
    if not _ID_RE.fullmatch(candidate):
        raise ValueError(f"{field} must be a bounded identifier")
    return candidate


def _canonical_strategy(strategy: dict[str, Any]) -> dict[str, Any]:
    key = _safe_id(strategy.get("key", ""), "strategy.key").lower()
    raw_steps = strategy.get("steps", [])
    if not isinstance(raw_steps, list) or len(raw_steps) > 8:
        raise ValueError("strategy.steps must contain at most 8 items")
    steps = [_safe_id(step, "strategy step").lower() for step in raw_steps]
    return {"key": key, "steps": steps}


def _safe_evidence(evidence: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not isinstance(evidence, list) or len(evidence) > 8:
        raise ValueError("verification_evidence must contain at most 8 items")
    safe: list[dict[str, str]] = []
    for item in evidence:
        if not isinstance(item, dict):
            raise ValueError("verification evidence items must be objects")
        kind = str(item.get("kind", ""))
        if kind not in {"test", "metric", "user_acceptance", "external_observation"}:
            raise ValueError("unsupported verification evidence kind")
        reference = _safe_id(item.get("reference", ""), "evidence.reference")
        digest = str(item.get("sha256", "")).lower()
        if not _DIGEST_RE.fullmatch(digest):
            raise ValueError("evidence.sha256 must be a SHA-256 digest")
        safe.append({"kind": kind, "reference": reference, "sha256": digest})
    return safe


def _goal_signatures(goal: str, hash_key: str, tenant_id: str) -> tuple[str, list[str]]:
    normalized = " ".join(goal.casefold().split())
    key = hash_key.encode("utf-8")
    namespace = tenant_id.encode("utf-8") + b"|"
    goal_digest = hmac.new(key, namespace + b"goal|" + normalized.encode("utf-8"), hashlib.sha256).hexdigest()
    tokens = set(_WORD_RE.findall(normalized))
    keyed_terms = sorted(
        hmac.new(key, namespace + b"term|" + token.encode("utf-8"), hashlib.sha256).hexdigest()
        for token in tokens
    )[:96]
    return goal_digest, keyed_terms


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


class SupabaseDecisionMetadataStore:
    """Store bounded experience records in the existing tenant-scoped decision table."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        hash_key: str,
        timeout_seconds: float = 2.0,
    ) -> None:
        from urllib.parse import urlsplit

        parsed_url = urlsplit(supabase_url)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ExperienceStoreUnavailable("Brain experience store URL must be a trusted HTTPS origin")
        if not supabase_url or not service_role_key or len(hash_key) < 32:
            raise ExperienceStoreUnavailable("durable Brain experience storage or stable hash key is not configured")
        self.base_url = supabase_url.rstrip("/")
        self.service_role_key = service_role_key
        self.hash_key = hash_key
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_env(cls) -> SupabaseDecisionMetadataStore | None:
        import os

        # Canonical Brain-specific SUPABASE_URL reader: this module is copied
        # flat into the isolated Brain image, which intentionally omits core.utils.
        url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        hash_key = os.getenv("BRAIN_EXPERIENCE_HASH_KEY", "").strip()
        if not (url and key and len(hash_key) >= 32):
            return None
        return cls(supabase_url=url, service_role_key=key, hash_key=hash_key)

    def _request(
        self,
        method: str,
        params: dict[str, str],
        payload: dict[str, Any] | None = None,
        *,
        table: str = "decision_metadata",
    ) -> Any:
        if table not in {"decision_metadata", "brain_shadow_comparisons"}:
            raise ValueError(f"unsupported Brain store table: {table}")
        if method not in {"POST", "GET", "PATCH"}:
            raise ValueError(f"unsupported Brain store method: {method}")
        query = urllib.parse.urlencode(params)
        url = f"{self.base_url}/rest/v1/{table}?{query}"
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={
                "apikey": self.service_role_key,
                "Authorization": f"Bearer {self.service_role_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Prefer": (
                    "resolution=ignore-duplicates,return=minimal"
                    if method == "POST"
                    else "return=minimal"
                ),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ExperienceStoreUnavailable("Brain experience database request failed") from exc
        if not raw:
            return []
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ExperienceStoreUnavailable("Brain experience database returned invalid data") from exc

    def record(self, record: dict[str, Any]) -> dict[str, Any]:
        tenant_id = _safe_id(record["tenant_id"], "tenant_id")
        try:
            decision_id = str(uuid.UUID(str(record["decision_id"])))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("decision_id must be a UUID") from exc
        if not record.get("consent_to_learn"):
            raise ValueError("explicit consent is required to persist an experience")
        goal = str(record["goal"])
        goal_digest, goal_terms = _goal_signatures(goal, self.hash_key, tenant_id)
        strategy = _canonical_strategy(record["strategy"])
        evidence = _safe_evidence(record.get("verification_evidence", []))
        outcome = record["outcome"]
        if outcome not in {"success", "failure", "partial"}:
            raise ValueError("outcome must be success, failure, or partial")
        verified = bool(record.get("verified", False))
        verified_by = _safe_id(record.get("verified_by", "unverified"), "verified_by")
        if verified and (outcome not in {"success", "failure"} or not evidence):
            raise ValueError("verified success/failure requires at least one evidence item")

        strategy_fingerprint = hashlib.sha256(
            json.dumps(strategy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        verification = {
            "status": "verified" if verified else "unverified",
            "verified_by": verified_by,
            "evidence_sha256": [item["sha256"] for item in evidence],
        }
        import os

        try:
            retention_days = int(os.getenv("BRAIN_EXPERIENCE_RETENTION_DAYS", "180"))
        except ValueError:
            retention_days = 180
        retention_days = max(1, min(retention_days, 3_650))
        expiry = (datetime.now(UTC) + timedelta(days=retention_days)).isoformat()
        goal_embedding = semantic_encoder.encode(goal)
        policy_context: dict[str, Any] = {
            "schema_version": 1,
            "consent_to_learn": True,
            "goal_fingerprint": goal_digest,
            "goal_term_hmacs": goal_terms,
            "strategy": strategy,
            "strategy_sha256": strategy_fingerprint,
            "verification_status": verification["status"],
            "verified_by": verified_by,
        }
        if goal_embedding is not None:
            policy_context["goal_embedding"] = goal_embedding
        row = {
            "id": decision_id,
            "tenant_id": tenant_id,
            "agent_type": "tiny_brain",
            "task_type": "problem_solving_experience",
            "decision": f"strategy:{strategy['key']}"[:255],
            "why": "Outcome feedback; raw goal and raw evidence payload are not persisted.",
            "evidence": evidence,
            "confidence": None,
            "outcome": outcome if verified else "pending",
            "reusability": "medium",
            "expiry": expiry,
            "policy_context": policy_context,
            "verification": json.dumps(verification, separators=(",", ":")),
            "supersedes": None,
            "status": "active",
        }
        self._request("POST", {"on_conflict": "id"}, row)
        return {"decision_id": decision_id, "persisted": True, "reusable": verified and outcome in {"success", "failure"}}

    def record_shadow_comparison(
        self,
        *,
        decision_id: str,
        tenant_id: str | None,
        comparison: dict[str, Any],
    ) -> None:
        """Persist one bounded shadow-mode planner comparison (telemetry only).

        Stores intent identifiers, difference field names, classifier name and
        scores — never raw task text, hints, or provider payloads. Callers
        treat this as best-effort: a telemetry failure must never affect
        routing (the route handler catches and logs).
        """
        legacy = comparison.get("legacy") if isinstance(comparison.get("legacy"), dict) else {}
        semantic = comparison.get("semantic") if isinstance(comparison.get("semantic"), dict) else {}
        raw_differences = comparison.get("differences")
        differences = (
            [str(item)[:32] for item in raw_differences if isinstance(item, str)][:12]
            if isinstance(raw_differences, list)
            else []
        )
        score = semantic.get("classification_score")
        row = {
            "decision_id": str(decision_id or "")[:64] or None,
            "tenant_id": _safe_id(tenant_id, "tenant_id") if tenant_id else None,
            "agree": bool(comparison.get("agree")),
            "differences": differences,
            "legacy_intent": str(legacy.get("intent") or "")[:96] or None,
            "semantic_intent": str(semantic.get("intent") or "")[:96] or None,
            "semantic_classifier": str(semantic.get("classifier") or "")[:48] or None,
            "semantic_confidence": (
                max(0.0, min(1.0, float(score)))
                if isinstance(score, (int, float)) and not isinstance(score, bool)
                else None
            ),
            "semantic_abstain": bool(semantic.get("abstain")),
        }
        self._request("POST", {}, row, table="brain_shadow_comparisons")

    def keyed_goal_terms(self, goal: str, tenant_id: str = "brain-teaching") -> set[str]:
        """HMAC'd goal tokens — teach near-dup তুলনার জন্য (store-এর একই keyed discipline)।"""
        _goal_digest, goal_terms = _goal_signatures(goal, self.hash_key, tenant_id)
        return set(goal_terms)

    def record_teach_packet(self, record: dict[str, Any]) -> dict[str, Any]:
        """Persist one teaching-packet lifecycle row (#3306 — Verified Continuous Teaching).

        বাংলা: quarantine/verified_live/demoted অবস্থার packet — raw goal কখনো persist
        হয় না (শুধু one-way fingerprint + HMAC token); lifecycle `policy_context.status`-এ।
        Packet-গুলো recall-এ অংশ নেয় না — promotion আলাদা `record()`-verified row লেখে।
        """
        packet_id = str(record.get("packet_id") or "")
        try:
            uuid.UUID(packet_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("packet_id must be a UUID") from exc
        teacher_agent = _safe_id(record.get("teacher_agent", ""), "teacher_agent").lower()
        category = str(record.get("category", "")).strip()
        goal = str(record["goal"])
        goal_digest, goal_terms = _goal_signatures(goal, self.hash_key, "brain-teaching")
        strategy = _canonical_strategy(record["strategy"])
        evidence = _safe_evidence(record.get("evidence", []))
        status = str(record.get("status", "quarantine"))
        if status not in {"quarantine", "verified_live", "rejected", "demoted"}:
            raise ValueError("teach status outside the lifecycle set")
        strategy_fingerprint = hashlib.sha256(
            json.dumps(strategy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        goal_fingerprint = hashlib.sha256(
            " ".join(goal.casefold().split()).encode("utf-8")
        ).hexdigest()
        policy_context: dict[str, Any] = {
            "schema_version": 1,
            "status": status,
            "teacher_agent": teacher_agent,
            "category": category,
            "goal_fingerprint": goal_fingerprint,
            "goal_term_hmacs": goal_terms,
            "strategy": strategy,
            "strategy_sha256": strategy_fingerprint,
        }
        gates_digest = str(record.get("gates_sha256", "")).strip()
        if gates_digest:
            policy_context["gates_sha256"] = gates_digest
        try:
            retention_days = int(os.getenv("BRAIN_TEACH_RETENTION_DAYS", "90"))
        except ValueError:
            retention_days = 90
        retention_days = max(1, min(retention_days, 3_650))
        expiry = (datetime.now(UTC) + timedelta(days=retention_days)).isoformat()
        row = {
            "id": packet_id,
            "tenant_id": "brain-teaching",
            "agent_type": "tiny_brain",
            "task_type": "brain_teach_packet",
            "decision": f"teach:{strategy['key']}"[:255],
            "why": "Teaching candidate lifecycle; raw goal text is never persisted.",
            "evidence": evidence,
            "confidence": None,
            "outcome": "pending",
            "reusability": "medium" if status == "verified_live" else "low",
            "expiry": expiry,
            "policy_context": policy_context,
            "verification": json.dumps(
                {"status": status, "verified_by": teacher_agent, "evidence_sha256": [item["sha256"] for item in evidence]},
                separators=(",", ":"),
            ),
            "supersedes": None,
            "status": "active",
        }
        self._request("POST", {"on_conflict": "id"}, row)
        return {
            "packet_id": packet_id,
            "status": status,
            "goal_fingerprint": goal_fingerprint,
            "strategy_fingerprint": strategy_fingerprint,
            "persisted": True,
        }

    def list_teach_packets(self, *, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """Lifecycle-অবস্থাভেদে teach-packet rows; export ও rate/limit হিসাবে ব্যবহৃত।"""
        params: dict[str, str] = {
            "select": "id,tenant_id,outcome,evidence,policy_context,created_at,expiry",
            "tenant_id": "eq.brain-teaching",
            "agent_type": "eq.tiny_brain",
            "task_type": "eq.brain_teach_packet",
            "status": "eq.active",
            "order": "created_at.desc",
            "limit": str(max(1, min(limit, 500))),
        }
        if status:
            params["policy_context->>status"] = f"eq.{status}"
        rows = self._request("GET", params)
        if not isinstance(rows, list):
            raise ExperienceStoreUnavailable("Brain experience database returned an invalid packet list")
        return rows

    def set_teach_packet_status(self, packet_id: str, status: str) -> bool:
        """Lifecycle transition (পড়ে-মার্জ-প্যাচ, idempotent); packet_id ভুল হলে False।"""
        if status not in {"quarantine", "verified_live", "rejected", "demoted"}:
            raise ValueError("teach status outside the lifecycle set")
        _safe_id(packet_id, "packet_id")
        rows = self._request(
            "GET",
            {
                "select": "id,policy_context",
                "id": f"eq.{packet_id}",
                "task_type": "eq.brain_teach_packet",
                "limit": "1",
            },
        )
        if not isinstance(rows, list) or not rows:
            return False
        policy = rows[0].get("policy_context") or {}
        if not isinstance(policy, dict):
            return False
        policy["status"] = status
        self._request(
            "PATCH",
            {"id": f"eq.{packet_id}", "task_type": "eq.brain_teach_packet"},
            {"policy_context": policy},
        )
        return True

    def recall(self, *, tenant_id: str, goal: str, limit: int = 100) -> dict[str, Any]:
        tenant = _safe_id(tenant_id, "tenant_id")
        goal_digest, goal_terms = _goal_signatures(goal, self.hash_key, tenant)
        query_terms = set(goal_terms)
        if len(query_terms) < 2:
            return {"status": "no_match", "recommended_strategy": None, "avoid_strategies": []}
        rows = self._request(
            "GET",
            {
                "select": "id,tenant_id,outcome,evidence,policy_context,created_at,expiry",
                "tenant_id": f"eq.{tenant}",
                "agent_type": "eq.tiny_brain",
                "task_type": "eq.problem_solving_experience",
                "status": "eq.active",
                "outcome": "in.(success,failure)",
                "order": "created_at.desc",
                "limit": str(max(1, min(limit, 100))),
            },
        )
        if not isinstance(rows, list):
            raise ExperienceStoreUnavailable("Brain experience database returned an invalid record list")

        query_vec = semantic_encoder.encode(goal)
        grouped: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"success": 0, "failure": 0, "similarity": 0.0, "strategy": None, "evidence": []}
        )
        now = datetime.now(UTC)
        for row in rows:
            if row.get("tenant_id") != tenant:
                continue
            expiry_value = row.get("expiry")
            if expiry_value:
                try:
                    if datetime.fromisoformat(str(expiry_value).replace("Z", "+00:00")) <= now:
                        continue
                except ValueError:
                    continue
            policy = row.get("policy_context") or {}
            if policy.get("verification_status") != "verified":
                continue
            if not row.get("evidence") or row.get("outcome") not in {"success", "failure"}:
                continue
            strategy = policy.get("strategy")
            fingerprint = policy.get("strategy_sha256")
            if not isinstance(strategy, dict) or not isinstance(fingerprint, str):
                continue
            prior_terms = set(policy.get("goal_term_hmacs") or [])
            if policy.get("goal_fingerprint") == goal_digest:
                similarity = 1.0
            else:
                lexical = _jaccard(query_terms, prior_terms)
                similarity = semantic_encoder.hybrid_similarity(lexical, query_vec, policy.get("goal_embedding"))
            if similarity < 0.25:
                continue
            bucket = grouped[fingerprint]
            bucket[row["outcome"]] += 1
            bucket["similarity"] = max(bucket["similarity"], similarity)
            bucket["strategy"] = strategy
            if not bucket["evidence"]:
                bucket["evidence"] = [
                    {"kind": item.get("kind"), "reference": item.get("reference")}
                    for item in row.get("evidence", [])[:4]
                    if isinstance(item, dict)
                ]

        recommended = []
        avoided = []
        for bucket in grouped.values():
            item = {
                "strategy": bucket["strategy"],
                "similarity": round(bucket["similarity"], 3),
                "verified_successes": bucket["success"],
                "verified_failures": bucket["failure"],
                "evidence_refs": bucket["evidence"],
                "advisory_only": True,
            }
            if bucket["success"] > bucket["failure"]:
                recommended.append(item)
            elif bucket["failure"] >= bucket["success"] and bucket["failure"]:
                avoided.append(item)
        recommended.sort(key=lambda item: (item["similarity"], item["verified_successes"]), reverse=True)
        recommended = semantic_encoder.rerank_candidates(
            goal,
            recommended,
            text_fn=lambda item: (
                f"{item['strategy'].get('key', '')} {' '.join(item['strategy'].get('steps') or [])}"
            ),
            top_k=10,
        )
        avoided.sort(key=lambda item: (item["similarity"], item["verified_failures"]), reverse=True)
        return {
            "status": "matched" if recommended or avoided else "no_match",
            "recommended_strategy": recommended[0] if recommended else None,
            "avoid_strategies": avoided[:3],
        }


def get_experience_store() -> SupabaseDecisionMetadataStore | None:
    """Return the configured durable backend, or None (learning visibly disabled)."""
    try:
        return SupabaseDecisionMetadataStore.from_env()
    except ExperienceStoreUnavailable:
        logger.exception("Tiny Brain experience store initialization failed")
        return None


__all__ = [
    "ExperienceStoreUnavailable",
    "SupabaseDecisionMetadataStore",
    "get_experience_store",
]
