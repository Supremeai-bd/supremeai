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

    def __init__(self, args: tuple[str, ...], stderr: str, reason: str = "", status: int | None = None):
        method, endpoint = (args[1], args[2]) if len(args) >= 3 and args[0] == "-X" else ("GET", args[0])
        method = method if method in {"GET", "POST", "PATCH", "PUT", "DELETE"} else "unknown"
        parts = endpoint.split("?", 1)[0].split("/")
        resource = next((name for name in ("labels", "comments", "reviews", "files") if name in parts), "api")
        match = re.search(r"\(HTTP ([1-5][0-9]{2})\)", stderr)
        code = status or (int(match[1]) if match else None)
        detail = f" status={code if code else 'unknown'}"
        # বাংলা: HTTP কোড ছাড়া ব্যর্থতা (যেমন timeout) হলে কারণটাই লগে থাকুক — ফাঁকা "unknown" নয়।
        if reason:
            detail += f" reason={reason}"
        super().__init__(f"GitHub API operation={method}:{resource}{detail}")


#: বাংলা: শুধু এই সংকেতগুলোই "পথের গোলযোগ" — পুনরায় চেষ্টা করে লাভ আছে।
#: HTTP 4xx (401/403/404/422) কখনোই এর মধ্যে নয়: ওগুলো নীতি/অনুমতির উত্তর, রিট্রাই করলে
#: আসল সমস্যাটা ঢাকা পড়ে যায়।
#: বাংলা: খালি body **সফল** — GitHub 204 (No Content) দেয় DELETE-এ, আর gh তখন
#: exit 1 করে stderr-এ "unexpected end of JSON input" লেখে। আগে এতে দুই দিকেই ভুল হতো:
#: `check=False`-এ মিথ্যা সফল (None), `check=True`-এ status=unknown নিয়ে raise — তাই
#: লেবেল মোছা/হোল্ড-reconcile কখনো কাজ করত না, আর 5xx (যার body-ও খালি) সফল বলে চলে যেত।
EMPTY_BODY_OK = {204}
#: বাংলা: সার্ভার-পক্ষের ক্ষণস্থায়ী ব্যর্থতা — একবার retry করা বৈধ (নীতি বাইপাস হয় না)।
TRANSIENT_STATUS = {500, 502, 503, 504}
#: বাংলা (২০২৬-১২-১০, #2067 run 48624611503): label/relay-এর burst-এ GitHub secondary rate limit **403**
#: দেয় (429 নয়) — pool ও workflow দুই token-এই একসাথে, কয়েক মিনিট পরে একই hold সফল। প্রত্যাখ্যাত
#: request কখনো কার্যকর হয় না, তাই `Retry-After` মেনে একবার আবার চেষ্টা mutation-এও নিরাপদ।
#: সাধারণ 403 (অনুমতি) কখনো retry নয়; অপেক্ষা MAX-এর বেশি হলে অপেক্ষা নয়, শুধু সঠিক কারণসহ ব্যর্থতা।
RATE_LIMIT_STATUS = {403, 429}
MAX_RATE_LIMIT_WAIT_S = 60
#: বাংলা: GitHub docs — header ছাড়া secondary limit হলে অন্তত এক মিনিট অপেক্ষা।
DEFAULT_RATE_LIMIT_WAIT_S = 60


def strip_headers(stdout: str) -> str:
    """বাংলা: `gh api --include`-এর আউটপুট থেকে response-body আলাদা করে।"""
    text = (stdout or "").replace("\r\n", "\n")
    if not text.startswith("HTTP/"):
        return text
    head, _, body = text.partition("\n\n")
    return body


def http_status(stdout: str, stderr: str = "") -> int | None:
    """বাংলা: আসল HTTP status — সবসময় `--include` হেডার থেকে, stderr থেকে নয়।

    gh 204/5xx-এ stderr একই রকম ("unexpected end of JSON input"), তাই stderr দেখে
    সিদ্ধান্ত নিলে 500-কে 204 ভেবে ফেলার ঝুঁকি থাকে। হেডারই একমাত্র সত্য।
    """
    for source in (stdout, stderr):
        match = re.search(r"HTTP/[\d.]+ (\d{3})", source or "")
        if match:
            return int(match.group(1))
    match = re.search(r"\(HTTP (\d{3})\)", stderr or "")
    return int(match.group(1)) if match else None


def _headers(stdout: str) -> dict[str, str]:
    text = (stdout or "").replace("\r\n", "\n")
    if not text.startswith("HTTP/"):
        return {}
    lines = text.partition("\n\n")[0].split("\n")[1:]
    return {key.strip().lower(): value.strip() for key, sep, value in (ln.partition(":") for ln in lines) if sep}


