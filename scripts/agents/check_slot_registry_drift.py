#!/usr/bin/env python3
"""check_slot_registry_drift.py — single-source-of-truth gate for slot governance.

#1821: the agent slot -> role mapping historically existed in FIVE conflicting
copies. This gate enforces that `docs/master_docs/AGENT_SLOT_REGISTRY.yaml`
is the ONLY source of truth and every other surface agrees with (or derives
from) it:

  1. backend/core/agent_registry.json   -> must NOT claim slots/branches/merge authority
  2. scripts/agents/dispatch_task_all_agents.py -> must stay deleted (broadcast START_TASK to every
     agent violated anti-stampede; queue-driven continuous_agent_loop replaced it — #892 batch 13)
  3. docs/agents/heartbeat-integration.md -> slot/tool table must match the YAML
  4. scripts/agents/agent_bot_registry.py -> must stay deleted (5th conflicting copy)
  5. scripts/git/push_as_agent.py         -> bot-credential map only (no role claims)

Exit codes: 0 = no drift, 1 = drift detected (push/CI must fail).

Usage:
    python3 scripts/agents/check_slot_registry_drift.py            # human output
    python3 scripts/agents/check_slot_registry_drift.py --quiet    # gate mode
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
YAML_PATH = REPO_ROOT / "docs" / "master_docs" / "AGENT_SLOT_REGISTRY.yaml"
JSON_REGISTRY_PATH = REPO_ROOT / "backend" / "core" / "agent_registry.json"
DISPATCH_PATH = REPO_ROOT / "scripts" / "agents" / "dispatch_task_all_agents.py"
HEARTBEAT_DOC_PATH = REPO_ROOT / "docs" / "agents" / "heartbeat-integration.md"
DEAD_REGISTRY_PATH = REPO_ROOT / "scripts" / "agents" / "agent_bot_registry.py"
PUSH_AS_AGENT_PATH = REPO_ROOT / "scripts" / "git" / "push_as_agent.py"

issues: list[str] = []


def fail(msg: str) -> None:
    issues.append(msg)


def load_yaml_slots() -> dict:
    """Return {slot_id: {'tool': str, 'active': bool}} from the governance YAML."""
    import yaml

    data = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8"))
    slots: dict = {}
    for slot in data.get("slots", []):
        slot_id = str(slot.get("slot", ""))
        if slot_id.startswith("agent-"):
            slots[slot_id] = {
                "tool": str(slot.get("tool", "")).strip(),
                "active": bool(slot.get("active", False)),
            }
    return slots


def check_json_registry() -> None:
    """agent_registry.json must be persona metadata only — zero governance claims."""
    if not JSON_REGISTRY_PATH.exists():
        return  # deleted entirely is also fine
    text = JSON_REGISTRY_PATH.read_text(encoding="utf-8")
    data = json.loads(text)
    for name, entry in data.items():
        if not isinstance(entry, dict):
            continue
        if (
            "metadata" in entry
            and isinstance(entry["metadata"], dict)
            and entry["metadata"].get("slot")
        ):
            fail(
                f"agent_registry.json: entry '{name}' has metadata.slot — slot claims belong to the governance YAML"
            )
        if "merge_pull_requests" in entry.get("permissions", []):
            fail(
                f"agent_registry.json: entry '{name}' claims 'merge_pull_requests' — merge authority is governed by the charter/pr-helper lane"
            )
        for field in ("description", "system_prompt"):
            val = str(entry.get(field, ""))
            if re.search(r"[Pp]ersistent branch:\s*agent-\d+", val):
                fail(
                    f"agent_registry.json: entry '{name}' {field} claims a persistent branch — branch slots belong to the governance YAML"
                )


def check_dispatch_script() -> None:
    """The broadcast dispatcher must stay deleted (dead-code audit batch 13, #892).

    It sent START_TASK to every agent at once — the stampede pattern the queue-
    driven ``continuous_agent_loop`` replaced — and it crashed on the missing
    slot YAML. A resurrected copy would be a second slot->role source again.
    """
    if DISPATCH_PATH.exists():
        fail(
            "scripts/agents/dispatch_task_all_agents.py exists again — the broadcast dispatcher "
            "must stay deleted (anti-stampede; continuous_agent_loop owns dispatch, #892)"
        )


def check_heartbeat_doc() -> None:
    """Every slot row in the integration table must match the YAML tool + active flag."""
    if not HEARTBEAT_DOC_PATH.exists():
        return
    yaml_slots = load_yaml_slots()
    row_re = re.compile(r"^\|\s*(agent-\d+)\s*\|([^|]*)\|([^|]*)\|")
    seen: set[str] = set()
    for raw in HEARTBEAT_DOC_PATH.read_text(encoding="utf-8").splitlines():
        m = row_re.match(raw.strip())
        if not m:
            continue
        slot_id, tool_cell, active_cell = (
            m.group(1),
            m.group(2).strip(),
            m.group(3).strip(),
        )
        if slot_id not in yaml_slots:
            continue  # table may document retired slots; YAML governs live slots
        seen.add(slot_id)
        want_tool, want_active = (
            yaml_slots[slot_id]["tool"],
            yaml_slots[slot_id]["active"],
        )
        if want_tool and not tool_cell.startswith(want_tool):
            fail(
                f"heartbeat-integration.md: row {slot_id} tool '{tool_cell}' != YAML '{want_tool}'"
            )
        row_active = "✅" in active_cell or "✅" in tool_cell
        if row_active != want_active:
            state = "✅ active" if want_active else "❌ standby"
            fail(
                f"heartbeat-integration.md: row {slot_id} active flag ({'✅' if row_active else '❌'}) != YAML ({state})"
            )


def check_dead_registry() -> None:
    if DEAD_REGISTRY_PATH.exists():
        fail(
            "scripts/agents/agent_bot_registry.py still exists — the 5th conflicting registry copy must stay deleted (#1821)"
        )


def check_push_as_agent() -> None:
    """push_as_agent.py may hold bot CREDENTIALS only — no role/branch claims."""
    if not PUSH_AS_AGENT_PATH.exists():
        return
    text = PUSH_AS_AGENT_PATH.read_text(encoding="utf-8")
    if re.search(
        r"(?:from\s+agent_bot_registry\s+import|import\s+agent_bot_registry)", text
    ):
        fail("push_as_agent.py: still imports the deleted agent_bot_registry")
    if re.search(r'"role"\s*:', text):
        fail(
            "push_as_agent.py: claims role mapping — roles belong to the governance YAML"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true", help="print failures only")
    args = parser.parse_args()

    if not YAML_PATH.exists():
        print(f"❌ governance YAML missing: {YAML_PATH}")
        return 1

    check_json_registry()
    check_dispatch_script()
    check_heartbeat_doc()
    check_dead_registry()
    check_push_as_agent()

    if issues:
        print(
            f"❌ [slot-registry-drift] {len(issues)} drift violation(s) vs AGENT_SLOT_REGISTRY.yaml (#1821):"
        )
        for i in issues:
            print(f"   - {i}")
        print(
            "   Fix: make the offending file agree with docs/master_docs/AGENT_SLOT_REGISTRY.yaml."
        )
        return 1

    if not args.quiet:
        print(
            "✅ [slot-registry-drift] all registry surfaces agree with AGENT_SLOT_REGISTRY.yaml (single source of truth)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
