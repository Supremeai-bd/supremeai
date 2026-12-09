"""gh transport-এর শেয়ার্ড policy: retry ও failure mode caller-ভেদে আলাদা।"""
from __future__ import annotations

import json
import os
import re
import subprocess  # nosec B404 - static gh list argv, shell ছাড়া
import sys
import time
from typing import Any


class GitHubAPIError(RuntimeError):
    """বাংলা: log-এ শুধু operation ও HTTP status; response বা token নয়।"""

    def __init__(self, args: tuple[str, ...], stderr: str):
        method, endpoint = (args[1], args[2]) if len(args) >= 3 and args[0] == "-X" else ("GET", args[0])
        method = method if method in {"GET", "POST", "PATCH", "PUT", "DELETE"} else "unknown"
        parts = endpoint.split("?", 1)[0].split("/")
        resource = next((name for name in ("labels", "comments", "reviews", "files") if name in parts), "api")
        status = re.search(r"\(HTTP ([1-5][0-9]{2})\)", stderr)
        super().__init__(f"GitHub API operation={method}:{resource} status={status[1] if status else 'unknown'}")


def owner_api(*args: str, payload: dict | None = None, check: bool = True) -> Any:
    cmd = ["gh", "api", *args]
    if payload is not None:
        cmd += ["--input", "-"]
    result = subprocess.run(cmd, input=json.dumps(payload) if payload is not None else None,  # nosec B603 B607 - list argv, shell=False
                            text=True, capture_output=True, timeout=60, check=False)
    if result.returncode != 0:
        if check:
            raise GitHubAPIError(args, result.stderr)
        return None
    # বাংলা: 201/204 খালি body = সফল ({}); ব্যর্থতা = None।
    return json.loads(result.stdout) if result.stdout.strip() else {}


def queue_gh(args: list[str]) -> str:
    env = dict(os.environ)
    # বাংলা: শুধু নিরাপদ read transport failure-এ retry; write বা policy error-এ নয়।
    read_only = bool(args and args[0] == "api" and not any(
        arg in {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"}
        or arg.startswith(("-X", "-f", "-F", "--method=", "--field=", "--raw-field=", "--input="))
        # GraphQL transport can perform mutations even when its method is implicit.
        or re.search(r"(?:^|/)graphql(?:\?|$)", arg, re.IGNORECASE)
        for arg in args
    ))
    for attempt in range(2):
        try:
            return subprocess.check_output(["gh", *args], text=True, env=env,  # nosec B603 B607 - list argv, shell=False
                                           stderr=subprocess.PIPE, timeout=25)
        except subprocess.CalledProcessError as exc:
            transient = any(marker in (exc.stderr or "").lower() for marker in (
                "http 502", "http 503", "http 504", "connection reset", "tls handshake timeout",
                "connection timed out", "temporary failure in name resolution",
            ))
            if attempt or not transient or not read_only:
                raise
        except subprocess.TimeoutExpired:
            if attempt or not read_only:
                raise
        print("::notice::Queue API read temporarily unavailable; retrying once (no policy bypass).", file=sys.stderr)
        time.sleep(1)
    raise RuntimeError("queue read retry exhausted")


def tracker_gh(args: list[str]) -> str:
    env = dict(os.environ)
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GH_TOKEN নেই — gh auth login করো বা GH_TOKEN সেট করো")
    return subprocess.check_output(["gh", *args], text=True, stderr=subprocess.STDOUT,  # nosec B603 B607 - list argv, shell=False
                                   env=env, timeout=60)


def merge_gate_gh(args: tuple[str, ...], command: list[str], scope_markers: tuple[str, ...]) -> str:
    """বাংলা: scope-ত্রুটিতেই কেবল একবার অনুমোদিত fallback; অন্য ত্রুটি fail-closed।"""
    err = ""
    try:
        res = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)  # nosec B603 - list argv, shell=False
        if res.returncode == 0:
            return res.stdout.strip()
        err = res.stderr or ""
    except Exception as exc:
        err = str(exc)
    fb = (os.environ.get("GH_FALLBACK_TOKEN") or "").strip()
    cur = (os.environ.get("GH_TOKEN") or "").strip()
    if not fb or fb == cur or not any(m in err.lower() for m in scope_markers):
        raise RuntimeError(f"gh {' '.join(args[:2])}… failed: {err[:200]}")
    res2 = subprocess.run(  # nosec B603 - list argv, shell=False
        command, capture_output=True, text=True, timeout=60, check=False,
        env={**os.environ, "GH_TOKEN": fb},
    )
    if res2.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}… failed (primary+fallback): {res2.stderr[:200]}")
    return res2.stdout.strip()