def rate_limit_wait(stdout: str, status: int | None, now: float | None = None) -> float | None:
    """বাংলা: rate-limited 403/429 হলে কত সেকেন্ড অপেক্ষা (None = rate limit নয়)।"""
    if status not in RATE_LIMIT_STATUS:
        return None
    headers = _headers(stdout)
    try:
        if "retry-after" in headers:
            return max(1.0, float(headers["retry-after"]))
        if headers.get("x-ratelimit-remaining") == "0":
            reset = float(headers.get("x-ratelimit-reset", "0"))
            return max(1.0, reset - (time.time() if now is None else now))
    except ValueError:
        return float(DEFAULT_RATE_LIMIT_WAIT_S)
    return float(DEFAULT_RATE_LIMIT_WAIT_S) if "rate limit" in strip_headers(stdout).lower() else None


def failure_reason(stdout: str, stderr: str, status: int | None) -> str:
    """বাংলা: response body log-এ নয় — শুধু নিরাপদ শ্রেণি, যাতে 403-এর আসল কারণ annotation-এ দেখা যায়।"""
    if rate_limit_wait(stdout, status) is not None:
        return "rate_limited"
    if status == 403 and "resource not accessible" in f"{strip_headers(stdout)} {stderr}".lower():
        return "token_lacks_permission"
    return ""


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
    cmd = ["gh", "api", "--include", *args]
    if payload is not None:
        cmd += ["--input", "-"]
    stdin = json.dumps(payload) if payload is not None else None
    retryable = read_only(list(args), api_prefix=False)
    result = None
    for attempt in range(3):
        try:
            result = subprocess.run(cmd, input=stdin, text=True, capture_output=True,  # nosec B603 B607 - list argv, shell=False
                                    timeout=60, check=False)
            if result.returncode == 0:
                # বাংলা: 201/204 খালি body = সফল ({}); ব্যর্থতা = None।
                body = strip_headers(result.stdout)
                return json.loads(body) if body else {}
            status = http_status(result.stdout, result.stderr)
            if status in EMPTY_BODY_OK:
                # বাংলা (২০২৬-১২-১০): gh 204-তে exit 1 + "unexpected end of JSON input" দেয়,
                # আর 5xx-তেও body খালি হতে পারে — তাই stderr দেখে সিদ্ধান্ত নয়, **status** দেখে।
                return {}
            wait = rate_limit_wait(result.stdout, status)
            if wait is not None:
                if attempt or wait > MAX_RATE_LIMIT_WAIT_S:
                    break
                print(f"::notice::GitHub rate limit (HTTP {status}); retrying once after {wait:.0f}s "
                      "(rejected request was not applied).", file=sys.stderr)
                time.sleep(wait)
                continue
            failed = transient_failure(result.stderr) or status in TRANSIENT_STATUS
        except subprocess.TimeoutExpired:
            failed = True
        if attempt >= 2 or not retryable or not failed:
            break
        delay = 2 + attempt
        print(f"::notice::Owner API read temporarily unavailable; retrying in {delay}s (no policy bypass).", file=sys.stderr)
        time.sleep(delay)
    if result is None:  # বাংলা: শেষ চেষ্টাও timeout — বানানো স্ট্যাটাস নয়, সত্যিকারের ত্রুটি।
        raise GitHubAPIError(args, "", reason="timeout after 60s")
    if check:
        # বাংলা: `--include` থাকায় stdout-এই আসল status আছে; stderr-এ শুধু gh-এর বার্তা।
        status = http_status(result.stdout, result.stderr)
        raise GitHubAPIError(args, result.stderr, reason=failure_reason(result.stdout, result.stderr, status),
                             status=status)
    return None


def queue_gh(args: list[str], attempts: int = 2) -> str:
    env = dict(os.environ)
    # বাংলা: শুধু নিরাপদ read transport failure-এ retry; write বা policy error-এ নয়।
    # mutation-শনাক্তকরণের একটাই SSOT: `read_only` (owner লেনও এটাই ব্যবহার করে)।
    retryable = read_only(args)
    # বাংলা (#2040): landing decision ~৫০টি read করে — একটা 5xx-এই BLOCKED হয়ে Rank 1 আটকে যেত; তাই
    # caller বেশি attempt চাইতে পারে (backoff সহ)। write/mutation কখনো retry নয় (উপরের read_only)।
    last = attempts - 1
    for attempt in range(attempts):
        try:
            return subprocess.check_output(["gh", *args], text=True, env=env,  # nosec B603 B607 - list argv, shell=False
                                           stderr=subprocess.PIPE, timeout=25)
        except subprocess.CalledProcessError as exc:
            if attempt >= last or not transient_failure(exc.stderr) or not retryable:
                raise
        except subprocess.TimeoutExpired:
            if attempt >= last or not retryable:
                raise
        print("::notice::GitHub API read temporarily unavailable; retrying (no policy bypass).", file=sys.stderr)
        time.sleep(1 + 2 * attempt)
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
