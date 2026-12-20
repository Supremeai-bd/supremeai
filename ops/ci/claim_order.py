#!/usr/bin/env python3
"""Claim order SSOT (#2049 step E): which open issue may be claimed next — one function for every caller.

বাংলা (২০২৬-১২-১০, লাইভ প্রমাণ): `next_claimable.sh`, `acquire_role_slot.py` ও `issue_queue_manager.py`
তিনজনই claim চিনত শুধু `status:in-progress` দিয়ে — SSOT যেটাকে **dead** বলে (কেউ লেখে না)। ফলে প্রতিটি
`status:claimed` ইস্যু "খালি" দেখাত: `next_claimable.sh ci` সদ্য-claim করা P0 #2075-এর পাশে "CLAIM THIS"
লিখেছিল, আর claimed #2070/#2073-ও তালিকায় ছিল — picker নিজেই এজেন্টদের সংঘর্ষে পাঠাচ্ছিল।

সব সিদ্ধান্ত SSOT থেকে (`config/labels.yml` → জেনারেট করা `issue_label_policy.json`, PyYAML ছাড়াই পড়া যায়):
  * claimed  = claim-অক্ষের **protected** লেবেল (retired নাম `replaces`-alias হয়ে ক্যাননে আসে); `status:runway` মালিকানা নয়
  * বাদ      = `has-pr` (কাজ ইতিমধ্যে PR-এ) ও `type:ledger` (ledger কেউ claim করে না)
  * priority = SSOT-এর `human.priority` ক্রম; retired নাম ক্যাননে (`P1-major` → `P1-high`); না থাকলে সর্বনিম্ন
SSOT পড়া না গেলে conservative fallback (claim_lease.CLAIMED_LABELS-এর সমান) — কখনো "সব খালি" নয়।
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
POLICY_JSON = ROOT / "infrastructure" / "mcp-control-plane" / "sidecars" / "issue_label_policy.json"

FALLBACK_CLAIMED = frozenset({"status:claimed", "status:in-progress"})
FALLBACK_PRIORITIES = ("P0-critical", "P1-high", "P2-medium", "P3-low")
EXCLUDED = frozenset({"has-pr", "type:ledger"})
SEQ = re.compile(r"^seq:([1-9][0-9]*)$")


def _names(labels: Iterable[Any]) -> list[str]:
    """বাংলা: gh-এর `{name: …}` বা সরল string — দুটোই।"""
    return [str(item.get("name", "")) if isinstance(item, dict) else str(item) for item in labels or ()]


@dataclass(frozen=True)
class ClaimPolicy:
    claimed: frozenset[str] = FALLBACK_CLAIMED
    priorities: tuple[str, ...] = FALLBACK_PRIORITIES
    aliases: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = POLICY_JSON) -> "ClaimPolicy":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            lifecycle: dict[str, dict] = data["lifecycle"]
            aliases = {name.casefold(): str(rec["replaces"]) for name, rec in lifecycle.items() if rec.get("replaces")}
            aliases.update({str(k).casefold(): str(v) for k, v in (data.get("aliases") or {}).items()})
            claimed = {name for name, rec in lifecycle.items() if rec.get("axis") == "claim" and rec.get("protected")}
            priorities = tuple(data["human"]["priority"])
            if not claimed or not priorities:
                raise ValueError("SSOT claim/priority axis empty")
            return cls(frozenset(claimed), priorities, aliases)
        except (OSError, ValueError, KeyError, TypeError):
            return cls()  # বাংলা: conservative — claimed সেট ফাঁকা হয়ে "সব খালি" কখনো নয়

    def canonical(self, name: str) -> str:
        return self.aliases.get(name.casefold(), name)

    def _canon_set(self, labels: Iterable[Any]) -> set[str]:
        return {self.canonical(name).casefold() for name in _names(labels)}

    def is_claimed(self, labels: Iterable[Any]) -> bool:
        present = self._canon_set(labels)
        return any(name.casefold() in present for name in self.claimed)

    def is_claimable(self, labels: Iterable[Any]) -> bool:
        present = self._canon_set(labels)
        return not self.is_claimed(labels) and not any(name.casefold() in present for name in EXCLUDED)

    def priority(self, labels: Iterable[Any]) -> str:
        """বাংলা: সর্বোচ্চ ক্যানন priority; কোনোটি না থাকলে সর্বনিম্ন (unlabeled কখনো queue-তে লাফ দেয় না)।"""
        present = self._canon_set(labels)
        return next((p for p in self.priorities if p.casefold() in present), self.priorities[-1])

    def rank(self, labels: Iterable[Any]) -> int:
        return self.priorities.index(self.priority(labels))


def seq_of(labels: Iterable[Any]) -> int | None:
    found = [int(m.group(1)) for m in (SEQ.match(name) for name in _names(labels)) if m]
    return min(found) if found else None


def in_lane(labels: Iterable[Any], lane: str | None) -> bool:
    """বাংলা: lane-এর নিজস্ব `handoff:<lane>` বা handoff-হীন generic pool; অন্য lane-এর handoff বাদ।"""
    handoffs = [name for name in _names(labels) if name.startswith("handoff:")]
    return not lane or not handoffs or f"handoff:{lane}" in handoffs


def sort_key(issue: dict, policy: ClaimPolicy) -> tuple:
    """বাংলা: GSPQ ক্রম (Constitution): P0 → group:step-2 (seq) → P1 → group:step-3 (seq) → P2 → বাকি;
    প্রতিটি ধাপে পুরনো আগে, তারপর নম্বর।"""
    labels = _names(issue.get("labels"))
    rank, seq = policy.rank(labels), seq_of(labels) or 99
    if rank == 0:
        bucket = (0, 0)
    elif "group:step-2" in labels:
        bucket = (1, seq)
    elif rank == 1:
        bucket = (2, 0)
    elif "group:step-3" in labels:
        bucket = (3, seq)
    elif rank == 2:
        bucket = (4, 0)
    else:
        bucket = (5, 0)
    return (*bucket, str(issue.get("createdAt") or ""), int(issue.get("number") or 0))


def claim_queue(issues: Iterable[dict], lane: str | None = None, policy: ClaimPolicy | None = None) -> list[dict]:
    """বাংলা: lane-এর claim-যোগ্য ইস্যু, claim-ক্রমে। প্রথমটিই "CLAIM THIS"।"""
    policy = policy or ClaimPolicy.load()
    eligible = [issue for issue in issues
                if policy.is_claimable(issue.get("labels"))
                and in_lane(issue.get("labels"), lane)
                and "PRIORITY-QUEUE-LEDGER" not in str(issue.get("title") or "")]
    return sorted(eligible, key=lambda issue: sort_key(issue, policy))
