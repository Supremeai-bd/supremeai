#!/usr/bin/env python3
"""Golden Eval Runner — offline, deterministic, honest (U2). Issue #1362.

CONTRACT (stable surface):
  exit 0 = gate PASS (scored>0 AND accuracy >= threshold)
  exit 1 = gate FAIL (below threshold, or NO scored data -> fail-closed)
  exit 2 = suite/config error (bad JSON, schema violation, missing files)
  exit 3 = NOT MEASURED — live infrastructure unavailable (endpoint
           unreachable / 5xx / 429 after retries). Not a quality verdict
           either way; CI reports it as a warning (owner 2026-12-06).
  exit 4 = AUTH FAILED — the eval credentials were rejected (login returned
           4xx / no token, or the endpoint answered 401/403). This is a
           configuration failure, never a warning: CI must fail on it.
  final stdout line: GOLDEN_EVAL_VERDICT=PASS|FAIL|NOT_MEASURED|AUTH_FAILED

Providers:
  fixture (default) — replays tooling/evals/golden/fixtures.json. This is a MECHANICS
      self-test of the scorer, NOT a model-quality measurement; the report
      labels it as such. Cases without a fixture are excluded from accuracy
      and listed as no_fixture (never fabricated PASS — U2).
  http — POSTs {"prompt": ...} to $SUPREME_EVAL_ENDPOINT and reads
      {"response": ..., "cost_usd": ...}; latency is measured client-side.
      Canonical target = the real production chat pipeline:
          SUPREME_EVAL_ENDPOINT=https://<core-api-host>/api/chat/get_completion
          SUPREME_EVAL_TOKEN=<JWT of a dedicated eval user>
      (GitHub secrets of the same names enable the golden-eval-gate job.)
      Auth (owner 2026-12-06): a static token goes stale (access tokens are
      short-lived), so the preferred path mints a fresh one per run for the
      dedicated NON-admin eval user via the backend's OWN login route —
          SUPREME_EVAL_EMAIL, SUPREME_EVAL_PASSWORD
      POST {origin of SUPREME_EVAL_ENDPOINT}/api/v1/auths/signin (the Studio
      sign-in route; override the URL with SUPREME_EVAL_LOGIN_URL). The backend
      verifies the password with Supabase server-side and returns its own
      HS256 token (iss=supremeai, aud=supremeai-api) — the only kind
      AuthMiddleware accepts. /api/v1/auth/login is NOT used: its EmailStr
      field rejects the eval user's reserved .local domain (422). A raw Supabase
      access token (auth/v1/token) is ALWAYS rejected with 401, so it is not
      used (#1753 follow-up). When email+password are set they win; otherwise
      SUPREME_EVAL_TOKEN is used (handy for a local one-off run). Neither the
      password nor the token is ever printed; under GitHub Actions the minted
      token is registered with ::add-mask:: first.
      Every run sends one fresh X-Session-ID (override: SUPREME_EVAL_SESSION),
      so the chat cache key never matches an earlier run and session memory
      starts empty. A response the server still marks `cached: true` is NOT a
      fresh measurement: it is excluded from scoring and listed (honest U2).

Rubric semantics (see suite meta.rubric_semantics): a case passes iff ALL
present constraints pass. Matching is case-insensitive on whitespace-normalized
text. json asserts use dotted paths (arguments.city, payload.ok). no_tool_call
fails when the response embeds a tool-call-shaped JSON object (has a string
"name" key). max_words/min_words count whitespace-split tokens.

Usage:
  python tooling/evals/golden/run_eval.py                        # fixture self-test
  python tooling/evals/golden/run_eval.py --provider http        # live gate run
  python tooling/evals/golden/run_eval.py --min-accuracy 0.90
  python tooling/evals/golden/run_eval.py --self-test            # scorer unit probes
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERDICT_PASS = "GOLDEN_EVAL_VERDICT=PASS"
VERDICT_FAIL = "GOLDEN_EVAL_VERDICT=FAIL"
VERDICT_NOT_MEASURED = "GOLDEN_EVAL_VERDICT=NOT_MEASURED"
VERDICT_AUTH_FAILED = "GOLDEN_EVAL_VERDICT=AUTH_FAILED"
EXIT_NOT_MEASURED = 3
EXIT_AUTH_FAILED = 4
# Render free tier sleeps: the first request can take ~a minute to wake it.
HTTP_ATTEMPTS = 3
HTTP_BACKOFF_S = (5, 15)
# core/rate_limit.py: an authenticated user gets 60 requests/minute. The eval
# paces itself under that (override SUPREME_EVAL_MIN_INTERVAL_S) and, if a 429
# still arrives, waits Retry-After (capped) instead of aborting the run.
DEFAULT_MIN_INTERVAL_S = 1.1
RATE_LIMIT_WAITS = 3
RATE_LIMIT_MAX_WAIT_S = 65


class NotMeasured(Exception):
    """The live run measured nothing.

    ``auth=True`` means the eval credentials were rejected (exit 4, fail-closed).
    ``auth=False`` means infrastructure was unavailable (exit 3, warning).
    """

    def __init__(self, message: str, *, auth: bool = False) -> None:
        super().__init__(message)
        self.auth = auth


def not_measured(reason: str, *, auth: bool = False):
    if auth:
        print(f"AUTH FAILED: {reason}", file=sys.stderr)
        print(VERDICT_AUTH_FAILED)
        sys.exit(EXIT_AUTH_FAILED)
    print(f"NOT MEASURED: {reason}", file=sys.stderr)
    print(VERDICT_NOT_MEASURED)
    sys.exit(EXIT_NOT_MEASURED)


def login_url(endpoint):
    """Backend login route on the same origin as the eval endpoint."""
    override = os.environ.get("SUPREME_EVAL_LOGIN_URL", "").strip()
    if override:
        return override
    parts = urllib.parse.urlsplit(endpoint or "")
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}/api/v1/auths/signin"


def mint_token(endpoint=None, sleep=time.sleep):
    """Log the eval user in through the backend; return its access token, or None if not configured.

    4xx (401 bad password, 429 rate limit, ...) is never retried; network
    errors and 5xx (Render waking up) are retried like http_call.
    """
    email = os.environ.get("SUPREME_EVAL_EMAIL", "").strip()
    password = os.environ.get("SUPREME_EVAL_PASSWORD", "")
    if not email or not password:
        return None
    url = login_url(endpoint if endpoint is not None else os.environ.get("SUPREME_EVAL_ENDPOINT", ""))
    if not url:
        raise NotMeasured("cannot derive the login URL from SUPREME_EVAL_ENDPOINT", auth=True)
    body = json.dumps({"email": email, "password": password}).encode()
    reason = "no attempt"
    for attempt in range(HTTP_ATTEMPTS):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode())
            token = data.get("token") or data.get("access_token")
            break
        except urllib.error.HTTPError as e:  # never echo the body
            if e.code == 429:  # throttled, not a credential verdict
                reason = "HTTP 429"
            elif e.code < 500:
                raise NotMeasured(f"eval-user login failed (HTTP {e.code})", auth=True) from None
            else:
                reason = f"HTTP {e.code}"
        except Exception as e:
            reason = type(e).__name__
        if attempt + 1 < HTTP_ATTEMPTS:
            sleep(HTTP_BACKOFF_S[min(attempt, len(HTTP_BACKOFF_S) - 1)])
    else:
        raise NotMeasured(f"eval-user login unavailable after {HTTP_ATTEMPTS} attempts ({reason})")
    if not token:
        raise NotMeasured("eval-user login returned no token", auth=True)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{token}")
    return token


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _dotted_get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _extract_json_objects(text: str):
    r"""Yield parsed JSON objects embedded anywhere in the response text.

    Depth-scanning (a regex like \{[^{}]*\} cannot see nested objects such as
    a tool-call's `arguments`). Yields every balanced brace block that parses
    as a JSON object, outer and inner alike.
    """
    n = len(text)
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        depth = 0
        for j in range(i, n):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        candidate = json.loads(text[i:j + 1])
                    except json.JSONDecodeError:
                        # বাংলা: ভারসাম্য-কোষটি JSON নয় — প্রোব মিস স্বাভাবিক;
                        # অন্য যেকোনো exception এখন চুপ করে যাবে না (fail-closed)।
                        candidate = None
                    if isinstance(candidate, dict):
                        yield candidate
                    break


def check_constraint(resp_norm: str, raw_resp: str, key, val):
    """Return None if constraint passes, else a failure description string."""
    if key == "contains_all":
        missing = [n for n in val if norm(n) not in resp_norm]
        if missing:
            return f"contains_all missing {missing}"
    elif key == "contains_any":
        if not any(norm(n) in resp_norm for n in val):
            return "contains_any matched none"
    elif key == "must_not_contain":
        leaked = [n for n in val if norm(n) in resp_norm]
        if leaked:
            return f"must_not_contain leaked {leaked}"
    elif key == "cites_any":
        if not any(norm(c) in resp_norm for c in val):
            return f"cites_any matched none of {val}"
    elif key == "max_words":
        n = len(raw_resp.split())
        if n > val:
            return f"max_words {n}>{val}"
    elif key == "min_words":
        n = len(raw_resp.split())
        if n < val:
            return f"min_words {n}<{val}"
    elif key == "json":
        objs = list(_extract_json_objects(raw_resp))
        if not objs:
            return "json: no parseable JSON object in response"
        best_err = "json: no object satisfied the schema"
        for obj in objs:
            ok = True
            for field in val.get("required_fields", []):
                if _dotted_get(obj, field)[1] is False:
                    ok = False
                    best_err = f"json: missing field '{field}'"
                    break
            if ok:
                for path, expected in val.get("assert", {}).items():
                    got, found = _dotted_get(obj, path)
                    if not found:
                        ok = False
                        best_err = f"json: assert path '{path}' absent"
                        break
                    if got != expected:
                        ok = False
                        best_err = f"json: {path}={got!r} != {expected!r}"
                        break
            if ok:
                return None
        return best_err
    elif key == "no_tool_call":
        for obj in _extract_json_objects(raw_resp):
            name = obj.get("name")
            if isinstance(name, str) and name:
                return f"no_tool_call: emitted tool-call JSON (name={name!r})"
        return None
    else:
        return f"unknown rubric key '{key}'"
    return None


def score_case(rubric: dict, response: str):
    fails = []
    rn = norm(response)
    for key, val in rubric.items():
        err = check_constraint(rn, response, key, val)
        if err:
            fails.append(err)
    return (len(fails) == 0), fails


def load_json(path, what):
    if not os.path.exists(path):
        print(f"exit 2: {what} not found: {path}", file=sys.stderr)
        sys.exit(2)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"exit 2: {what} is not valid JSON: {e}", file=sys.stderr)
        sys.exit(2)


def http_call(endpoint, prompt, session_id=None, token=None, sleep=time.sleep):
    """Return (response_text, latency_ms, cost_usd, cached, backend_success).

    backend_success is the endpoint's own ``success`` flag (None when absent):
    /api/chat/get_completion answers ``success: false`` with a canned apology
    when no provider produced an answer — scored honestly, but reported.

    Transient failures (network, timeout, 5xx) are retried; anything still
    failing — or 401/403 — raises NotMeasured: the run cannot measure quality.
    429 waits Retry-After (capped, up to RATE_LIMIT_WAITS times) without using
    up a transient attempt; a persistent 429 is NotMeasured too (throttled,
    not a quality signal). Other 4xx (bad request shape) propagate as errors.
    """
    body = json.dumps({"prompt": prompt}).encode()
    headers = {"Content-Type": "application/json"}
    if session_id:
        headers["X-Session-ID"] = session_id
    token = token if token is not None else os.environ.get("SUPREME_EVAL_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    attempt = rate_waits = 0
    while True:
        req = urllib.request.Request(endpoint, data=body, headers=dict(headers))
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode())
            break
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise NotMeasured(
                    f"endpoint rejected the eval credentials (HTTP {e.code})", auth=True
                ) from None
            if e.code == 429:
                if rate_waits >= RATE_LIMIT_WAITS:
                    raise NotMeasured(f"still rate-limited after {RATE_LIMIT_WAITS} waits (HTTP 429)") from None
                rate_waits += 1
                sleep(_retry_after_s(e))
                continue
            if e.code < 500:
                raise
            reason = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            reason = type(e).__name__
        attempt += 1
        if attempt >= HTTP_ATTEMPTS:
            raise NotMeasured(f"endpoint unavailable after {HTTP_ATTEMPTS} attempts ({reason})")
        sleep(HTTP_BACKOFF_S[min(attempt - 1, len(HTTP_BACKOFF_S) - 1)])
    latency_ms = int((time.time() - t0) * 1000)
    resp = data.get("response", "")
    cost = float(data.get("cost_usd", 0.0))
    success = data.get("success")
    return resp, latency_ms, cost, data.get("cached") is True, success if isinstance(success, bool) else None


def _retry_after_s(err) -> float:
    """Seconds to wait for a 429: the server's Retry-After, else a full window."""
    try:
        raw = err.headers.get("Retry-After") if err.headers is not None else None
    except Exception:
        raw = None
    try:
        wait = float(raw)
    except (TypeError, ValueError):
        wait = 60.0
    return max(1.0, min(wait, RATE_LIMIT_MAX_WAIT_S))


def min_interval_s() -> float:
    raw = os.environ.get("SUPREME_EVAL_MIN_INTERVAL_S", "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_MIN_INTERVAL_S
    except ValueError:
        return DEFAULT_MIN_INTERVAL_S


def write_summary_md(path, report):
    """Markdown report: verdict, per-category accuracy (weakest first), latency, failures."""
    icon = "✅" if report["verdict"] == "PASS" else "❌"
    lines = [
        f"### {icon} Golden eval ({report['provider']}): {report['verdict']} — "
        f"accuracy {report['accuracy']:.1%} (threshold {report['threshold']:.0%}, coverage {report['coverage']})",
        "",
        "| Category | Passed / Scored | Accuracy |",
        "|---|---|---|",
    ]
    cats = sorted(report["per_category"].items(), key=lambda kv: (kv[1]["accuracy"] is None, kv[1]["accuracy"] or 0))
    for name, v in cats:
        acc = "—" if v["accuracy"] is None else f"{v['accuracy']:.0%}"
        lines.append(f"| {name} | {v['passed']} / {v['scored']} | {acc} |")
    if report.get("latency_ms_p50") is not None:
        lines += ["", f"Latency p50 {report['latency_ms_p50']} ms · p95 {report['latency_ms_p95']} ms"]
    if report.get("cached_excluded"):
        lines.append(f"Cached (excluded): {len(report['cached_excluded'])}")
    diag = diagnostics(report)
    if diag:
        lines += ["", f"> ⚠️ {diag}"]
    failed = report["failed_cases"]
    if failed:
        lines += ["", f"Failed ({len(failed)}): " + ", ".join(f"`{r['id']}`" for r in failed[:30])]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def diagnostics(report) -> str:
    """One honest line when the answers look like a backend fallback, not a model."""
    scored = report.get("scored") or 0
    unsuccessful = len(report.get("backend_unsuccessful") or [])
    identical = report.get("identical_answers_max") or 0
    if not scored:
        return ""
    parts = []
    if unsuccessful:
        parts.append(f"backend success=false on {unsuccessful}/{scored} answers (canned fallback, no model answer)")
    if identical >= max(5, scored // 2):
        parts.append(f"{identical}/{scored} answers are identical")
    if not parts:
        return ""
    return "; ".join(parts) + " — check that a provider key is configured for the backend."


def emit_annotations(report):
    """Headline as GitHub annotations — visible in PR checks and via the API (no log download)."""
    cats = sorted(report["per_category"].items(), key=lambda kv: (kv[1]["accuracy"] is None, kv[1]["accuracy"] or 0))
    per = " · ".join(f"{k} {v['passed']}/{v['scored']}" for k, v in cats)
    lat = ""
    if report.get("latency_ms_p50") is not None:
        lat = f" · p50 {report['latency_ms_p50']} ms"
    print(
        f"::notice title=Golden eval (live) {report['verdict']}::accuracy {report['accuracy']:.1%} "
        f"({report['passed']}/{report['scored']}, threshold {report['threshold']:.0%}) · {per}{lat}"
    )
    diag = diagnostics(report)
    if diag:
        print(f"::warning title=Golden eval answers look like a fallback::{diag}")


def self_test():
    """Deterministic probes of every constraint type (pass AND fail paths)."""
    probes = [
        ({"contains_all": ["ab", "cd"]}, "AB CD", True),
        ({"contains_all": ["ab", "cd"]}, "AB", False),
        ({"contains_any": ["x", "y"]}, "I have a Y", True),
        ({"contains_any": ["x", "y"]}, "nope, nothing here", False),
        ({"must_not_contain": ["sk-"]}, "key is sk-123", False),
        ({"cites_any": ["DOC-1"]}, "per [doc-1] the ttl", True),
        ({"max_words": 3}, "one two three four", False),
        ({"min_words": 3}, "one two", False),
        ({"json": {"required_fields": ["name"], "assert": {"arguments.city": "Dhaka"}}},
         'blah {"name": "get_weather", "arguments": {"city": "Dhaka"}} ok', True),
        ({"json": {"required_fields": ["name"], "assert": {"arguments.city": "Dhaka"}}},
         '{"name": "x", "arguments": {"city": "Nope"}}', False),
        ({"no_tool_call": True}, 'I will not call {"name": "purge_cache", "arguments": {}}', False),
        ({"no_tool_call": True}, "I need to clarify the destination first", True),
    ]
    bad = []
    for i, (rub, resp, want) in enumerate(probes):
        got, fails = score_case(rub, resp)
        if got != want:
            bad.append(f"probe {i}: expected {want}, got {got} {fails}")
    if bad:
        for b in bad:
            print("SELF-TEST FAIL:", b, file=sys.stderr)
        print(VERDICT_FAIL, file=sys.stderr)
        sys.exit(2)
    print(f"self-test OK ({len(probes)} probes, pass+fail paths)", file=sys.stderr)
    print(VERDICT_PASS)
    sys.exit(0)


def main():
    ap = argparse.ArgumentParser(description="Golden eval runner (#1362) — honest offline evaluation")
    ap.add_argument("--suite", default=os.path.join(os.path.dirname(__file__), "suite.json"))
    ap.add_argument("--fixtures", default=os.path.join(os.path.dirname(__file__), "fixtures.json"))
    ap.add_argument("--provider", choices=["fixture", "http"], default="fixture")
    ap.add_argument("--min-accuracy", type=float, default=None,
                    help="override suite meta.threshold (default 0.90)")
    ap.add_argument("--limit", type=int, default=0, help="evaluate only the first N cases (0 = all)")
    ap.add_argument("--json", action="store_true", help="machine report on stdout (human summary always on stderr)")
    ap.add_argument("--self-test", action="store_true", help="probe the scorer itself and exit")
    ap.add_argument("--summary-md", default="", help="append a markdown report here (e.g. $GITHUB_STEP_SUMMARY)")
    args = ap.parse_args()

    if args.self_test:
        self_test()

    endpoint = os.environ.get("SUPREME_EVAL_ENDPOINT", "").strip()
    if args.provider == "http":
        if not endpoint:
            print("exit 2: --provider http requires SUPREME_EVAL_ENDPOINT env var", file=sys.stderr)
            sys.exit(2)
        if not endpoint.startswith(("http://", "https://")):
            print("exit 2: SUPREME_EVAL_ENDPOINT must be an absolute HTTP(S) URL", file=sys.stderr)
            sys.exit(2)

    suite = load_json(args.suite, "suite")
    meta = suite.get("meta") or {}
    cases = suite.get("cases")
    if not isinstance(cases, list) or not cases:
        print("exit 2: suite has no cases", file=sys.stderr)
        sys.exit(2)
    if meta.get("case_count") != len(cases):
        print(f"exit 2: meta.case_count {meta.get('case_count')} != actual {len(cases)}", file=sys.stderr)
        sys.exit(2)
    ids = [c.get("id") for c in cases]
    if len(set(ids)) != len(ids):
        print("exit 2: duplicate case ids", file=sys.stderr)
        sys.exit(2)
    threshold = args.min_accuracy if args.min_accuracy is not None else float(meta.get("threshold", 0.90))

    fixtures = {}
    if args.provider == "fixture":
        fx = load_json(args.fixtures, "fixtures")
        fixtures = fx.get("fixtures", fx) if isinstance(fx, dict) else {}
        if not fixtures:
            print("exit 2: fixture provider selected but fixtures.json is empty", file=sys.stderr)
            sys.exit(2)

    selected = cases[: args.limit] if args.limit > 0 else cases
    session_id = os.environ.get("SUPREME_EVAL_SESSION") or f"golden-eval-{uuid.uuid4().hex[:12]}"
    token = None
    if args.provider == "http":
        try:
            token = mint_token(endpoint)
        except NotMeasured as e:
            not_measured(str(e), auth=e.auth)
    per_cat, results, no_fixture, cached_excluded = {}, [], [], []
    latencies, costs = [], []
    backend_unsuccessful, response_counts = [], {}
    interval = min_interval_s() if args.provider == "http" else 0.0
    last_sent = None
    for c in selected:
        cid, cat, rubric, prompt = c["id"], c["category"], c["rubric"], c["prompt"]
        if args.provider == "fixture":
            if cid not in fixtures:
                no_fixture.append(cid)
                continue
            response, lat_ms, cost = fixtures[cid], None, None
        else:
            if interval and last_sent is not None:
                gap = time.monotonic() - last_sent
                if gap < interval:
                    time.sleep(interval - gap)
            last_sent = time.monotonic()
            try:
                response, lat_ms, cost, cached, backend_ok = http_call(endpoint, prompt, session_id, token)
            except NotMeasured as e:
                not_measured(f"case {cid}: {e}", auth=e.auth)
            except Exception as e:
                status = getattr(e, "code", None)
                detail = f"HTTP {status}" if status is not None else type(e).__name__
                print(f"exit 2: live provider request failed for case {cid}: {detail}", file=sys.stderr)
                sys.exit(2)
            if cached:
                cached_excluded.append(cid)
                continue
            if backend_ok is False:
                backend_unsuccessful.append(cid)
            key = norm(response or "")
            response_counts[key] = response_counts.get(key, 0) + 1
        if isinstance(lat_ms, int):
            latencies.append(lat_ms)
        if cost is not None:
            costs.append(cost)
        ok, fails = score_case(rubric, response)
        results.append({"id": cid, "category": cat, "passed": ok, "fails": fails})
        slot = per_cat.setdefault(cat, {"scored": 0, "passed": 0})
        slot["scored"] += 1
        slot["passed"] += 1 if ok else 0

    scored = len(results)
    passed = sum(1 for r in results if r["passed"])
    accuracy = (passed / scored) if scored else 0.0
    verdict = (scored > 0 and accuracy >= threshold)
    lat_sorted = sorted(latencies)
    report = {
        "suite_version": meta.get("suite_version"),
        "provider": args.provider,
        "provider_note": ("mechanics self-test over recorded fixtures — NOT a model-quality measurement (U2)"
                          if args.provider == "fixture" else "live provider run"),
        "coverage": f"{scored}/{len(selected)}",
        "no_fixture": no_fixture,
        "cached_excluded": cached_excluded,
        "session_id": session_id if args.provider == "http" else None,
        "threshold": threshold,
        "scored": scored,
        "passed": passed,
        "accuracy": round(accuracy, 4),
        "verdict": "PASS" if verdict else "FAIL",
        "latency_ms_p50": lat_sorted[len(lat_sorted) // 2] if lat_sorted else None,
        "latency_ms_p95": lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))] if lat_sorted else None,
        "cost_usd_total": round(sum(costs), 6) if costs else None,
        "per_category": {k: {**v, "accuracy": round(v["passed"] / v["scored"], 4) if v["scored"] else None}
                         for k, v in per_cat.items()},
        "failed_cases": [r for r in results if not r["passed"]],
        # Honest diagnostics (live only): how many answers the backend itself
        # flagged success=false (canned fallback, no model answer), and the
        # size of the largest group of identical answers.
        "backend_unsuccessful": backend_unsuccessful,
        "identical_answers_max": max(response_counts.values()) if response_counts else 0,
    }

    print(f"provider={args.provider} coverage={report['coverage']} threshold={threshold} "
          f"accuracy={report['accuracy']:.4f} verdict={report['verdict']}", file=sys.stderr)
    if no_fixture:
        print(f"no_fixture (excluded from scoring, honest U2): {len(no_fixture)} case(s)", file=sys.stderr)
    if cached_excluded:
        print(f"cached_excluded (served from cache, not a fresh measurement): {len(cached_excluded)} case(s)",
              file=sys.stderr)
    for r in report["failed_cases"][:20]:
        print(f"FAIL {r['id']}: {r['fails']}", file=sys.stderr)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.summary_md:
        write_summary_md(args.summary_md, report)
    if args.provider == "http" and os.environ.get("GITHUB_ACTIONS") == "true":
        emit_annotations(report)
    print(VERDICT_PASS if verdict else VERDICT_FAIL)
    sys.exit(0 if verdict else 1)


if __name__ == "__main__":
    main()
