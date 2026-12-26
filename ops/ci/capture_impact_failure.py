#!/usr/bin/env python3
"""capture_impact_failure.py — Closed-loop CI/impact regression capture (Step 3).

বাংলা মন্তব্য: কোনো PR-এ CI failure বা missing_sibling_updates ধরা পড়লে:
  1. শুধু trusted, strictly-sanitized মেটাডেটা (PR#, ফাইল পাথ, failed_jobs,
     missing_siblings, affected services — কখনো raw PR title/body/diff নয়) থেকে
     F2-valid `failure:*` ট্রেস বানানো (`ingest_failure_trace` দিয়ে fail-closed যাচাই)।
  2. Idempotent JSONL স্পুলে (`CI_FAILURE_TRACE_OUT` বা temp spool; CLI `--append-intake`
     দিলে `infra/tiny-brain-distill/failure_traces.jsonl`) জমা করা।
  3. `QDRANT_URL` + `GEMINI_API_KEY` থাকলে `supremeai_memory`-তে deterministic UUIDv5
     পয়েন্ট হিসেবে upsert করা (source="ci_impact_loop"), fail-open ৫ সেকেন্ড টাইমআউটে।
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

if __package__ in (None, ""):
    import _repo_bootstrap  # noqa: F401
else:
    from ops.ci import _repo_bootstrap  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
APPS_ROOT = REPO_ROOT / "apps"
DISTILL_DIR = REPO_ROOT / "infra" / "tiny-brain-distill"
for _p in (str(REPO_ROOT), str(APPS_ROOT), str(DISTILL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ingest_failure_trace as intake  # noqa: E402
from apps.core.utils.api_key_resolver import resolve_numbered_key  # noqa: E402
from ops.ci.gemini_embedding import generate_embedding_gemini  # noqa: E402

_ROUTER_PATH = APPS_ROOT / "core" / "services" / "brain" / "router.py"


def _derive_plan_steps(goal: str) -> list[str]:
    """Load stdlib-only brain/router.py directly without triggering apps/core/services/__init__.py (httpx)."""
    try:
        spec = importlib.util.spec_from_file_location("_brain_router_stdlib", _ROUTER_PATH)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            plan = mod.build_route_plan(goal)
            steps = list((plan.get("strategy") or {}).get("steps") or [])
            if steps:
                return steps[:8]
    except Exception as exc:  # noqa: BLE001 - fail-open fallback on minimal CI runners
        print(f"::warning::brain router load skipped ({type(exc).__name__})", file=sys.stderr)
    return ["use_reasoning"]

_SAFE_PATH_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./-")
_SAFE_TEXT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _.,:;()/[]#-")
QDRANT_COLLECTION = "supremeai_memory"
QDRANT_SOURCE = "ci_impact_loop"


def safe_path(value: object, limit: int = 120) -> str:
    cleaned = "".join(ch for ch in str(value or "") if ch in _SAFE_PATH_CHARS).strip()
    return cleaned[:limit]


def safe_text(value: object, limit: int = 160) -> str:
    cleaned = "".join(ch for ch in str(value or "") if ch in _SAFE_TEXT_CHARS).strip()
    return " ".join(cleaned.split())[:limit]


def _valid_qdrant_url(url: str) -> bool:
    return url.startswith("https://") or url.startswith("http://127.0.0.1") or url.startswith("http://localhost")


def build_failure_trace(
    pr: int,
    paths: list[str],
    failed_jobs: list[str],
    missing_siblings: list[str],
    services: list[str],
    head_sha: str = "",
) -> dict[str, Any] | None:
    clean_paths = [p for p in (safe_path(x) for x in paths) if p][:8]
    clean_jobs = [j for j in (safe_text(x, 120) for x in failed_jobs) if j][:6]
    clean_siblings = [s for s in (safe_text(x, 160) for x in missing_siblings) if s][:4]
    clean_services = [s for s in (safe_path(x, 60) for x in services) if s][:6]

    if not clean_jobs and not clean_siblings:
        return None

    low_sha = str(head_sha or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{8,40}", low_sha):
        sha8 = low_sha[:8]
    else:
        basis = "|".join(clean_paths + clean_jobs + clean_siblings).encode("utf-8")
        sha8 = hashlib.sha256(basis).hexdigest()[:8]

    trace_id = f"failure:pr-{int(pr)}-{sha8}"
    provenance = f"failure_loop:pr-{int(pr)}-{sha8}"
    goal = (
        f"Analyze PR #{int(pr)} regression on files [{', '.join(clean_paths)}] "
        f"(services=[{', '.join(clean_services)}]; failed_jobs=[{', '.join(clean_jobs)}]; "
        f"missing_siblings=[{'; '.join(clean_siblings)}]). "
        "Plan root-cause impact verification and paired fixes."
    )[:1000]

    steps = _derive_plan_steps(goal)
    record: dict[str, Any] = {
        "trace_id": trace_id,
        "goal": goal,
        "strategy": {"key": "impact:regression", "steps": steps},
        "outcome": "success",
        "consent_to_learn": True,
        "verified": False,
        "source_kind": "export",
        "provenance": provenance,
        "verification": {"kind": "test", "reference": "tests/ci/test_capture_impact_failure.py"},
    }
    intake._validate_failure_trace(record, "capture_impact_failure")
    return record


def default_spool_path() -> Path:
    configured = os.environ.get("CI_FAILURE_TRACE_OUT", "").strip()
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "supremeai_failure_traces.jsonl"


def append_trace_jsonl(record: dict[str, Any], target_path: Path | None = None) -> bool:
    path = target_path or default_spool_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = intake.load_failure_traces(path)
    if any(t["trace_id"] == record["trace_id"] for t in existing):
        return False
    intake.ingest(record, path)
    return True


def upsert_qdrant_regression(
    record: dict[str, Any],
    *,
    pr: int,
    paths: list[str],
    failed_jobs: list[str],
    missing_siblings: list[str],
    services: list[str],
    qdrant_url: str | None = None,
    qdrant_key: str | None = None,
    gemini_key: str | None = None,
    embed_fn: Callable[[str, str, int], list[float] | None] = generate_embedding_gemini,
) -> bool:
    url_base = (qdrant_url if qdrant_url is not None else os.environ.get("QDRANT_URL", "")).strip()
    api_key = (qdrant_key if qdrant_key is not None else os.environ.get("QDRANT_API_KEY", "")).strip()
    g_key = (
        gemini_key
        if gemini_key is not None
        else (resolve_numbered_key("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "")
    ).strip()
    if not url_base or not _valid_qdrant_url(url_base) or not g_key:
        return False

    vector = embed_fn(record["goal"], g_key, 768)
    if not vector:
        return False

    point = {
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"supremeai:{record['trace_id']}")),
        "vector": vector,
        "payload": {
            "source": QDRANT_SOURCE,
            "trace_id": record["trace_id"],
            "pr": int(pr),
            "touched_files": [p for p in (safe_path(x) for x in paths) if p][:12],
            "failed_jobs": [j for j in (safe_text(x, 120) for x in failed_jobs) if j][:8],
            "missing_siblings": [s for s in (safe_text(x, 160) for x in missing_siblings) if s][:6],
            "services": [s for s in (safe_path(x, 60) for x in services) if s][:8],
            "summary": safe_text(record["goal"], 500),
        },
    }
    endpoint = f"{url_base.rstrip('/')}/collections/{QDRANT_COLLECTION}/points?wait=true"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"points": [point]}).encode("utf-8"),
        headers=headers,
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310 - validated https/loopback Qdrant URL from env config
            return resp.status in (200, 201)
    except Exception as exc:
        print(f"::warning::Qdrant regression upsert skipped ({type(exc).__name__})", file=sys.stderr)
        return False


def capture_from_review(
    pr: int,
    files: list[dict],
    ci: dict | None,
    impact: dict[str, Any],
    head_sha: str = "",
    *,
    spool_path: Path | None = None,
) -> dict[str, Any] | None:
    if os.environ.get("CI_FAILURE_LOOP", "1").strip() == "0":
        return None
    try:
        paths = [str(f.get("filename") or "") for f in files if f.get("filename")]
        failed_jobs = list((ci or {}).get("failed_jobs") or []) if (ci or {}).get("state") == "failure" else []
        missing_siblings = list(impact.get("missing_sibling_updates") or [])
        services = list(impact.get("render_services_redeployed") or [])
        record = build_failure_trace(pr, paths, failed_jobs, missing_siblings, services, head_sha)
        if record is None:
            return None
        spooled = append_trace_jsonl(record, spool_path)
        qdrant_ok = upsert_qdrant_regression(
            record, pr=pr, paths=paths, failed_jobs=failed_jobs,
            missing_siblings=missing_siblings, services=services,
        )
        return {"trace_id": record["trace_id"], "spooled": spooled, "qdrant": qdrant_ok}
    except Exception as exc:
        print(f"::warning::capture_impact_failure skipped ({type(exc).__name__})", file=sys.stderr)
        return None


def self_test() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        spool = Path(tmp) / "spool.jsonl"
        rec = build_failure_trace(
            9999,
            ["infra/tiny-brain-distill/banglish_intent_knowledge.json"],
            ["PR Tests (Tier 2 battery)"],
            ["infra/tiny-brain-distill/traces_seed.jsonl not changed"],
            [],
            "deadbeef" * 5,
        )
        assert rec is not None  # nosec B101 - hermetic self-test sanity check
        assert append_trace_jsonl(rec, spool) is True  # nosec B101 - hermetic self-test sanity check
        assert append_trace_jsonl(rec, spool) is False  # nosec B101 - idempotent duplicate check
        assert len(intake.load_failure_traces(spool)) == 1  # nosec B101 - hermetic self-test sanity check
    print("capture_impact_failure self-test: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Closed-loop CI/impact regression capture")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--append-intake", help="JSON file with one F2 failure trace to append to failure_traces.jsonl")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.append_intake:
        rec = json.loads(Path(args.append_intake).read_text(encoding="utf-8"))
        added = append_trace_jsonl(rec, intake.DEFAULT_INTAKE)
        print(f"intake_appended={added} trace_id={rec.get('trace_id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
