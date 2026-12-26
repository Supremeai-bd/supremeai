#!/usr/bin/env python3
"""pr_impact_context.py — PR-এর deterministic blast-radius (AI PR Review-এর জন্য)।

বাংলা মন্তব্য: LLM-কে শুধু diff না দিয়ে রিপোর SSOT config থেকে গণনা করা "কোথায় কী
প্রভাব পড়বে" ম্যাপ দেওয়া হয় — hallucination নয়, প্রতিটি তথ্য ফাইল থেকে আসে:
  1. config/service_registry.yaml → কোন Render সার্ভিস redeploy হবে (watch_paths − exclude_paths)
  2. ops/ci/repo_sync_manifest.yml → কোন ফাইল supremeai-public-এ sync/twin হয়
  3. ops/ci/line_budget_guard.py BUDGETS → কোন budgeted monolith ছোঁয়া হয়েছে
  4. sibling-rule টেবিল → একসাথে বদলাতে হয় এমন জোড়া (corpus ↔ dataset rebuild ইত্যাদি)
কোনো উৎস পড়া না গেলে সেই অংশ চুপচাপ বাদ যায় (fail-open — review কখনো ভাঙবে না)।
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "config" / "service_registry.yaml"
SYNC_MANIFEST = REPO_ROOT / "ops" / "ci" / "repo_sync_manifest.yml"
LINE_BUDGET = REPO_ROOT / "ops" / "ci" / "line_budget_guard.py"

# বাংলা: (trigger glob, অবশ্যই-সাথে-বদলাতে-হবে glob, কারণ) — অতীতের আসল CI ব্যর্থতা থেকে।
SIBLING_RULES: tuple[tuple[str, str, str], ...] = (
    ("infra/tiny-brain-distill/*_knowledge.json", "infra/tiny-brain-distill/traces_seed.jsonl",
     "corpus changed: re-run make_seed_traces.py + build_trace_dataset.py (manifest coverage gate)"),
    ("infra/hf-tiny-brain-space/security_intent_training.jsonl", "tests/test_tiny_brain_service.py",
     "security corpus row count changed: update expected train/validation counts"),
    ("apps/*/api/routes/*.py", "config/openapi_operations_inventory.json",
     "route surface changed: regenerate the OpenAPI operations inventory"),
    (".github/constitution/rules.yml", "AGENTS.md",
     "constitution changed: regenerate AGENTS.md (generate_agents_md.py drift check)"),
    ("infra/mcp-control-plane/src/tools/*.ts", "infra/mcp-control-plane/src/policy/tool-visibility.ts",
     "new/renamed Tower tool: check tool-visibility + tool_access_policy grants"),
)
MAX_ITEMS = 12


def _glob_hit(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def affected_services(paths: list[str], registry: dict | None = None) -> list[str]:
    if registry is None:
        try:
            import yaml
            registry = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - fail-open
            return []
    out: list[str] = []
    for name, spec in (registry.get("services") or {}).items():
        if not isinstance(spec, dict) or spec.get("status") == "retired":
            continue
        watch, exclude = spec.get("watch_paths") or [], spec.get("exclude_paths") or []
        if any(_glob_hit(p, watch) and not _glob_hit(p, exclude) for p in paths):
            out.append(str(name))
    return sorted(out)


def synced_paths(paths: list[str], manifest: dict | None = None) -> dict[str, list[str]]:
    if manifest is None:
        try:
            import yaml
            manifest = yaml.safe_load(SYNC_MANIFEST.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - fail-open
            return {}
    result: dict[str, list[str]] = {}
    for zone in ("two_way", "unsynced"):
        spec = manifest.get(zone) or {}
        dirs = [d.rstrip("/") + "/" for d in spec.get("dirs") or []]
        files = set(spec.get("files") or [])
        hits = [p for p in paths if p in files or any(p.startswith(d) for d in dirs)]
        if hits:
            result[zone] = hits[:MAX_ITEMS]
    mirror = [p for p in paths if p.startswith("public-mirror/")]
    if mirror:
        result["public_mirror"] = mirror[:MAX_ITEMS]
    return result


def budgeted_files(paths: list[str], source: str | None = None) -> dict[str, int]:
    if source is None:
        try:
            source = LINE_BUDGET.read_text(encoding="utf-8")
        except OSError:
            return {}
    budgets = {m.group(1): int(m.group(2)) for m in re.finditer(r'"([^"]+\.\w+)":\s*(\d+)', source)}
    return {p: budgets[p] for p in paths if p in budgets}


def missing_siblings(paths: list[str]) -> list[str]:
    changed = set(paths)
    notes: list[str] = []
    for trigger, sibling, reason in SIBLING_RULES:
        if any(fnmatch.fnmatchcase(p, trigger) for p in changed) and not any(
                fnmatch.fnmatchcase(p, sibling) for p in changed):
            notes.append(f"{sibling} not changed — {reason}")
    return notes


def build_impact(files: list[dict]) -> dict[str, Any]:
    paths = [str(f.get("filename") or "") for f in files if f.get("filename")]
    impact: dict[str, Any] = {
        "render_services_redeployed": affected_services(paths),
        "cross_repo_sync": synced_paths(paths),
        "line_budgeted_files": budgeted_files(paths),
        "missing_sibling_updates": missing_siblings(paths),
    }
    return {k: v for k, v in impact.items() if v}


def render_impact(impact: dict[str, Any]) -> str:
    if not impact:
        return "- (no service, sync, budget or sibling impact detected)"
    lines = []
    for key, value in impact.items():
        lines.append(f"- {key}: {value}")
    return "\n".join(lines)
