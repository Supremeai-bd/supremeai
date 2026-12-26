#!/usr/bin/env python3
"""MCP Tower live conformance probe — stale-build guard (fail-loud).

# বাংলা মন্তব্য (FinalAuditMCPCheck, Job 582235 / Issue #2694):

# লাইভ Tower-এর tools/list-এ canonical GitHub write টুলগুলো
# (github.push_file / github.create_branch / github.create_pr) অনুপস্থিত হলে
# সেটা "নতুন বিল্ড ডিপ্লয় হয়নি" নির্ণয় — মূল cause: Render সার্ভিস
# (srv-dbv1u0ou01pc73cil0tg) rootDir এখনো pre-reorg পাথ
# `infrastructure/mcp-control-plane`-এ আটকে (আসল পাথ `infra/mcp-control-plane`),
# প্রতিটি autoDeploy build ব্যর্থ হয়, পুরনো image-ই চলতে থাকে।
#
# এই প্রোব তিন মোডে চলে:
#   1. লাইভ মোড (default)   — সত্যিকারের handshake + tools/list যাচাই।
#   2. --fixture FILE       — সংরক্ষিত tools/list JSON/SSE ফাইলের বিরুদ্ধে
#                             offline যাচাই (CI/নেটওয়ার্ক-ছাড়া)।
#   3. --self-test          — অন্তর্নির্মিত stale/healthy ফিক্সচার দিয়ে
#                             লজিক self-check।
#
# এক্সিট কোড (সৎ ও fail-loud): 0 = fresh, 1 = stale build, 2 = ট্রান্সপোর্ট/স্কিমা
# ব্যর্থতা। কখনোই নীরব সফল হয় না — অনুমান করে সবুজ দেখায় না।
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# বাংলা মন্তব্য: হার্ডকোডেড Render হোস্ট নিষিদ্ধ (check_hardcoded_deployment_config.py) —
# config/service_registry.yaml থেকে ডায়নামিকভাবে MCP Tower origin নেওয়া হচ্ছে।
_CI_DIR = str(Path(__file__).resolve().parent)
if _CI_DIR not in sys.path:
    sys.path.insert(0, _CI_DIR)
from repo_paths import service_endpoint as _service_endpoint  # noqa: E402

from urllib.parse import urlsplit as _urlsplit

_MCP_HEALTH = _service_endpoint("mcp") or ""
_MCP_PARTS = _urlsplit(_MCP_HEALTH)
_MCP_ORIGIN = f"{_MCP_PARTS.scheme}://{_MCP_PARTS.netloc}" if _MCP_PARTS.scheme and _MCP_PARTS.netloc else ""
DEFAULT_BASE_URL = f"{_MCP_ORIGIN}/mcp/zai-1" if _MCP_ORIGIN else ""
FALLBACK_BASE_URL = f"{_MCP_ORIGIN}/mcp" if _MCP_ORIGIN else ""

# সোর্স-অফ-ট্রুথ: infra/mcp-control-plane/src/index.ts (server.tool ডটকে আন্ডারস্কোরে
# স্যানিটাইজ করে) ও tools/integrations.tools.ts।
# বাংলা মন্তব্য: লাইভ wire-এ স্যানিটাইজড আন্ডারস্কোর নামই রেজিস্টার হয়।
CANONICAL_WRITE_TOOLS: tuple[str, ...] = (
    "github_push_file",
    "github_create_branch",
    "github_create_pr",
)

MIN_TOOL_COUNT = 100  # বাসি বিল্ডেও ~200 টুল থাকে; এর নিচে হলে অন্য সমস্যা

# বাংলা মন্তব্য: index.ts-এ ডট→আন্ডারস্কোর স্যানিটাইজেশনের কারণে github_create_issue ও
# github_list_prs ফ্রেশ বিল্ডেরই বৈধ wire-নাম — তাই এগুলো retired মার্কার নয়।
RETIRED_UNDERSCORE_MARKERS: tuple[str, ...] = ()

RENDER_SERVICE_ID = "srv-dbv1u0ou01pc73cil0tg"
OLD_ROOT_DIR = "infrastructure/mcp-control-plane"
NEW_ROOT_DIR = "infra/mcp-control-plane"

HTTP_TIMEOUT_SECONDS = 90


def extract_tool_names(payload: str | bytes) -> list[str]:
    """tools/list রেসপন্স (plain JSON বা SSE-ফ্রেমড) থেকে টুল নামের তালিকা।

    বাংলা: পার্স-ব্যর্থ হলে ValueError — কখনো খালি তালিকা দিয়ে "সবুজ" ভান নয়।
    """
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    text = payload.strip()
    if not text:
        raise ValueError("empty tools/list payload")
    candidates: list[str] = []
    if text.startswith("{"):
        candidates.append(text)
    else:
        # SSE ফ্রেম: "event: message\ndata: {...}" — data: লাইনগুলো সংগ্রহ।
        for line in text.splitlines():
            if line.startswith("data:"):
                candidates.append(line[5:].strip())
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        tools = obj.get("result", {}).get("tools") if isinstance(obj, dict) else None
        if isinstance(tools, list):
            names = [t.get("name") for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)]
            if names:
                return names
    raise ValueError("no tools array found in tools/list payload")


def stale_verdict(tool_names: list[str]) -> dict[str, Any]:
    """টুল-নাম তালিকা থেকে stale-বিল্ড নির্ণয় (pure, offline-testable)।"""
    names = set(tool_names)
    missing = [name for name in CANONICAL_WRITE_TOOLS if name not in names]
    retired_seen = [marker for marker in RETIRED_UNDERSCORE_MARKERS if marker in names]
    too_few = len(tool_names) < MIN_TOOL_COUNT
    # বাংলা: canonical write টুলের যেকোনো একটি অনুপস্থিত = stale/drifted বিল্ড
    # (fail-loud; ভবিষ্যতে টুল rename/remove হলে এই ধ্রুবকও একসাথে আপডেট করতে হবে)।
    stale = bool(missing)
    return {
        "stale": stale,
        "tool_count": len(tool_names),
        "missing_canonical_write_tools": missing,
        "retired_underscore_names_seen": retired_seen,
        "below_min_tool_count": too_few,
        "render_service_id": RENDER_SERVICE_ID,
        "old_root_dir": OLD_ROOT_DIR,
        "new_root_dir": NEW_ROOT_DIR,
    }


def diagnosis_text(verdict: dict[str, Any]) -> str:
    """নির্ণয় + ঠিক ধাপ (বাংলা) — fail-loud বার্তা, fix ছাড়া শুধু অভিযোগ নয়।"""
    lines: list[str] = []
    if verdict["stale"]:
        lines.append("নির্ণয়: লাইভ MCP Tower বাসি বিল্ড চালাচ্ছে (stale deploy)।")
        if verdict["missing_canonical_write_tools"]:
            lines.append(
                "অনুপস্থিত canonical write টুল: "
                + ", ".join(verdict["missing_canonical_write_tools"])
            )
        if verdict["retired_underscore_names_seen"]:
            lines.append(
                "Retired underscore নাম দেখা যাচ্ছে (tombstones #2640): "
                + ", ".join(verdict["retired_underscore_names_seen"])
            )
        if verdict["below_min_tool_count"]:
            lines.append(f"টুল-সংখ্যা {verdict['tool_count']} < ন্যূনতম {MIN_TOOL_COUNT}।")
        lines.append("মূল cause (Issue #2694): Render সার্ভিস rootDir বাসি পাথে আটকে।")
        lines.extend(
            [
                "ঠিক ধাপ:",
                f"  1. Render Dashboard → service {RENDER_SERVICE_ID} → Settings →",
                f"     Root Directory: {OLD_ROOT_DIR} → {NEW_ROOT_DIR} → Save।",
                "  2. Manual Deploy → Deploy latest commit।",
                "  3. এই প্রোব আবার চালিয়ে exit 0 নিশ্চিত করুন।",
            ]
        )
    else:
        lines.append("লাইভ Tower নতুন বিল্ড: canonical write টুল সব উপস্থিত।")
        lines.append(f"টুল-সংখ্যা: {verdict['tool_count']}।")
    return "\n".join(lines)


def exit_code_for(verdict: dict[str, Any]) -> int:
    """0 = fresh, 1 = stale, 2 = ব্যর্থতা (ব্যর্থতা এখানে পৌঁছায় না — কলার ছাড়ে)।"""
    return 0 if not verdict["stale"] else 1


def _post_json(base_url: str, payload: dict[str, Any], session: str | None) -> tuple[int, dict[str, str], str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(
        base_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # nosec B310 - HTTPS MCP Tower conformance probe only
            return response.status, dict(response.headers), response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), error.read().decode("utf-8", errors="replace")


def _session_id(headers: dict[str, str]) -> str:
    return headers.get("Mcp-Session-Id") or headers.get("mcp-session-id") or ""


_MAX_TOOL_PAGES = 50  # বাংলা: pagination loop-এর নিরাপত্তা সীমা — সীমা ছাড়ালে ব্যর্থ, অনুমান নয়।


def extract_next_cursor(payload: str | bytes) -> Any:
    """tools/list রেসপন্সের ``result.nextCursor`` (পরের পাতা), সার্ভার যে ধরনে দেয় সেভাবেই।

    লাইভ Tower ``200`` (সংখ্যা) পাঠায়; cursor অপরিবর্তিত ফেরত দিতে হয়, নইলে পরের পাতা মেলে না।

    বাংলা (#2694 তদন্ত): Tower tools/list পাতায় ভাগ করে (page size 200)। প্রথম পাতা
    পড়ে থেমে গেলে canonical write টুল পরের পাতায় থাকলেও "বাসি বিল্ড" ভুল রায় আসে।
    """
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    text = payload.strip()
    candidates = [text] if text.startswith("{") else [
        line[5:].strip() for line in text.splitlines() if line.startswith("data:")
    ]
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        result = obj.get("result") if isinstance(obj, dict) else None
        if isinstance(result, dict) and isinstance(result.get("tools"), list):
            cursor = result.get("nextCursor")
            return None if cursor in (None, "") else cursor
    return None


def _collect_tool_names(base_url: str, session: str | None) -> tuple[int, list[str]]:
    """সব পাতার tools/list জোড়া দিয়ে নাম সংগ্রহ; (exit_code, names)।

    ব্যর্থ = 2: HTTP/পার্স ব্যর্থতা, একই cursor পুনরাবৃত্তি, বা পাতা-সীমা ছাড়ানো।
    """
    names: list[str] = []
    seen_cursors: set[str] = set()
    cursor: Any = None
    for page in range(_MAX_TOOL_PAGES):
        params: dict[str, Any] = {"cursor": cursor} if cursor is not None else {}
        status, _, body = _post_json(
            base_url,
            {"jsonrpc": "2.0", "id": 2 + page, "method": "tools/list", "params": params},
            session,
        )
        if status != 200:
            return 2, []
        try:
            names.extend(extract_tool_names(body))
            cursor = extract_next_cursor(body)
        except ValueError:
            return 2, []
        if cursor is None:
            return 0, names
        key = json.dumps(cursor, sort_keys=True)
        if key in seen_cursors:
            return 2, []
        seen_cursors.add(key)
    return 2, []


def probe_live(base_url: str) -> tuple[int, list[str]]:
    """লাইভ handshake → initialized → সব পাতার tools/list; (exit_code, tool_names)।"""
    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "ops-ci-tower-conformance", "version": "1.0"},
        },
    }
    status, headers, _body = _post_json(base_url, init_payload, None)
    if status != 200:
        return 2, []
    session = _session_id(headers)
    if session:
        _post_json(base_url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    return _collect_tool_names(base_url, session)


def self_test() -> int:
    """অন্তর্নির্মিত stale/healthy ফিক্সচারে লজিক self-check — নেটওয়ার্ক ছাড়া।"""
    stale_fixture = json.dumps(
        {
            "result": {
                "tools": [
                    {"name": "status"},
                    {"name": "github_create_issue"},
                    {"name": "github_list_prs"},
                    {"name": "github_read_file"},
                ]
            }
        }
    )
    healthy_fixture = json.dumps(
        {
            "result": {
                "tools": [
                    {"name": "status"},
                    {"name": "github_create_issue"},
                    {"name": "github_push_file"},
                    {"name": "github_create_branch"},
                    {"name": "github_create_pr"},
                ]
            }
        }
    )
    stale_names = extract_tool_names(stale_fixture)
    healthy_names = extract_tool_names(healthy_fixture)
    stale_v = stale_verdict(stale_names)
    fresh_v = stale_verdict(healthy_names)
    ok = True
    if not stale_v["stale"]:
        print("SELF-TEST FAIL: stale ফিক্সচার stale নির্ণয় হয়নি", file=sys.stderr)
        ok = False
    if stale_v["missing_canonical_write_tools"] != list(CANONICAL_WRITE_TOOLS):
        print("SELF-TEST FAIL: missing তালিকা অসম্পূর্ণ", file=sys.stderr)
        ok = False
    if fresh_v["stale"]:
        print("SELF-TEST FAIL: healthy ফিক্সচার ভুলে stale ধরা হয়েছে", file=sys.stderr)
        ok = False
    if exit_code_for(stale_v) != 1 or exit_code_for(fresh_v) != 0:
        print("SELF-TEST FAIL: exit-code ম্যাপিং ভুল", file=sys.stderr)
        ok = False
    sse_probe = "event: message\ndata: " + stale_fixture + "\n\n"
    if extract_tool_names(sse_probe) != stale_names:
        print("SELF-TEST FAIL: SSE ফ্রেম পার্স ব্যর্থ", file=sys.stderr)
        ok = False
    if ok:
        print("SELF-TEST OK: stale/fresh নির্ণয়, SSE পার্স, exit-code ম্যাপিং — সব সবুজ।")
        return 0
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MCP Tower live conformance probe (stale-build guard)")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Tower MCP endpoint")
    parser.add_argument("--fixture", type=Path, default=None, help="saved tools/list JSON/SSE file (offline mode)")
    parser.add_argument("--self-test", action="store_true", help="offline built-in fixture self-check")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    if args.fixture is not None:
        payload = args.fixture.read_text(encoding="utf-8")
        try:
            names = extract_tool_names(payload)
        except ValueError as error:
            print(f"ERROR: ফিক্সচার পার্স ব্যর্থ: {error}", file=sys.stderr)
            return 2
        verdict = stale_verdict(names)
    else:
        last_error = "unknown"
        names: list[str] = []
        code = 2
        for base_url in (args.base_url, FALLBACK_BASE_URL):
            code, names = probe_live(base_url)
            if code == 0 and names:
                break
            last_error = f"{base_url} → code={code}, tools={len(names)}"
        if code != 0 or not names:
            print(f"ERROR: ট্রান্সপোর্ট/স্কিমা ব্যর্থতা ({last_error})", file=sys.stderr)
            return 2
        verdict = stale_verdict(names)

    print(diagnosis_text(verdict))
    return exit_code_for(verdict)


if __name__ == "__main__":
    sys.exit(main())
