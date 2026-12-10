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

    def __init__(self, args: tuple[str, ...], stderr: str, reason: str = ""):
        method, endpoint = (args[1], args[2]) if len(args) >= 3 and args[0] == "-X" else ("GET", args[0])
        method = method if method in {"GET", "POST", "PATCH", "PUT", "DELETE"} else "unknown"
        parts = endpoint.split("?", 1)[0].split("/")
        resource = next((name for name in ("labels", "comments", "reviews", "files") if name in parts), "api")
        status = re.search(r"\(HTTP ([1-5][0-9]{2})\)", stderr)
        detail = f" status={status[1] if status else 'unknown'}"
        # বাংলা: HTTP কোড ছাড়া ব্যর্থতা (যেমন timeout) হলে কারণটাই লগে থাকুক — ফাঁকা "unknown" নয়।
        if reason:
            detail += f" reason={reason}"
        super().__init__(f"GitHub API operation={method}:{resource}{detail}")


#: বাংলা: শুধু এই সংকেতগুলোই "পথের গোলযোগ" — পুনরায় চেষ্টা করে লাভ আছে।
#: HTTP 4xx (401/403/404/422) কখনোই এর মধ্যে নয়: ওগুলো নীতি/অনুমতির উত্তর, রিট্রাই করলে
#: আসল সমস্যাটা ঢাকা পড়ে যায়।
TRANSIENT_MARKERS = (
    "http 502", "http 503", "http 504", "connection reset", "tls handshake timeout",
    "connection timed out", "temporary failure in name resolution",
)


def transient_failure(stderr: str) -> bool:
    """বাংলা: gh-এর stderr দেখে বলা যায় ব্যর্থতা ক্ষণস্থায়ী কি না।"""
    return any(marker in (stderr or "").lower() for marker in TRANSIENT_MARKERS)


def read_only(args: list[str] | tuple[str, ...], *, api_prefix: bool = True) -> bool:
    """বাংলা: শুধু নিরাপদ read request — mutation চিনলে False (তাই রিট্রাই নিষিদ্ধ)।

    `api_prefix=True` হলে args পূর্ণ `gh` argv (`["api", endpoint, …]` — queue লেন),
    False হলে শুধু `api`-র পরে যা আসে (`[endpoint, …]` — owner লেন)। দুটোই ধরা হয়,
    কারণ ভুল দিক থেকে যাচাই করলে mutation-ও "read" ভেবে রিট্রাই হয়ে যেত।
    """
    if api_prefix:
        if not args or args[0] != "api":
            return False
        args = args[1:]
    return bool(args) and not any(
        arg in {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"}
        or arg.startswith(("-X", "-f", "-F", "--method=", "--field=", "--raw-field=", "--input="))
        # GraphQL transport can perform mutations even when its method is implicit.
        or re.search(r"(?:^|/)graphql(?:\?|$)", arg, re.IGNORECASE)
        for arg in args
    )


def owner_api(*args: str, payload: dict | None = None, check: bool = True) -> Any:
    """বাংলা: owner-লেনের gh কল; read-only read-এ একবারই রিট্রাই, ব্যর্থতায় fail-closed।

    ২০২৬-১২-১০-এর প্রমাণ: Admin-approval precheck এই ফাংশন দিয়েই চলে, আর একবার 502/EOF/
    timeout পেলেই পুরো PR লাল হতো (`status=unknown`, approval state not verified) — ৮টি
    সর্বশেষ preflight run-এ ২টি তাই ব্যর্থ, যদিও স্থানীয়ভাবে একই diff ৬/৬ সফল। queue_gh-তে
    read-retry আগে থেকেই ছিল; owner_lane-এ ছিল না — সেই ফাঁক এখানে বন্ধ। নীতি বদলায় না:
    রিট্রাই শুধু read-only-তে, আর শেষ চেষ্টাও ব্যর্থ হলে আগের মতোই raise (fail-closed)।
    """
    cmd = ["gh", "api", *args]
    if payload is not None:
        cmd += ["--input", "-"]
    stdin = json.dumps(payload) if payload is not None else None
    retryable = read_only(list(args), api_prefix=False)
    result = None
    for attempt in range(2):
        try:
            result = subprocess.run(cmd, input=stdin, text=True, capture_output=True,  # nosec B603 B607 - list argv, shell=False
                                    timeout=60, check=False)
            if result.returncode == 0:
                # বাংলা: 201/204 খালি body = সফল ({}); ব্যর্থতা = None।
                return json.loads(result.stdout) if result.stdout.strip() else {}
            failed = transient_failure(result.stderr)
        except subprocess.TimeoutExpired:
            failed = True
        if attempt or not retryable or not failed:
            break
        print("::notice::Owner API read temporarily unavailable; retrying once (no policy bypass).", file=sys.stderr)
        time.sleep(1)
    if result is None:  # বাংলা: শেষ চেষ্টাও timeout — বানানো স্ট্যাটাস নয়, সত্যিকারের ত্রুটি।
        raise GitHubAPIError(args, "", reason="timeout after 60s")
    if check:
        raise GitHubAPIError(args, result.stderr)
    return None


def queue_gh(args: list[str]) -> str:
    env = dict(os.environ)
    # বাংলা: শুধু নিরাপদ read transport failure-এ retry; write বা policy error-এ নয়।
    # mutation-শনাক্তকরণের একটাই SSOT: `read_only` (owner লেনও এটাই ব্যবহার করে)।
    retryable = read_only(args)
    for attempt in range(2):
        try:
            return subprocess.check_output(["gh", *args], text=True, env=env,  # nosec B603 B607 - list argv, shell=False
                                           stderr=subprocess.PIPE, timeout=25)
        except subprocess.CalledProcessError as exc:
            if attempt or not transient_failure(exc.stderr) or not retryable:
                raise
        except subprocess.TimeoutExpired:
            if attempt or not retryable:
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
