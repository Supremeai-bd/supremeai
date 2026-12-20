#!/usr/bin/env python3
"""SupremeAI — IDOR & Broken-Access-Control runtime matrix probe (SEC-HARDEN P8).

Runs a cross-account access-control matrix against a LIVE staging environment
(the part of the security audit that static analysis cannot prove). For each
resource owned by account A it verifies:
    1. No token            -> 401/403 (unauthenticated denied)
    2. Account A token     -> 2xx    (ownership sanity check)
    3. Account B token     -> 401/403/404 (cross-account denied)
Any 2xx response without a token or for account B is a confirmed access-control finding
(exit code 2). Unexpected statuses, network errors, or failed owner sanity checks are
inconclusive and can never produce a clean/pass verdict.

Configuration — all dynamic via environment (zero hardcoding):
    IDOR_BASE_URL          (or DAST_BASE_URL)  e.g. https://staging.supremeai.app
    IDOR_USER_A_EMAIL / IDOR_USER_A_PASSWORD   owner account
    IDOR_USER_B_EMAIL / IDOR_USER_B_PASSWORD   attacking account
    IDOR_RESOURCES         comma-separated "METHOD /path" pairs owned by A, e.g.
                           "GET /api/v1/projects/proj-alice,DELETE /api/v1/projects/proj-alice"
    IDOR_TIMEOUT           per-request timeout seconds (default 15)

Usage:
    python scripts/security/idor_runtime_matrix.py
Output: JSON report under reports/idor_matrix_<timestamp>.json + console table.
Exit codes: 0 complete with no confirmed findings · 1 not assessed/partial/failed · 2 confirmed access-control findings.

stdlib-only on purpose (runs in CI runners and lambdas without extra deps).
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return default


def _request(
    base: str, method: str, path: str, token: str | None = None, timeout: float = 15.0
) -> tuple[int, dict]:
    url = base.rstrip("/") + path
    headers = {
        "Accept": "application/json",
        "User-Agent": "SupremeAI-IdorMatrix/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            body = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        status = e.code
        body = e.read().decode("utf-8", errors="replace")
    except Exception as e:
        return -1, {"error": str(e)}
    payload: dict = {}
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        payload = {"raw": body[:500]}
    return status, payload


def _login(base: str, email: str, password: str, timeout: float) -> str:
    """Obtain an access token via POST /auth/login (JSON first, form fallback)."""
    url = base.rstrip("/") + "/auth/login"
    data = urllib.parse.urlencode({"email": email, "password": password}).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"login failed for {email}: HTTP {e.code}") from e
    token = (
        payload.get("access_token")
        or payload.get("token")
        or (payload.get("data") or {}).get("access_token", "")
    )
    if not token:
        raise RuntimeError(
            f"login succeeded for {email} but no access token in response: {list(payload)[:6]}"
        )
    return str(token)


def _classify(status: int) -> str:
    if isinstance(status, bool) or not isinstance(status, int):
        return "ERROR"
    if 200 <= status < 300:
        return "ALLOW"
    if status in {401, 403, 404}:
        return "DENY"
    if status == -1:
        return "ERROR"
    return f"OTHER({status})"


def _evaluate_resource(
    method: str, path: str, anon_status: int, owner_status: int, other_status: int
) -> tuple[dict, list[dict], list[dict]]:
    """Evaluate one matrix row without treating unrecognized outcomes as denial."""
    outcomes = {
        "no_token_outcome": _classify(anon_status),
        "owner_a_outcome": _classify(owner_status),
        "cross_account_b_outcome": _classify(other_status),
    }
    row = {
        "method": method,
        "path": path,
        "no_token": anon_status,
        "owner_a": owner_status,
        "cross_account_b": other_status,
        **outcomes,
    }
    findings: list[dict] = []
    inconclusive: list[dict] = []

    # বাংলা: 2xx unauthenticated/অন্য-tenant access নিশ্চিত finding; 5xx/timeout কখনো DENY নয়।
    if outcomes["no_token_outcome"] == "ALLOW":
        findings.append(
            {
                "severity": "critical",
                "title": "Unauthenticated access to protected resource",
                "method": method,
                "path": path,
                "observed_status": anon_status,
            }
        )
    elif outcomes["no_token_outcome"] != "DENY":
        inconclusive.append(
            {
                "check": "unauthenticated_denied",
                "method": method,
                "path": path,
                "observed_status": anon_status,
                "outcome": outcomes["no_token_outcome"],
            }
        )

    if outcomes["owner_a_outcome"] != "ALLOW":
        inconclusive.append(
            {
                "check": "owner_allowed",
                "method": method,
                "path": path,
                "observed_status": owner_status,
                "outcome": outcomes["owner_a_outcome"],
            }
        )

    if outcomes["cross_account_b_outcome"] == "ALLOW":
        findings.append(
            {
                "severity": "critical",
                "title": "Broken Access Control / IDOR",
                "method": method,
                "path": path,
                "cross_account_b_status": other_status,
            }
        )
    elif outcomes["cross_account_b_outcome"] != "DENY":
        inconclusive.append(
            {
                "check": "cross_account_denied",
                "method": method,
                "path": path,
                "observed_status": other_status,
                "outcome": outcomes["cross_account_b_outcome"],
            }
        )

    row["assessment_complete"] = not inconclusive
    row["verdict"] = (
        "finding" if findings else ("inconclusive" if inconclusive else "ok")
    )
    return row, findings, inconclusive


def _verified(
    rows: list[dict], outcome_key: str, success: str, violation: str
) -> bool | None:
    """Return None when evidence is insufficient; never infer verification from an error."""
    if not rows:
        return None
    outcomes = [row[outcome_key] for row in rows]
    if any(outcome == violation for outcome in outcomes):
        return False
    if any(outcome != success for outcome in outcomes):
        return None
    return True


def _assessment_status(rows: list[dict]) -> str:
    if not rows:
        return "not_assessed"
    if all(row["assessment_complete"] for row in rows):
        return "complete"
    outcomes = (
        row[key]
        for row in rows
        for key in ("no_token_outcome", "owner_a_outcome", "cross_account_b_outcome")
    )
    if any(outcome in {"ALLOW", "DENY"} for outcome in outcomes):
        return "partial"
    return "failed"


def _build_report(
    assessment_status: str,
    rows: list[dict],
    findings: list[dict],
    inconclusive: list[dict],
    errors: list[str],
) -> dict:
    return {
        "tool": "supremeai-idor-matrix",
        "timestamp": datetime.now(UTC).isoformat(),
        "assessment_status": assessment_status,
        "verified": {
            "unauthenticated_denied": _verified(
                rows, "no_token_outcome", "DENY", "ALLOW"
            ),
            "owner_allowed": _verified(rows, "owner_a_outcome", "ALLOW", "DENY"),
            "cross_account_denied": _verified(
                rows, "cross_account_b_outcome", "DENY", "ALLOW"
            ),
        },
        "findings": findings,
        "inconclusive": inconclusive,
        "errors": errors,
        "rows": rows,
    }


def _write_report(report: dict) -> str:
    os.makedirs("reports", exist_ok=True)
    out = f"reports/idor_matrix_{int(time.time())}.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    print(f"Report written: {out}")

    summary_path = _env("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write(
                "### IDOR access-control matrix\n\n"
                f"**Assessment status:** `{report['assessment_status']}`\n\n"
                f"- Confirmed findings: {len(report['findings'])}\n"
                f"- Inconclusive checks: {len(report['inconclusive'])}\n"
                f"- Errors: {len(report['errors'])}\n"
            )
    return out


def _parse_resources(raw: str) -> tuple[list[tuple[str, str]], bool]:
    resources: list[tuple[str, str]] = []
    invalid = False
    allowed_methods = {"GET", "POST", "PUT", "PATCH", "DELETE"}
    for item in raw.split(","):
        parts = item.strip().split(maxsplit=1)
        if len(parts) != 2 or parts[0].upper() not in allowed_methods:
            invalid = True
            continue
        method, path = parts[0].upper(), parts[1]
        try:
            parsed = urllib.parse.urlsplit(path)
        except ValueError:
            invalid = True
            continue
        if (
            not path.startswith("/")
            or path.startswith("//")
            or parsed.scheme
            or parsed.netloc
            or parsed.fragment
            or "\\" in path
            or any(char in path for char in "\r\n")
        ):
            invalid = True
            continue
        resources.append((method, path))
    return resources, invalid or not resources


def _write_unassessed(errors: list[str]) -> int:
    report = _build_report("not_assessed", [], [], [], errors)
    _write_report(report)
    print("NOT_ASSESSED: no matrix requests were made.", file=sys.stderr)
    return 1


def main() -> int:
    base = _env("IDOR_BASE_URL", "DAST_BASE_URL")
    email_a = _env("IDOR_USER_A_EMAIL")
    pass_a = _env("IDOR_USER_A_PASSWORD")
    email_b = _env("IDOR_USER_B_EMAIL")
    pass_b = _env("IDOR_USER_B_PASSWORD")
    resources_raw = _env("IDOR_RESOURCES")
    try:
        timeout = float(_env("IDOR_TIMEOUT", default="15") or "15")
    except ValueError:
        return _write_unassessed(["invalid IDOR_TIMEOUT"])
    if not math.isfinite(timeout) or timeout <= 0:
        return _write_unassessed(["IDOR_TIMEOUT must be finite and positive"])

    missing = []
    if not base:
        missing.append("IDOR_BASE_URL")
    if not (email_a and pass_a):
        missing.append("IDOR_USER_A_EMAIL/IDOR_USER_A_PASSWORD")
    if not (email_b and pass_b):
        missing.append("IDOR_USER_B_EMAIL/IDOR_USER_B_PASSWORD")
    if not resources_raw:
        missing.append("IDOR_RESOURCES")
    if missing:
        return _write_unassessed(
            ["missing required configuration: " + ", ".join(missing)]
        )

    resources, invalid_resources = _parse_resources(resources_raw)
    if invalid_resources:
        return _write_unassessed(["IDOR_RESOURCES contains invalid or empty entries"])

    print("[*] Target and two test accounts configured.")
    print(f"[*] Resources under test: {len(resources)}")

    try:
        token_a = _login(base, email_a, pass_a, timeout)
        token_b = _login(base, email_b, pass_b, timeout)
    except Exception as exc:
        report = _build_report(
            "failed",
            [],
            [],
            [],
            [f"account authentication failed ({type(exc).__name__})"],
        )
        _write_report(report)
        print("FAILED: test-account authentication did not complete.", file=sys.stderr)
        return 1
    print("[+] Both test accounts authenticated.")

    findings: list[dict] = []
    inconclusive: list[dict] = []
    rows: list[dict] = []
    for method, path in resources:
        anon_status, _ = _request(base, method, path, token=None, timeout=timeout)
        owner_status, _ = _request(base, method, path, token=token_a, timeout=timeout)
        other_status, _ = _request(base, method, path, token=token_b, timeout=timeout)
        row, row_findings, row_inconclusive = _evaluate_resource(
            method, path, anon_status, owner_status, other_status
        )
        rows.append(row)
        findings.extend(row_findings)
        inconclusive.extend(row_inconclusive)

    print("\n" + "=" * 62)
    print(f"{'METHOD':<8} {'anon':<8} {'A':<8} {'B':<8} verdict")
    print("=" * 62)
    for row in rows:
        print(
            f"{row['method']:<8} {row['no_token']:<8} {row['owner_a']:<8} "
            f"{row['cross_account_b']:<8} {row['verdict']}"
        )
    print("=" * 62)

    status = _assessment_status(rows)
    report = _build_report(status, rows, findings, inconclusive, [])
    _write_report(report)
    if findings:
        print(
            f"\n[!] COMPLETE/INCOMPLETE WITH {len(findings)} CONFIRMED FINDING(S).",
            file=sys.stderr,
        )
        return 2
    if status != "complete":
        print(
            f"\n[!] {status.upper()}: results are not a clean assessment.",
            file=sys.stderr,
        )
        return 1
    print("\n[+] COMPLETE: all unauthenticated/owner/cross-account checks verified.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
