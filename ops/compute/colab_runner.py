"""Google Colab Hosted MCP runner for GitHub Actions & local CLI.

বাংলা মন্তব্য: Infisical [prod]-এর OAuth refresh token ব্যবহার করে Google Colab
Hosted MCP (https://colaboratory.googleapis.com/mcp)-এ T4 GPU বা CPU runtime
তৈরি করে কোড চালায় এবং try/finally ব্লকে অবশ্যই session ও runtime মুছে দেয়
যাতে ফ্রি-টিয়ার quota নষ্ট না হয়।
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

COLAB_MCP_URL = "https://colaboratory.googleapis.com/mcp"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"

# বাংলা মন্তব্য: free-tier "Create Runtime" quota (HTTP 429) — core lane আর
# public twin একসাথে dispatch হলে burst হয়ে এক পক্ষ 429 পায় (Tiny Brain
# public #9, 2026-12-31)। retry ছাড়া সেই পক্ষ নিশ্চিত হারে; তাই 429/5xx-এ
# exponential backoff + jitter, Retry-After থাকলে সেটাই প্রাধান্য পায়।
_MCP_MAX_ATTEMPTS = 5
_MCP_BACKOFF_BASE_SECONDS = 10.0
_MCP_BACKOFF_CAP_SECONDS = 120.0
_MCP_RETRYABLE_HTTP = {429, 502, 503, 504}

SPEC_MAP: dict[str, dict[str, str]] = {
    "t4": {"variant": "VARIANT_GPU", "accelerator": "T4", "shape": "SHAPE_STANDARD"},
    "v5e1": {"variant": "VARIANT_TPU", "accelerator": "V5E1", "shape": "SHAPE_STANDARD"},
    "cpu": {"variant": "VARIANT_CPU", "accelerator": "NONE", "shape": "SHAPE_STANDARD"},
}


def _get_access_token() -> str:
    """Resolve a fresh Google OAuth access token from env / Infisical."""
    static = (os.getenv("COLAB_ACCESS_TOKEN") or "").strip()
    if static:
        return static
    client_id = (os.getenv("COLAB_OAUTH_CLIENT_ID") or "").strip()
    client_secret = (os.getenv("COLAB_OAUTH_CLIENT_SECRET") or "").strip()
    refresh_token = (os.getenv("COLAB_OAUTH_REFRESH_TOKEN") or "").strip()
    if not (client_id and client_secret and refresh_token):
        raise RuntimeError(
            "Missing COLAB_OAUTH_CLIENT_ID / COLAB_OAUTH_CLIENT_SECRET / COLAB_OAUTH_REFRESH_TOKEN"
        )
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        GOOGLE_TOKEN_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise RuntimeError("OAuth token refresh returned no access_token")
    return token


def _retry_delay(exc: urllib.error.HTTPError, attempt: int) -> float:
    """Backoff সেকেন্ড: Retry-After header থাকলে সেটা (cap সহ), নাহলে exponential + jitter।"""
    retry_after = None
    headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
    if headers is not None:
        try:
            retry_after = int(str(headers.get("Retry-After", "")).strip())
        except (TypeError, ValueError):
            retry_after = None
    if retry_after is not None and retry_after >= 0:
        return min(float(retry_after), _MCP_BACKOFF_CAP_SECONDS)
    backoff = min(_MCP_BACKOFF_CAP_SECONDS, _MCP_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
    return backoff + random.uniform(0, 3)


def _mcp_call(token: str, tool_name: str, arguments: dict[str, Any], timeout: int = 180) -> dict[str, Any]:
    """Invoke a Google Colab Hosted MCP tool via JSON-RPC 2.0 (429/5xx-এ backoff retry সহ)।"""
    for attempt in range(1, _MCP_MAX_ATTEMPTS + 1):
        rpc = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        req = urllib.request.Request(
            COLAB_MCP_URL,
            data=json.dumps(rpc).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            if exc.code not in _MCP_RETRYABLE_HTTP or attempt == _MCP_MAX_ATTEMPTS:
                raise RuntimeError(f"Colab MCP HTTP {exc.code} on {tool_name}: {err_body}") from None
            delay = _retry_delay(exc, attempt)
            print(
                f"Colab MCP HTTP {exc.code} on {tool_name} (attempt {attempt}/{_MCP_MAX_ATTEMPTS})"
                f" — retrying in {delay:.0f}s (quota/transient)",
                file=sys.stderr,
            )
            time.sleep(delay)
            continue
        # Handle either direct JSON or SSE `data: {...}` framing
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if line.startswith("{"):
                return json.loads(line)
        raise RuntimeError(f"Unexpected MCP response for {tool_name}: {raw[:300]}")
    raise RuntimeError(f"Colab MCP {tool_name}: retry loop exhausted")  # pragma: no cover


def _extract_json_payload(rpc_resp: dict[str, Any]) -> dict[str, Any]:
    """Extract structured JSON from MCP tool result content blocks."""
    if "error" in rpc_resp:
        raise RuntimeError(f"MCP error: {rpc_resp['error']}")
    result = rpc_resp.get("result") or {}
    if result.get("isError"):
        raise RuntimeError(f"Colab tool error: {result.get('content')}")
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            text = str(item.get("text") or "").strip()
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return {"text": text}
    return result


def run_on_colab(
    code: str,
    spec_key: str = "t4",
    fallback_cpu: bool = True,
    exec_timeout: int = 600,
) -> dict[str, Any]:
    """Create a Colab runtime, execute code, and guarantee cleanup."""
    token = _get_access_token()
    spec = SPEC_MAP.get(spec_key.lower(), SPEC_MAP["t4"])
    runtime_name: str | None = None
    session_name: str | None = None
    try:
        try:
            rt = _extract_json_payload(
                _mcp_call(token, "create_runtime", {"requestId": str(uuid.uuid4()), "runtime": {"runtimeSpec": spec}})
            )
        except RuntimeError:
            if not fallback_cpu or spec_key.lower() == "cpu":
                raise
            # বাংলা মন্তব্য: ফ্রি-টিয়ারে T4 ক্যাপাসিটি না থাকলে CPU fallback।
            rt = _extract_json_payload(
                _mcp_call(token, "create_runtime", {"requestId": str(uuid.uuid4()), "runtime": {"runtimeSpec": SPEC_MAP["cpu"]}})
            )
        runtime_name = str(rt.get("name") or "")
        if not runtime_name:
            raise RuntimeError(f"create_runtime returned no runtime name: {list(rt.keys())}")

        sess = _extract_json_payload(
            _mcp_call(token, "create_session", {"parent": runtime_name})
        )
        session_name = str(sess.get("name") or "")
        if not session_name:
            raise RuntimeError(f"create_session returned no session name: {list(sess.keys())}")

        exec_out = _extract_json_payload(
            _mcp_call(token, "execute_code", {"session": session_name, "code": code}, timeout=exec_timeout)
        )
        return {
            "ok": True,
            "spec_requested": spec_key,
            "runtime": runtime_name,
            "output": exec_out,
        }
    finally:
        if session_name:
            try:
                _mcp_call(token, "delete_session", {"name": session_name}, timeout=30)
            except Exception as exc:
                print(f"[colab_runner] warn: delete_session failed: {type(exc).__name__}", file=sys.stderr)
        if runtime_name:
            try:
                _mcp_call(token, "delete_runtime", {"name": runtime_name}, timeout=30)
            except Exception as exc:
                print(f"[colab_runner] warn: delete_runtime failed: {type(exc).__name__}", file=sys.stderr)


def _output_texts(output: Any) -> list[str]:
    """execute_code output থেকে খোঁজযোগ্য text টুকরো (আগে stdout, পরে serialized)।"""
    texts: list[str] = []
    if isinstance(output, dict):
        for field in ("stdout", "text"):
            value = output.get(field)
            if isinstance(value, str) and value:
                texts.append(value)
        texts.append(json.dumps(output, ensure_ascii=False, default=str))
    elif isinstance(output, str):
        texts.append(output)
    return texts


def extract_marker_payload(output: Any, marker: str) -> str | None:
    """Colab stdout-এ ``marker``-এর পরের JSON payload বের করে (না পেলে None)।

    বাংলা: compare fast-path-এর সাফল্যের আসল প্রমাণ marker-পরবর্তী বৈধ JSON
    report — envelope লিখে exit 0 দেওয়া ভুয়া সাফল্য নয় (#17–#19 masked exit-1
    পাঠের মূল শিক্ষা)।
    """
    for text in _output_texts(output):
        idx = text.rfind(marker)
        if idx == -1:
            continue
        candidate = text[idx + len(marker):].strip()
        try:
            json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        return candidate
    return None


def _execution_error_tail(output: Any, limit: int = 1200) -> str:
    """Colab cell-এর executionError-এর traceback লেজ (log-এ সৎ কারণ দেখাতে)।"""
    if isinstance(output, dict):
        err = output.get("executionError")
        if isinstance(err, dict):
            tail = str(err.get("traceback") or err.get("value") or err.get("name") or "")
            return tail[-limit:]
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Python code on Google Colab Hosted MCP with guaranteed cleanup.")
    parser.add_argument("--spec", choices=sorted(SPEC_MAP.keys()), default="t4", help="Colab runtime spec")
    parser.add_argument("--script", type=Path, help="Path to Python script to execute")
    parser.add_argument("--code", type=str, help="Inline Python code to execute")
    parser.add_argument("--out", type=Path, help="Optional JSON output report path")
    parser.add_argument("--timeout", type=int, default=600, help="execute_code timeout in seconds (heavy jobs: raise me)")
    parser.add_argument(
        "--out-marker",
        type=str,
        default="",
        help="If set, --out receives the JSON payload printed after this marker in Colab stdout; missing marker or executionError exits 1",
    )
    parser.add_argument("--no-cpu-fallback", action="store_true", help="Fail instead of falling back to CPU")
    args = parser.parse_args(argv)

    if args.script:
        code = args.script.read_text(encoding="utf-8")
    elif args.code:
        code = args.code
    else:
        # বাংলা মন্তব্য: Colab CPU ফলব্যাক রানটাইমে nvidia-smi থাকে না —
        # FileNotFoundError-এ ক্র্যাশ না করে shutil.which দিয়ে সৎভাবে CPU রিপোর্ট করা।
        code = (
            "import shutil, sys, subprocess\n"
            "print('python:', sys.version.split()[0])\n"
            "if shutil.which('nvidia-smi'):\n"
            "    out = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv'], capture_output=True, text=True)\n"
            "    print('nvidia-smi rc:', out.returncode, out.stdout.strip())\n"
            "else:\n"
            "    print('nvidia-smi: absent (cpu runtime)')\n"
        )

    result = run_on_colab(
        code,
        spec_key=args.spec,
        fallback_cpu=not args.no_cpu_fallback,
        exec_timeout=args.timeout,
    )
    if args.out_marker:
        # বাংলা: marker-mode — সাফল্য মানে Colab আসলেই report ছেপেছে। marker না
        # পেলে বা cell error থাকলে exit 1 (সৎভাবে), যাতে caller-এর fallback চলে
        # আর log-এ কারণটা দেখা যায়। Envelope output কখনো report হিসেবে চালানো নয়।
        payload = extract_marker_payload(result.get("output"), args.out_marker)
        if payload is None:
            print(
                f"[colab_runner] marker {args.out_marker!r} not found in Colab output; "
                "failing honestly so the caller fallback runs.",
                file=sys.stderr,
            )
            err_tail = _execution_error_tail(result.get("output"))
            if err_tail:
                print(err_tail, file=sys.stderr)
            return 1
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(json.dumps({"ok": True, "spec": result["spec_requested"], "runtime": result["runtime"], "marker": args.out_marker}))
        return 0
    if args.out:
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": result["ok"], "spec": result["spec_requested"], "runtime": result["runtime"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
