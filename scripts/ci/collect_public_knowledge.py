#!/usr/bin/env python3
"""Public-repo AI knowledge share collector (supremeai-public → candidate DB).

বাংলা মন্তব্য (owner directive 2026-11-29): supremeai-public রিপোতে কাজ করা AI
এজেন্টরাও (Arena, Claude, Copilot, Gemini, Cursor ইত্যাদি) JSON ফরম্যাটে জ্ঞান
শেয়ার করতে পারে — `knowledge-share/<slug>.json` ফাইল commit করার মাধ্যমে। এই
collector সেগুলো GitHub API বা লোকাল Lane K mirror (`--from-dir
knowledge-inbox/public`) থেকে পড়ে, hygiene guard (সিক্রেট/`.onion`/প্রম্পট-
ইনজেকশন) চালিয়ে, এবং **শুধুমাত্র** `ai_decision_candidates` টেবিলে
`pending_verification` স্ট্যাটাসে stage করে — কখনো সরাসরি `ai_verified_memories`-এ
নয়। Promotion কেবল অনুমোদিত reviewer-এর অ্যাপ্রুভালের পর (fail-closed, Rule 13)।

বাংলা মন্তব্য (starvation fix, migration plan §6.8): আগে দুই collect পাথই sorted
files-এ `[:MAX_FILES_PER_RUN]` করত — 100 packet-এ প্রথম 50 stage হওয়ার পর একই
first-50 প্রতি run-এ বেছে নেওয়ায় বাকি 50 কখনো পৌঁছাত না। এখন discovery/validation
unbounded; per-run cap শুধু `stage_candidate_rows`-এ, dedupe-এর **পরে** — অর্থাৎ
already-staged packet কখনো নতুন packet-এর budget খেয়ে ফেলে না। Run summary সৎভাবে
`COMPLETE` বনাম `PARTIAL(backlog=N)` দেখায় এবং accounting invariant ধরে রাখে:
`discovered = staged + already_staged + failed + backlog + rejected`।

Packet স্কিমা (আর `ai_knowledge_exchange.normalize_share_packet`-এর সাথে সামঞ্জস্য):
    {"agent_name": ..., "domain": ..., "topic": ..., "insight": ...,
     "pitfalls": [...], "reusable_pattern": ..., "touched_files": [...],
     "source": ..., "confidence": 0.0-1.0}

Stage হওয়া row-এর `record_json.reasoning_pattern` runtime recall
(`core/services/knowledge/recall.py`) দিয়ে পড়া যায় — অর্থাৎ অনুমোদিত হলে
public-repo এজেন্টদের শিক্ষা সরাসরি সিস্টেমের উত্তরে কাজে লাগে।
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import urllib.error
from pathlib import Path
from typing import Any, Callable

import _repo_bootstrap  # noqa: F401 — স্ট্যান্ডঅ্যালোন-রান bootstrap (single-path helper, live: ops-maintenance auto-PR জব 2026-12-01)

from scripts.ci.ai_knowledge_exchange import _gh_api_get, normalize_share_packet
from scripts.ci.ingest_pr_knowledge import post_to_supabase
from scripts.ci.supabase_rest import rest_json

DEFAULT_PUBLIC_REPO = "Supremeai-bd/supremeai-public"
PACKET_DIR = "knowledge-share"
PACKET_SCHEMA = "ai-knowledge-share-packet/1"
CANDIDATES_TABLE = "ai_decision_candidates"

#: বাংলা মন্তব্য: শুধু সংস্থার নিজের রিপো থেকে সংগ্রহ — যেকোনো বহিঃস্থ রিপো নিষিদ্ধ (Rule 12: source legitimacy)।
_REPO_SLUG_RE = re.compile(r"^Supremeai-bd/[A-Za-z0-9_.\-]+$")
MAX_FILE_BYTES = 64_000
#: বাংলা মন্তব্য (starvation fix): প্রতি run-এ সর্বোচ্চ যতটি **নতুন** (unprocessed)
#: packet stage হয়। Discovery/validation unbounded — cap কেবল `stage_candidate_rows`-এ,
#: dedupe-এর পরে, যাতে already-staged packet নতুন packet-এর budget খেয়ে না ফেলে।
MAX_FILES_PER_RUN = 50
_REASONING_STEPS_CAP = 4
_STOP_CONDITIONS_CAP = 4


class PublicSourceUnavailable(RuntimeError):
    """GitHub সোর্স পড়া গেল না — সৎ SKIP, কোনো ভান করা 'সংগ্রহ সফল' নয়।"""


def _canonical_packet_sha256(packet: dict[str, Any]) -> str:
    """Deterministic sha256 — একই packet বারবার stage হওয়া বন্ধ (idempotency)।"""
    canonical = json.dumps(packet, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def packet_to_candidate_row(
    packet: dict[str, Any],
    repo: str,
    source_path: str,
    commit_sha: str,
) -> dict[str, Any]:
    """Normalized packet → `ai_decision_candidates` row (pending_verification only)।"""
    pattern = {
        "task_family": str(packet.get("domain") or "other"),
        "approach": str(packet.get("insight") or ""),
        "steps": [
            s
            for s in (
                [str(packet.get("insight") or "")] + ([str(packet.get("reusable_pattern"))] if packet.get("reusable_pattern") else [])
            )
            if s.strip()
        ][:_REASONING_STEPS_CAP],
        "stop_conditions": [str(p) for p in (packet.get("pitfalls") or []) if str(p).strip()][: _STOP_CONDITIONS_CAP],
        "alternatives_rejected": [],
    }
    sha12 = (commit_sha or "unknown")[:12]
    return {
        "repo": repo,
        "source_kind": "public_repo",
        "source_number": 0,
        "commit_sha": commit_sha or None,
        "agent": str(packet.get("agent_name") or "external-ai"),
        "task_type": str(packet.get("domain") or "other"),
        "task_ref": f"public:{source_path}@{sha12}",
        "decision": str(packet.get("topic") or ""),
        "reason": str(packet.get("insight") or "")[:240],
        "record_json": {
            "schema": PACKET_SCHEMA,
            "repo": repo,
            "source_path": source_path,
            "source_commit": commit_sha or None,
            "packet": packet,
            "reasoning_pattern": pattern,
        },
        "status": "pending_verification",
        "record_sha256": _canonical_packet_sha256(packet),
    }


def _normalize_or_reject(
    parsed: Any,
    repo: str,
    source_path: str,
    rejected: list[dict[str, str]],
) -> dict[str, Any] | None:
    packet = normalize_share_packet(parsed, default_source=f"{repo}:{source_path}")
    if packet is None:
        rejected.append({"path": source_path, "reason": "hygiene guard or schema validation failed"})
    return packet


def _validate_local_packet_file(path: Path) -> tuple[Any, str | None]:
    """Lane K লোকাল ফাইল guard — GitHub পাথের সমান নিয়মে flat regular `.json`।

    বাংলা মন্তব্য (size-check asymmetry fix, migration plan §6.8): আগে
    `collect_from_dir()` সরাসরি `read_text()` করত — 64 KB cap, strict UTF-8,
    symlink/executable rejection ছিল শুধু GitHub পাথে। এখন দুই স্তরেই একই নিয়ম।
    """
    if path.is_symlink():
        return None, "symlink rejected (Lane K: flat regular files only)"
    if not path.is_file():
        return None, "not a regular file (flat knowledge-share/*.json lane)"
    st = path.stat()
    if stat.S_IMODE(st.st_mode) & 0o111:
        return None, "executable bit rejected (knowledge packets are data, not code)"
    if st.st_size > MAX_FILE_BYTES:
        return None, f"file exceeds {MAX_FILE_BYTES}-byte cap"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"unreadable: {exc}"
    try:
        text = raw.decode("utf-8")  # বাংলা: strict UTF-8 — ভাঙা encoding সৎ reject, crash নয়।
    except UnicodeDecodeError as exc:
        return None, f"not valid UTF-8: {exc}"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, f"unreadable or invalid JSON: {exc}"


def collect_from_dir(packets_dir: Path, repo: str) -> tuple[list[dict[str, Any]], list[dict[str, str]], str]:
    """লোকাল `knowledge-share/` ডিরেক্টরি থেকে সংগ্রহ (টেস্ট ও Lane K mirror ব্যবহার)।

    বাংলা মন্তব্য (starvation fix): আর কোনো `[:MAX_FILES_PER_RUN]` truncation নেই —
    সব discovered flat `*.json` ফাইল validation পায় (silent truncation = 0);
    nested ফাইল flat lane-এর অংশ নয়, তাই discover-ই হয় না।
    """
    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    if not packets_dir.is_dir():
        return rows, rejected, "missing"
    files = sorted(packets_dir.glob("*.json"))
    for path in files:
        parsed, reason = _validate_local_packet_file(path)
        if reason is not None:
            rejected.append({"path": path.name, "reason": reason})
            continue
        packet = _normalize_or_reject(parsed, repo, path.name, rejected)
        if packet is not None:
            rows.append(packet_to_candidate_row(packet, repo, f"{PACKET_DIR}/{path.name}", ""))
    return rows, rejected, "ok"


def _gh_get(endpoint: str) -> Any:
    """`ai_knowledge_exchange._gh_api_get` র‍্যাপার — 404-কে honest missing হিসেবে মানে।"""
    try:
        return _gh_api_get(endpoint)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise PublicSourceUnavailable(f"GitHub API {exc.code} on {endpoint}") from exc
    except Exception as exc:  # network/DNS/timeout — সৎ unavailable
        raise PublicSourceUnavailable(f"GitHub source unavailable: {exc}") from exc


def collect_from_github(repo: str) -> tuple[list[dict[str, Any]], list[dict[str, str]], str]:
    """GitHub API দিয়ে public রিপোর `knowledge-share/*.json` সংগ্রহ (provenance = head commit)।"""
    meta = _gh_get(f"repos/{repo}")
    if not isinstance(meta, dict) or not meta.get("default_branch"):
        raise PublicSourceUnavailable(f"repo metadata unavailable for {repo}")
    branch = str(meta["default_branch"])
    head = _gh_get(f"repos/{repo}/commits/{branch}")
    head_sha = str(head.get("sha") or "") if isinstance(head, dict) else ""

    listing = _gh_get(f"repos/{repo}/contents/{PACKET_DIR}?ref={branch}")
    if listing is None:
        return [], [], "missing"  # বাংলা: এখনো কেউ packet দেয়নি — সৎ শূন্য, ত্রুটি নয়।
    if not isinstance(listing, list):
        raise PublicSourceUnavailable(f"unexpected contents listing for {PACKET_DIR}")

    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    files = [e for e in listing if isinstance(e, dict) and e.get("type") == "file" and str(e.get("name", "")).endswith(".json")]
    # বাংলা (starvation fix): কোনো `[:MAX_FILES_PER_RUN]` truncation নয় — সব discovered
    # entry-র content এনে record_sha256 বের হয়, dedupe-এর আগেই; per-run cap এখন শুধু
    # `stage_candidate_rows`-এ unprocessed packet-এ। (GitHub contents API প্রতি ডিরেক্টরিতে
    # ≤1000 entry দেয় — সে সীমা ছাড়ালে API নিজেই সৎ error দেবে, নীরব কাটা নয়।)
    for entry in files:
        name = str(entry.get("name") or "")
        if int(entry.get("size") or 0) > MAX_FILE_BYTES:
            rejected.append({"path": name, "reason": f"file exceeds {MAX_FILE_BYTES}-byte cap"})
            continue
        detail = _gh_get(f"repos/{repo}/contents/{entry.get('path')}?ref={head_sha or branch}")
        if not isinstance(detail, dict) or not detail.get("content"):
            rejected.append({"path": name, "reason": "content unavailable"})
            continue
        try:
            decoded = base64.b64decode(str(detail["content"])).decode("utf-8")
            parsed = json.loads(decoded)
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"path": name, "reason": f"invalid JSON: {exc}"})
            continue
        packet = _normalize_or_reject(parsed, repo, f"{PACKET_DIR}/{name}", rejected)
        if packet is not None:
            rows.append(packet_to_candidate_row(packet, repo, f"{PACKET_DIR}/{name}", head_sha))
    return rows, rejected, "ok"


def _fetch_existing_shas(url: str, key: str, shas: list[str]) -> list[str]:
    """PostgREST GET — কোন sha গুলো already staged (idempotency যাচাই)।"""
    found: list[str] = []
    for chunk_start in range(0, len(shas), 25):
        chunk = shas[chunk_start : chunk_start + 25]
        in_list = ",".join(f'"{s}"' for s in chunk)
        data = rest_json(url, key, "GET", f"{CANDIDATES_TABLE}?record_sha256=in.({in_list})&select=record_sha256")
        found.extend(str(item.get("record_sha256")) for item in data if isinstance(item, dict))
    return found


def stage_candidate_rows(
    rows: list[dict[str, Any]],
    supabase_url: str,
    supabase_key: str,
    post_fn: Callable[[str, str, str, dict[str, Any]], bool] = post_to_supabase,
    fetch_existing_fn: Callable[[str, str, list[str]], list[str]] = _fetch_existing_shas,
) -> dict[str, int]:
    """শুধুমাত্র `pending_verification` stage — dedupe-এর **পরে** unprocessed cap, fail-closed।

    বাংলা মন্তব্য (starvation fix): `MAX_FILES_PER_RUN` এখন *নতুন* row-এর cap।
    already-staged packet budget খেয়ে ফেলে না; বাকি নতুন packet গুলো explicit
    `backlog` — পরের run-এ এগিয়ে যায়, হারায় না। Invariant:
    `valid_rows = staged + already_staged + failed + backlog`।
    """
    summary = {"already_staged": 0, "staged": 0, "failed": 0, "backlog": 0}
    if not rows:
        return summary

    try:
        existing = set(fetch_existing_fn(supabase_url, supabase_key, [str(r.get("record_sha256") or "") for r in rows]))
    except Exception as exc:
        # বাংলা: dedupe যাচাই না পারলে stage করা যাবে না — সৎ skip, দুইবার লেখার ঝুঁকি নয়।
        raise PublicSourceUnavailable(f"dedupe check unavailable, nothing staged: {exc}") from exc

    new_rows = [r for r in rows if r.get("record_sha256") not in existing]
    summary["already_staged"] = len(rows) - len(new_rows)
    to_stage = new_rows[:MAX_FILES_PER_RUN]
    summary["backlog"] = len(new_rows) - len(to_stage)
    for row in to_stage:
        if post_fn(supabase_url, supabase_key, CANDIDATES_TABLE, row):
            summary["staged"] += 1
        else:
            summary["failed"] += 1
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect supremeai-public JSON knowledge packets into the candidate DB")
    parser.add_argument("--repo", default=DEFAULT_PUBLIC_REPO, help="public repo slug (must be Supremeai-bd/*)")
    parser.add_argument("--from-dir", default="", help="collect from a local knowledge-share dir instead of GitHub (validation/tests)")
    parser.add_argument("--stage", action="store_true", help="stage valid packets as pending_verification candidates (default: validate only)")
    args = parser.parse_args(argv)

    if not _REPO_SLUG_RE.match(args.repo):
        print(f"::error::Refusing non-organization repo slug: {args.repo}", file=sys.stderr)
        return 2

    if args.from_dir:
        rows, rejected, status = collect_from_dir(Path(args.from_dir), args.repo)
    else:
        try:
            rows, rejected, status = collect_from_github(args.repo)
        except PublicSourceUnavailable as exc:
            print(f"::warning::[public-knowledge] SKIPPED — {exc}", file=sys.stderr)
            print(f"Public knowledge collection SKIPPED (source unavailable): {exc}")
            return 0  # বাংলা: সৎ skip — pipeline ব্লক নয়, ভান করা সাফল্যও নয়।

    valid = len(rows)
    print(f"[public-knowledge] repo={args.repo} packets_found={valid + len(rejected)} valid={valid} rejected={len(rejected)}")
    for item in rejected:
        print(f"  REJECTED {item['path']}: {item['reason']}")

    if not args.stage:
        print("[public-knowledge] Validation only — nothing was staged or promoted.")
        return 0
    if status == "missing":
        print("[public-knowledge] No knowledge-share directory yet — nothing to stage.")
        return 0

    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        print("::warning::[public-knowledge] SUPABASE_URL/SERVICE_ROLE_KEY missing — staging skipped honestly.", file=sys.stderr)
        print("[public-knowledge] Validated only; staging skipped (no credentials). Nothing stored or promoted.")
        return 0

    try:
        summary = stage_candidate_rows(rows, url, key)
    except PublicSourceUnavailable as exc:
        print(f"::warning::[public-knowledge] SKIPPED — {exc}", file=sys.stderr)
        return 0
    print(
        f"[public-knowledge] staged={summary['staged']} already_staged={summary['already_staged']} "
        f"failed={summary['failed']} backlog={summary['backlog']} "
        f"(all pending_verification — promotion needs an authorized reviewer)"
    )
    # বাংলা: সৎ accounting — Phase 3 fixture invariant: discovered = staged +
    # already_staged + failed + backlog + rejected (silent truncation = 0)।
    print(
        f"[public-knowledge] accounting: discovered={valid + len(rejected)} = "
        f"staged({summary['staged']}) + already_staged({summary['already_staged']}) + "
        f"failed({summary['failed']}) + backlog({summary['backlog']}) + rejected({len(rejected)})"
    )
    if summary["backlog"]:
        print(f"::notice::[public-knowledge] run status: PARTIAL(backlog={summary['backlog']}) — re-run to drain unprocessed packets", file=sys.stderr)
        print(f"[public-knowledge] run status: PARTIAL(backlog={summary['backlog']})")
    else:
        print("[public-knowledge] run status: COMPLETE")
    if summary["failed"]:
        print("::error::Some packets failed to stage; nothing was silently dropped.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
