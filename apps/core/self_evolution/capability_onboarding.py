"""Capability onboarding — brain প্রস্তাব করে, admin approve করে, তবেই install।

বাংলা (permission flow): Tiny Brain scout-এর recommendation থেকে proposal
তৈরি হয় (status=pending)। সেগুলো admin dashboard-এ দেখা যায় (gateway
/api/admin/capability-proposals)। Admin approve/reject করে; approve হলে
(এবং safety eligible হলে, বা override reason দিলে) install staging-এ
register হয় — **কোনো external code execute/fetch হয় না এই module-এ**;
staging manifest-ই একমাত্র "install" আউটপুট, আসল connect/copy deploy
সময়ে admin-এর নিয়ন্ত্রণে। Stdlib-only, JSONL store।
"""

from __future__ import annotations

import json
import os
from typing import Any

# Install-eligible trust tiers (official/verified) — community হলে admin override লাগে।
ELIGIBLE_TRUST = ("official", "verified-repo")


def store_path() -> str:
    """Proposal store path (env override-able; dashboard ও CLI একই ফাইল পড়ে)।"""
    return os.environ.get("BRAIN_CAPABILITY_PROPOSALS_PATH", "brain_capability_proposals.jsonl")


def staging_path() -> str:
    return os.environ.get("BRAIN_CAPABILITY_STAGING_PATH", "config/mcp_capability_staging.json")


def load_store(path: str) -> list[dict[str, Any]]:
    if not path or not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def save_store(path: str, rows: list[dict[str, Any]]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def safety_assessment(entry: dict[str, Any]) -> dict[str, Any]:
    """Install-eligibility যাচাই: license জানা, risk, trust tier, install mode।"""
    blockers: list[str] = []
    if str(entry.get("license") or "verify") == "verify":
        blockers.append("license-unknown: লাইসেন্স যাচাই বাকি")
    if str(entry.get("risk") or "") == "high":
        blockers.append("risk-high: admin security review লাগবে")
    if entry.get("trust_tier") not in ELIGIBLE_TRUST:
        blockers.append(f"trust-{entry.get('trust_tier')}: unverified source")
    if entry.get("install_mode") == "reference-only":
        blockers.append("reference-only: install mode নয়, শুধু তথ্য")
    return {
        "license": entry.get("license"),
        "risk": entry.get("risk"),
        "trust_tier": entry.get("trust_tier"),
        "install_mode": entry.get("install_mode"),
        "eligible": not blockers,
        "blockers": blockers,
    }


def make_proposals(recommendations: list[dict[str, Any]], catalog: list[dict[str, Any]],
                   existing: list[dict[str, Any]], now: str) -> list[dict[str, Any]]:
    """Scout recommendations → pending proposals (entry অনুযায়ী dedupe)।"""
    by_id = {e.get("id"): e for e in catalog}
    taken = {r.get("entry_id") for r in existing if r.get("status") in ("pending", "approved")}
    out: list[dict[str, Any]] = []
    n = len(existing)
    for rec in recommendations:
        eid = rec.get("id")
        if not eid or eid in taken or eid not in by_id:
            continue
        taken.add(eid)
        n += 1
        entry = by_id[eid]
        out.append({
            "id": f"prop-{n:04d}-{eid}",
            "entry_id": eid,
            "name": entry.get("name"),
            "kind": entry.get("kind"),
            "url": entry.get("url"),
            "repo": entry.get("repo"),
            "score": rec.get("score"),
            "matched_needs": rec.get("matched_needs") or [],
            "safety": safety_assessment(entry),
            "install_plan": {
                "mode": entry.get("install_mode"),
                "action": "register-staging-manifest (deploy-time connect/copy by admin)",
            },
            "status": "pending",
            "requested_by": "tiny-brain-scout",
            "created_at": now,
            "decided_by": None,
            "decided_at": None,
            "override_reason": None,
            "installed_at": None,
        })
    return out


def decide(rows: list[dict[str, Any]], proposal_id: str, approve: bool, approver: str,
           override_reason: str | None = None, now: str = "") -> dict[str, Any]:
    """pending proposal approve/reject। Ineligible approve হলে override_reason বাধ্যতামূলক।"""
    for r in rows:
        if r.get("id") != proposal_id:
            continue
        if r.get("status") != "pending":
            raise ValueError(f"proposal {proposal_id} already decided: status={r.get('status')}")
        safety = r.get("safety") or {}
        if approve and not safety.get("eligible") and not (override_reason or "").strip():
            raise ValueError(
                "safety-blocked approval needs override_reason: " + "; ".join(safety.get("blockers") or []))
        r["status"] = "approved" if approve else "rejected"
        r["decided_by"] = approver
        r["decided_at"] = now
        r["override_reason"] = (override_reason or None) if approve else None
        return r
    raise KeyError(f"proposal not found: {proposal_id}")


def load_staging(path: str) -> dict[str, Any]:
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("registered"), list):
            return data
    return {"registered": []}


def save_staging(path: str, staging: dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(staging, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def apply_installs(rows: list[dict[str, Any]], staging: dict[str, Any], now: str) -> dict[str, Any]:
    """Approved proposals → staging manifest-এ register (code execute হয় না)।"""
    registered = staging.setdefault("registered", [])
    done_ids = {r.get("entry_id") for r in registered}
    installed = skipped = 0
    for r in rows:
        if r.get("status") != "approved" or r.get("installed_at"):
            continue
        safety = r.get("safety") or {}
        if not safety.get("eligible") and not r.get("override_reason"):
            skipped += 1
            continue
        if r.get("entry_id") not in done_ids:
            registered.append({
                "entry_id": r.get("entry_id"),
                "name": r.get("name"),
                "kind": r.get("kind"),
                "install_mode": (r.get("install_plan") or {}).get("mode"),
                "url": r.get("url"),
                "repo": r.get("repo"),
                "proposal_id": r.get("id"),
                "registered_at": now,
                "decided_by": r.get("decided_by"),
                "override_reason": r.get("override_reason"),
            })
            done_ids.add(r.get("entry_id"))
        r["installed_at"] = now
        installed += 1
    return {"installed": installed, "skipped_ineligible": skipped}
