"""memory_governance.py — Tiny Brain memory quality governance policy (roadmap M7).

বাংলা (roadmap 08 — MCP & Agent orchestration, M7, 2026-12-29):
"Tiny Brain governance: real task evidence ছাড়া trusted memory তৈরি নয়;
candidate ও trusted আলাদা; conflicting/stale memory quarantine; memory count
নয়, task success improvement দিয়ে learning quality মাপা।"

এই মডিউল সেই নীতির pure-policy বাস্তবায়ন। সীমানা স্পষ্ট:
  * `ops/ci/ai_memory_write_guard.py` = WRITE-PATH authorization SSOT (কে কোন
    টেবিলে লিখতে পারে) — এটা অক্ষুণ্ণ থাকে;
  * এখানে = LIFECYCLE policy SSOT (কখন candidate কে কাঙ্ক্ষিতভাবে promote /
    quarantine / retire করা যায়)। দুটোই একই স্তরের শত্রু নয় — একটার বদলে
    আরেকটা নয়।

সব সিদ্ধান্ত pure ও deterministic; সময় `now_fn` inject করা। প্রতিটি সিদ্ধান্ত
audit-entry তে পড়ে (roadmap M7 acceptance: "Memory learning audit trail থাকবে")।
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class MemoryGovernanceTier(StrEnum):
    CANDIDATE = "candidate"
    TRUSTED = "trusted"
    QUARANTINED = "quarantined"
    RETIRED = "retired"


class QuarantineReason(StrEnum):
    CONFLICT = "conflict"
    STALE = "stale"
    FAILED_VERIFICATION = "failed_verification"
    NO_EVIDENCE = "no_evidence"


@dataclass(frozen=True)
class TaskEvidence:
    """বাংলা: trusted promotion-এর একমাত্র বৈধ মুদ্রা — বাস্তব task থেকে প্রমাণ।

    Real task evidence ছাড়া trusted memory তৈরি নয় — এই dataclass-ই সেই চুক্তি।
    """

    task_id: str
    task_success: bool
    success_delta: float = 0.0  # এই memory সহ/ছাড়া baseline-এর তুলনায় পরিবর্তন
    rubric_score: float = 0.0  # 0.0–1.0
    observed_at: str = ""


@dataclass(frozen=True)
class PromotionDecision:
    allowed: bool
    tier: MemoryGovernanceTier
    reason: str


@dataclass(frozen=True)
class QuarantineDecision:
    quarantined: bool
    reason: QuarantineReason | None
    detail: str


@dataclass(frozen=True)
class MemoryQualityReport:
    """বাংলা (roadmap M7): quality = task-success improvement, count নয়।"""

    trusted_count: int
    quarantined_count: int
    avg_success_delta: float
    net_success_delta: float
    metric_note: str = "learning quality is measured by task-success delta, not memory count"


@dataclass
class MemoryRecord:
    memory_id: str
    tier: MemoryGovernanceTier = MemoryGovernanceTier.CANDIDATE
    content: str = ""
    evidence: tuple[TaskEvidence, ...] = ()
    quarantine_reason: QuarantineReason | None = None
    quarantine_detail: str = ""
    staleness_days: float = 0.0
    conflicts_with: tuple[str, ...] = ()
    history: list[dict] = field(default_factory=list)


MIN_EVIDENCE_TASKS = 2
MIN_SUCCESS_DELTA = 0.05
MIN_RUBRIC_SCORE = 0.7
STALE_AFTER_DAYS = 45.0


def _default_now() -> float:
    import time

    return time.time()


class MemoryGovernor:
    """বাংলা: candidate → trusted → quarantine/retire lifecycle-এর একমাত্র নীতি-গেট।"""

    def __init__(
        self,
        now_fn: Callable[[], float] = _default_now,
        *,
        min_evidence_tasks: int = MIN_EVIDENCE_TASKS,
        min_success_delta: float = MIN_SUCCESS_DELTA,
        min_rubric_score: float = MIN_RUBRIC_SCORE,
        stale_after_days: float = STALE_AFTER_DAYS,
    ) -> None:
        self._now_fn = now_fn
        self.min_evidence_tasks = min_evidence_tasks
        self.min_success_delta = min_success_delta
        self.min_rubric_score = min_rubric_score
        self.stale_after_days = stale_after_days
        self.records: dict[str, MemoryRecord] = {}

    # ── audit ────────────────────────────────────────────────────────────────
    def _audit(self, memory_id: str, action: str, detail: str) -> None:
        self.records[memory_id].history.append(
            {"at": self._now_fn(), "action": action, "detail": detail}
        )

    def admit_candidate(self, memory_id: str, content: str) -> MemoryRecord:
        if memory_id in self.records:
            raise ValueError(f"memory {memory_id} already admitted")
        self.records[memory_id] = MemoryRecord(memory_id=memory_id, content=content)
        self._audit(memory_id, "admit_candidate", "enters as candidate tier")
        return self.records[memory_id]

    # ── promotion (evidence-gated) ──────────────────────────────────────────
    def evaluate_promotion(self, memory_id: str) -> PromotionDecision:
        record = self.records.get(memory_id)
        if record is None:
            raise KeyError(f"unknown memory {memory_id}")
        if record.tier is MemoryGovernanceTier.QUARANTINED:
            return PromotionDecision(False, record.tier, f"quarantined ({record.quarantine_reason.value if record.quarantine_reason else 'unknown'}) — resolve conflict or refresh evidence first")
        if record.tier is MemoryGovernanceTier.TRUSTED:
            return PromotionDecision(False, record.tier, "already trusted")
        evidence = record.evidence
        if len(evidence) < self.min_evidence_tasks:
            return PromotionDecision(False, MemoryGovernanceTier.CANDIDATE, f"insufficient evidence: {len(evidence)} task(s) < {self.min_evidence_tasks} required")
        if any(not ev.task_success for ev in evidence):
            return PromotionDecision(False, MemoryGovernanceTier.CANDIDATE, "evidence includes a failed task — trusted promotion requires only success evidence")
        best_delta = max(ev.success_delta for ev in evidence)
        best_rubric = max(ev.rubric_score for ev in evidence)
        if best_delta < self.min_success_delta:
            return PromotionDecision(False, MemoryGovernanceTier.CANDIDATE, f"success delta {best_delta:.2f} < {self.min_success_delta:.2f} — memory does not demonstrably improve tasks")
        if best_rubric < self.min_rubric_score:
            return PromotionDecision(False, MemoryGovernanceTier.CANDIDATE, f"rubric score {best_rubric:.2f} < {self.min_rubric_score:.2f}")
        record.tier = MemoryGovernanceTier.TRUSTED
        self._audit(memory_id, "promote", f"evidence: {len(evidence)} tasks, delta {best_delta:.2f}, rubric {best_rubric:.2f}")
        return PromotionDecision(True, MemoryGovernanceTier.TRUSTED, "evidence threshold met")

    def attach_evidence(self, memory_id: str, evidence: TaskEvidence) -> None:
        record = self.records.get(memory_id)
        if record is None:
            raise KeyError(f"unknown memory {memory_id}")
        record.evidence = record.evidence + (evidence,)
        self._audit(memory_id, "attach_evidence", f"task {evidence.task_id} success={evidence.task_success}")

    # ── quarantine (conflict / stale / failed verification) ─────────────────
    def quarantine(
        self,
        memory_id: str,
        *,
        reason: QuarantineReason,
        detail: str = "",
        conflicting_ids: tuple[str, ...] = (),
    ) -> QuarantineDecision:
        record = self.records.get(memory_id)
        if record is None:
            raise KeyError(f"unknown memory {memory_id}")
        if reason is QuarantineReason.CONFLICT and not conflicting_ids:
            raise ValueError("conflict quarantine requires conflicting_ids — unexplained conflict is not auditable")
        if record.tier is MemoryGovernanceTier.RETIRED:
            return QuarantineDecision(False, None, "already retired")
        record.tier = MemoryGovernanceTier.QUARANTINED
        record.quarantine_reason = reason
        record.quarantine_detail = detail
        if conflicting_ids:
            record.conflicts_with = conflicting_ids
        self._audit(memory_id, "quarantine", f"{reason.value}: {detail}")
        return QuarantineDecision(True, reason, detail)

    def auto_quarantine_scan(self) -> list[QuarantineDecision]:
        """বাংলা: stale/conflict স্বয়ংক্রিয় স্ক্যান — trusted/candidate দুই স্তরেই।"""
        decisions: list[QuarantineDecision] = []
        for record in list(self.records.values()):
            if record.tier not in {MemoryGovernanceTier.CANDIDATE, MemoryGovernanceTier.TRUSTED}:
                continue
            if record.staleness_days > self.stale_after_days:
                decisions.append(
                    self.quarantine(record.memory_id, reason=QuarantineReason.STALE, detail=f"stale {record.staleness_days:.0f}d > {self.stale_after_days:.0f}d")
                )
                continue
            live_conflicts = tuple(cid for cid in record.conflicts_with if cid in self.records and self.records[cid].tier in {MemoryGovernanceTier.CANDIDATE, MemoryGovernanceTier.TRUSTED})
            if live_conflicts:
                decisions.append(
                    self.quarantine(record.memory_id, reason=QuarantineReason.CONFLICT, detail=f"conflicts with live memories: {', '.join(live_conflicts)}", conflicting_ids=live_conflicts)
                )
        return decisions

    def retire(self, memory_id: str, *, reason: str) -> None:
        record = self.records.get(memory_id)
        if record is None:
            raise KeyError(f"unknown memory {memory_id}")
        record.tier = MemoryGovernanceTier.RETIRED
        self._audit(memory_id, "retire", reason)

    # ── quality metric (task-success delta, NOT count) ──────────────────────
    def quality_report(self) -> MemoryQualityReport:
        trusted = [r for r in self.records.values() if r.tier is MemoryGovernanceTier.TRUSTED]
        quarantined = [r for r in self.records.values() if r.tier is MemoryGovernanceTier.QUARANTINED]
        deltas = [ev.success_delta for r in trusted for ev in r.evidence if ev.task_success]
        avg = sum(deltas) / len(deltas) if deltas else 0.0
        return MemoryQualityReport(
            trusted_count=len(trusted),
            quarantined_count=len(quarantined),
            avg_success_delta=round(avg, 4),
            net_success_delta=round(sum(deltas), 4),
        )
