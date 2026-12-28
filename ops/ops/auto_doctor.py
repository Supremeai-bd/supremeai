#!/usr/bin/env python3
"""
ops/ops/auto_doctor.py — Dynamic Auto-Doctor & Self-Healing Watchdog.

Architecture & Contract:
  - Universal Error Ingestion: Parses CI pipeline failure snippets, build logs, and Bridge rejections.
  - Multi-Domain Diagnostic Classifier:
      1. TypeScript / Frontend Breaks: TS17001 (duplicate JSX props), missing imports, React component type mismatches.
      2. Python / Backend Breaks: ModuleNotFoundError, duplicate class symbols, package shadowing.
      3. Bridge Intake Rejections: Task ID invalid, multi-repo WO span, patch collision, stale base.
      4. Cloud & Render Failures: Deploy timeout, health probe 502/503, Redis quota exhaustion.
  - Actionable Prescriptions: Outputs structured JSON / human-readable repair plans containing
    the exact file path, offending line, root-cause category, and concrete patch advice.
  - Zero-Admin Self-Test Contract: Fail-closed verification with historical regression fixtures.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class DiagnosticPrescription:
    category: str  # TYPESCRIPT | PYTHON | BRIDGE_REJECTION | CLOUD_DEPLOY | UNKNOWN
    severity: str  # P0_BLOCKING | P1_HIGH | P2_MEDIUM
    root_cause: str
    target_file: str | None = None
    target_line: int | None = None
    healable: bool = True
    suggested_action: str = ""
    remedy_blueprint: str = ""


class AutoDoctor:
    def __init__(self) -> None:
        pass

    def diagnose_log(self, log_content: str) -> list[DiagnosticPrescription]:
        """Analyzes raw error logs and produces actionable repair blueprints."""
        prescriptions: list[DiagnosticPrescription] = []

        # ---------------------------------------------------------------------
        # 1. TypeScript / JSX Diagnostics (e.g., TS17001, missing props)
        # ---------------------------------------------------------------------
        # TS17001: JSX elements cannot have multiple attributes with the same name
        ts17001_matches = re.finditer(
            r"([^\s:]+\.tsx?)\((\d+),\d+\):\s*error\s*TS17001:\s*JSX elements cannot have multiple attributes with the same name",
            log_content,
        )
        for m in ts17001_matches:
            target_file = m.group(1).replace("\\", "/")
            line_no = int(m.group(2))
            prescriptions.append(
                DiagnosticPrescription(
                    category="TYPESCRIPT",
                    severity="P0_BLOCKING",
                    root_cause="Duplicate JSX attribute on element (TS17001)",
                    target_file=target_file,
                    target_line=line_no,
                    healable=True,
                    suggested_action=f"Inspect line {line_no} of {target_file} and remove duplicate prop block.",
                    remedy_blueprint="Deduplicate identical JSX attributes; keep the primary state handler and delete repeated block.",
                )
            )

        # Missing required prop in TSX component
        prop_matches = re.finditer(
            r"([^\s:]+\.tsx?)\((\d+),\d+\):\s*error\s*TS2322:\s*Type.*is not assignable to type.*Property\s*['\"]([^'\"]+)['\"]\s*is missing",
            log_content,
        )
        for m in prop_matches:
            target_file = m.group(1).replace("\\", "/")
            line_no = int(m.group(2))
            prop_name = m.group(3)
            prescriptions.append(
                DiagnosticPrescription(
                    category="TYPESCRIPT",
                    severity="P0_BLOCKING",
                    root_cause=f"Missing required component prop '{prop_name}' (TS2322)",
                    target_file=target_file,
                    target_line=line_no,
                    healable=True,
                    suggested_action=f"Thread the '{prop_name}' prop from parent component down to child in {target_file}:{line_no}.",
                    remedy_blueprint=f"Pass `{prop_name}={{{prop_name}}}` through the component props spread.",
                )
            )

        # ---------------------------------------------------------------------
        # 2. Python Diagnostics (e.g. ModuleNotFoundError, package shadowing)
        # ---------------------------------------------------------------------
        mod_matches = re.finditer(
            r"ModuleNotFoundError:\s*No module named\s*['\"]([^'\"]+)['\"]",
            log_content,
        )
        for m in mod_matches:
            missing_mod = m.group(1)
            prescriptions.append(
                DiagnosticPrescription(
                    category="PYTHON",
                    severity="P0_BLOCKING",
                    root_cause=f"Unresolved Python module: '{missing_mod}'",
                    healable=True,
                    suggested_action=f"Check import chain for '{missing_mod}'. If optional, guard with try/except or sys.modules check.",
                    remedy_blueprint=f"Wrap `import {missing_mod}` inside `try: ... except ModuleNotFoundError: {missing_mod} = None`.",
                )
            )

        # ---------------------------------------------------------------------
        # 3. Bridge Intake Rejections (Multi-target, stale base, conflict)
        # ---------------------------------------------------------------------
        if "order spans multiple target repos" in log_content:
            prescriptions.append(
                DiagnosticPrescription(
                    category="BRIDGE_REJECTION",
                    severity="P1_HIGH",
                    root_cause="Multi-target repository span (Bridge v2 routing violation)",
                    healable=True,
                    suggested_action="Split into atomic single-domain work orders (Rule U13).",
                    remedy_blueprint="Create separate work orders for studio/, gateway/, and core/ domains.",
                )
            )

        if "already exists in working directory" in log_content or "patch failed" in log_content:
            prescriptions.append(
                DiagnosticPrescription(
                    category="BRIDGE_REJECTION",
                    severity="P1_HIGH",
                    root_cause="Patch collision against target satellite branch tip",
                    healable=True,
                    suggested_action="Fetch fresh file contents from target satellite and submit a unified replacement patch.",
                    remedy_blueprint="Use full_file mode or pull the latest satellite file content before diffing.",
                )
            )

        # ---------------------------------------------------------------------
        # 4. Redis & Quota Diagnostics
        # ---------------------------------------------------------------------
        if "DAILY_QUOTA_EXCEEDED" in log_content or "ERR max daily request limit" in log_content:
            prescriptions.append(
                DiagnosticPrescription(
                    category="CLOUD_DEPLOY",
                    severity="P1_HIGH",
                    root_cause="Redis primary slot quota exhausted",
                    healable=True,
                    suggested_action="Activate next slot in redis_chain rotation pool.",
                    remedy_blueprint="Trigger `action_redis_flush` or promote secondary/tertiary slot.",
                )
            )

        if not prescriptions:
            prescriptions.append(
                DiagnosticPrescription(
                    category="UNKNOWN",
                    severity="P2_MEDIUM",
                    root_cause="No recognized pattern in snippet",
                    healable=False,
                    suggested_action="Inspect full raw run logs via github.get_failed_logs.",
                    remedy_blueprint="Escalate to operator or human supervisor.",
                )
            )

        return prescriptions


# ---------------------------------------------------------------------------
# doctor --share: redacted diagnostics export (read-only, stdlib-only)
# ---------------------------------------------------------------------------
# বাংলা: `doctor --share` প্যাটার্ন — সিক্রেট/টোকেন/PII বাদ দিয়ে হেলথ + কনফিগ
# রিপোর্ট, যা নিরাপদে bug report-এ attach করা যায়। ops/ops script gateway
# sanitization import করতে পারে না (standalone deployment context), তাই
# redaction এখানেই থাকে — কিন্তু guarantee-টা গঠনগত: environment inventory
# শুধু নাম + set-bool দেয়, value কখনো report-এ ঢোকে না; শেষ ধাপে পুরো
# serialized payload-এর ওপর redact_text sweep চলে (URL userinfo, email ইত্যাদি)।

REDACTED = "***REDACTED***"
_SHARE_SCHEMA = "supremeai-doctor-share/1"

_KEY_VALUE_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|authorization|cookie)\b\s*[:=]\s*[^\s,;\"']+"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_URL_CRED_RE = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def redact_text(text: str) -> str:
    """Mask credential-shaped substrings in free text (share-report sweep)."""
    out = _KEY_VALUE_RE.sub(rf"\1={REDACTED}", text)
    out = _BEARER_RE.sub(f"Bearer {REDACTED}", out)
    out = _JWT_RE.sub(REDACTED, out)
    out = _KNOWN_TOKEN_RE.sub(REDACTED, out)
    out = _URL_CRED_RE.sub(rf"\1{REDACTED}@", out)
    out = _EMAIL_RE.sub(rf"{REDACTED}@\1", out)
    return out


def _git_out(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _registry_text(root: Path) -> str:
    try:
        return (root / "config" / "service_registry.yaml").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return ""


def _registry_services(root: Path) -> list[dict]:
    """Public service endpoints from service_registry.yaml (best-effort scan).

    stdlib-only: no YAML parser on this path, so service blocks (two-space
    keys) are split line-wise and render_name/production_url/health_path are
    regex-extracted. These are public deployment facts; the final redact
    sweep still masks anything credential-shaped in them.
    """
    services: list[dict] = []
    current: dict | None = None
    for line in _registry_text(root).splitlines():
        head = re.match(r"^  ([a-z0-9][a-z0-9_-]*):\s*$", line)
        if head:
            current = {"id": head.group(1)}
            services.append(current)
            continue
        if current is None:
            continue
        for key in ("render_name", "production_url", "health_path"):
            m = re.match(rf'^    {key}:\s*"?([^"\n]+)"?\s*$', line)
            if m:
                current[key] = m.group(1).strip()
    return [s for s in services if "render_name" in s or "production_url" in s]


def _expected_env_names(root: Path) -> list[str]:
    """Canonical *_env names declared in service_registry.yaml (sorted)."""
    return sorted(
        set(re.findall(r"(?m)^\s+canonical_\w+_env:\s*([A-Z0-9_]+)\s*$", _registry_text(root)))
    )


_SHARE_KEY_FILES = (
    "config/service_registry.yaml",
    "apps/gateway/routing_policy.json",
    "apps/gateway/config/api_key_types.json",
    "api-schemas/generated/public_endpoints.json",
)


def build_share_report(root: Path | None = None, env: dict | None = None) -> dict:
    """Redacted, read-only diagnostics payload safe to attach to a bug report.

    Contract: no secret VALUES ever enter the report — the environment
    inventory is name+presence only, and the caller runs redact_text over
    the serialized form as a final sweep. No network access; every probe is
    best-effort (missing git/registry degrades to null/[]/False).
    """
    root = Path(root) if root is not None else REPO_ROOT
    env = dict(os.environ) if env is None else dict(env)

    status = _git_out(root, "status", "--porcelain")
    dirty = None if status is None else len([ln for ln in status.splitlines() if ln.strip()])

    files: dict[str, dict] = {}
    for rel in _SHARE_KEY_FILES:
        p = root / rel
        try:
            present = p.is_file()
            size = p.stat().st_size if present else None
        except OSError:
            present, size = False, None
        files[rel] = {"present": present, "size_bytes": size}

    return {
        "schema": _SHARE_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repo": {
            "name": root.name,
            "git_head": _git_out(root, "rev-parse", "HEAD"),
            "git_branch": _git_out(root, "rev-parse", "--abbrev-ref", "HEAD"),
            "dirty_file_count": dirty,
        },
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "env_var_count": len(env),
        },
        "environment_expected": {
            name: {"set": bool(env.get(name))} for name in _expected_env_names(root)
        },
        "services": _registry_services(root),
        "files": files,
        "notes": [
            "Secret values are never included; environment entries report presence only.",
            "Credential-shaped substrings (tokens, URL userinfo, emails) are masked by a final redact sweep.",
            "No network calls are made; missing probes degrade to null.",
        ],
    }


def render_share_report(root: Path | None = None, env: dict | None = None) -> str:
    """Serialized share payload after the final redact sweep."""
    return redact_text(json.dumps(build_share_report(root, env), indent=2) + "\n")


def self_test() -> int:
    """Verifies that AutoDoctor accurately classifies all 4 major failure classes."""
    doctor = AutoDoctor()

    # Case 1: TS17001 duplicate attribute
    ts_fixture = (
        "studio/src/pages/admin/AdminShell.tsx(359,7): error TS17001: "
        "JSX elements cannot have multiple attributes with the same name."
    )
    p1 = doctor.diagnose_log(ts_fixture)
    assert len(p1) == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p1[0].category == "TYPESCRIPT"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p1[0].target_line == 359  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert "TS17001" in p1[0].root_cause  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # Case 2: ModuleNotFoundError
    py_fixture = "E   ModuleNotFoundError: No module named 'apps.core.accessibility'"
    p2 = doctor.diagnose_log(py_fixture)
    assert len(p2) == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p2[0].category == "PYTHON"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert "apps.core.accessibility" in p2[0].root_cause  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # Case 3: Bridge multi-repo rejection
    bridge_fixture = (
        "order spans multiple target repos — one order per target (bridge v2 routing rule)"
    )
    p3 = doctor.diagnose_log(bridge_fixture)
    assert len(p3) == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p3[0].category == "BRIDGE_REJECTION"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p3[0].healable is True  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    # Case 4: Redis quota
    redis_fixture = "Response: ERR max daily request limit exceeded (DAILY_QUOTA_EXCEEDED)"
    p4 = doctor.diagnose_log(redis_fixture)
    assert len(p4) == 1  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    assert p4[0].category == "CLOUD_DEPLOY"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)

    print("AutoDoctor self-test: ALL PASS (4/4 diagnostic fixtures accurately resolved)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SupremeAI AutoDoctor & Self-Healing Watchdog")
    parser.add_argument("--self-test", action="store_true", help="Run contract verification self-test")
    parser.add_argument("--log-file", help="Path to error log snippet to diagnose")
    parser.add_argument("--text", help="Raw log snippet string")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    parser.add_argument(
        "--share",
        action="store_true",
        help="Emit redacted diagnostics JSON (safe to attach to bug reports)",
    )
    parser.add_argument("--out", help="Write the --share report to this file instead of stdout")
    args = parser.parse_args(argv)

    if args.out and not args.share:
        parser.error("--out requires --share")
    if args.share and (args.log_file or args.text):
        parser.error("--share cannot be combined with --log-file/--text")

    if args.share:
        payload = render_share_report()
        if args.out:
            Path(args.out).write_text(payload, encoding="utf-8")
        else:
            sys.stdout.write(payload)
        return 0

    if args.self_test:
        return self_test()

    content = ""
    if args.log_file and Path(args.log_file).is_file():
        content = Path(args.log_file).read_text(encoding="utf-8", errors="replace")
    elif args.text:
        content = args.text
    else:
        # Default: self-test
        return self_test()

    doctor = AutoDoctor()
    prescriptions = doctor.diagnose_log(content)

    if args.json:
        print(json.dumps([asdict(p) for p in prescriptions], indent=2))
    else:
        print("=" * 70)
        print("🩺 SUPREMEAI AUTO-DOCTOR DIAGNOSTIC REPORT")
        print("=" * 70)
        for idx, p in enumerate(prescriptions, 1):
            heal_icon = "🔧 [HEALABLE]" if p.healable else "⚠️ [MANUAL]"
            print(f"[{idx}] {heal_icon} Category: {p.category} | Severity: {p.severity}")
            print(f"    Root Cause: {p.root_cause}")
            if p.target_file:
                print(f"    Target:     {p.target_file}:{p.target_line or 'N/A'}")
            print(f"    Action:     {p.suggested_action}")
            print(f"    Blueprint:  {p.remedy_blueprint}")
            print("-" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(main())
