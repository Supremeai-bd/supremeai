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
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "config" / "service_registry.yaml"
SYNC_MANIFEST = REPO_ROOT / "ops" / "ci" / "repo_sync_manifest.yml"
LINE_BUDGET = REPO_ROOT / "ops" / "ci" / "line_budget_guard.py"
FAILURE_INTAKE = REPO_ROOT / "infra" / "tiny-brain-distill" / "failure_traces.jsonl"
_SAFE_REGRESSION_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _.,:;()/[]#-")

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


def _sanitize_regression(text: str, limit: int = 180) -> str:
    cleaned = "".join(ch for ch in str(text or "") if ch in _SAFE_REGRESSION_CHARS)
    return " ".join(cleaned.split())[:limit]


def _fetch_qdrant_regressions(qdrant_url: str | None = None, qdrant_key: str | None = None) -> list[dict]:
    url_base = (qdrant_url if qdrant_url is not None else os.environ.get("QDRANT_URL", "")).strip()
    api_key = (qdrant_key if qdrant_key is not None else os.environ.get("QDRANT_API_KEY", "")).strip()
    if not url_base or not (
        url_base.startswith("https://")
        or url_base.startswith("http://127.0.0.1")
        or url_base.startswith("http://localhost")
    ):
        return []
    endpoint = f"{url_base.rstrip('/')}/collections/supremeai_memory/points/scroll"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key
    body = {
        "limit": 25,
        "with_payload": True,
        "with_vector": False,
        "filter": {"must": [{"key": "source", "match": {"value": "ci_impact_loop"}}]},
    }
    req = urllib.request.Request(endpoint, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:  # nosec B310 - validated https/loopback Qdrant URL from env config
            data = json.loads(resp.read().decode("utf-8"))
        points = (data.get("result") or {}).get("points") or []
        return [p.get("payload") or {} for p in points if isinstance(p, dict)]
    except Exception:  # noqa: BLE001 - fail-open: recall never blocks review
        return []


def past_regressions(
    paths: list[str],
    *,
    intake_paths: tuple[Path, ...] | None = None,
    qdrant_points: list[dict] | None = None,
) -> list[str]:
    if not paths:
        return []
    candidates: list[dict] = []
    files = intake_paths if intake_paths is not None else tuple(
        p for p in (
            FAILURE_INTAKE,
            Path(os.environ["CI_FAILURE_TRACE_OUT"]) if os.environ.get("CI_FAILURE_TRACE_OUT", "").strip() else None,
        )
        if p is not None
    )
    for fp in files:
        if not fp.is_file():
            continue
        try:
            for line in fp.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                if isinstance(item, dict) and item.get("goal"):
                    candidates.append({"trace_id": item.get("trace_id", ""), "summary": item.get("goal", "")})
        except Exception:  # noqa: BLE001 - fail-open
            continue
    for payload in (qdrant_points if qdrant_points is not None else _fetch_qdrant_regressions()):
        if isinstance(payload, dict):
            candidates.append(payload)

    hits: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        touched = item.get("touched_files") or []
        summary = str(item.get("summary") or "")
        if any(p in touched or p in summary for p in paths):
            note = _sanitize_regression(f"{item.get('trace_id', 'regression')}: {summary}")
            if note and note not in seen:
                seen.add(note)
                hits.append(note)
                if len(hits) >= 5:
                    break
    return hits


def build_impact(files: list[dict]) -> dict[str, Any]:
    paths = [str(f.get("filename") or "") for f in files if f.get("filename")]
    impact: dict[str, Any] = {
        "render_services_redeployed": affected_services(paths),
        "cross_repo_sync": synced_paths(paths),
        "line_budgeted_files": budgeted_files(paths),
        "missing_sibling_updates": missing_siblings(paths),
        "past_regressions": past_regressions(paths),
    }
    return {k: v for k, v in impact.items() if v}


def render_impact(impact: dict[str, Any]) -> str:
    if not impact:
        return "- (no service, sync, budget or sibling impact detected)"
    lines = []
    for key, value in impact.items():
        lines.append(f"- {key}: {value}")
    return "\n".join(lines)
