"""Frozen task-envelope contract, scope helpers, and safe command execution.

This module owns the runner's input contract and its pure/helper operations.
It intentionally has no runner orchestration dependency, so the CLI and
``AgentRunner`` can consume the contract without coupling validation to the
execution lifecycle.
"""
from __future__ import annotations

import fnmatch
import json
import re
import shlex
import subprocess  # nosec B404 - list-argv subprocess, shell=False default
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Frozen contract constants
# ---------------------------------------------------------------------------

ENVELOPE_FORMAT = "task-envelope-v1"
ENVELOPE_VERSION = 1
AGENT_LOOP_SPEC_SSOT = "docs/AGENT_LOOP_SPEC.md §4"
RUNNER_CONTRACT_VERSION = "agent-runner-contract/1"

# AGENTS.md §3 — the canonical 8 steps, in execution order.
STEPS = (
    "understand", "rules", "inspect", "claim",
    "work", "verify", "record", "return",
)
STEP_TITLES = {
    "understand": "Understand",
    "rules": "Rules",
    "inspect": "Inspect",
    "claim": "Claim",
    "work": "Work",
    "verify": "Verify",
    "record": "Record",
    "return": "Return",
}

# Issue #334 Verification Contract — exactly three tiers, in order.
VERIFY_TIERS = ("reflection", "boot-smoke", "test-suite")

# docs/AGENT_LOOP_SPEC.md §2 envelope scope defaults — forbidden always wins.
FORBIDDEN_DEFAULTS = (".env*", "secrets/**", "credentials/**", "vault/**")

EVIDENCE_FILE_PREFIX = "runner-evidence"
CLAIM_FILE_PREFIX = "claim"
MAX_OUTPUT_TAIL = 2000
DEFAULT_TIMEOUT_S = 60

SECRET_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer first: the keyword pattern below would otherwise consume only the
    # scheme word ("Authorization: Bearer" -> "Authorization=<redacted>") and
    # strand the credential itself. Fail-closed ordering: longest-secret first.
    (re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}"), "Bearer <redacted>"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|apikey|token|secret|password|passwd|authorization|credential)\b\s*[=:]\s*\S+"
        ),
        r"\1=<redacted>",
    ),
    (
        re.compile(r"\b([A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD))\s*=\s*\S+"),
        r"\1=<redacted>",
    ),
)


# ---------------------------------------------------------------------------
# Errors — honest, path/step-annotated, fail-closed
# ---------------------------------------------------------------------------


class RunnerError(RuntimeError):
    """Base error: names the step and (when known) the offending path."""

    def __init__(self, message: str, *, step: str = "", path: str = "") -> None:
        self.step = step
        self.path = path
        suffix = ""
        if step:
            suffix += f" [step: {step}]"
        if path:
            suffix += f" [path: {path}]"
        super().__init__(f"{message}{suffix}")


class EnvelopeError(RunnerError):
    """The task envelope violates task-envelope-v1 (docs/AGENT_LOOP_SPEC.md §2)."""


class ScopeViolation(RunnerError):
    """A work-manifest path is outside scope.touching_files (AGENTS.md U1)."""


class ClaimError(RunnerError):
    """Work attempted without a held claim marker ('no claim, no work')."""


class VerificationError(RunnerError):
    """A verification tier failed; Record stays blocked until all pass."""


# ---------------------------------------------------------------------------
# Envelope loading + validation (fail-closed, field-path annotated)
# ---------------------------------------------------------------------------


def load_envelope(raw: str | bytes, path: str = "<stdin>") -> dict[str, Any]:
    """Parse and validate a task-envelope-v1 payload. Raises EnvelopeError."""
    try:
        doc = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EnvelopeError(f"envelope is not valid JSON: {exc}", path=path) from exc
    if not isinstance(doc, dict):
        raise EnvelopeError("envelope root must be a JSON object", path=path)
    env = doc.get("task_envelope", doc)
    if not isinstance(env, dict):
        raise EnvelopeError("task_envelope must be a JSON object", path=path)
    validate_envelope(env, path=path)
    return env


def _require_str(env: dict[str, Any], key: str, path: str) -> str:
    val = env.get(key)
    if not isinstance(val, str) or not val.strip():
        raise EnvelopeError(
            f"envelope field '{key}' must be a non-empty string", path=path
        )
    return val


def validate_envelope(env: dict[str, Any], path: str = "<envelope>") -> None:
    """Validate the frozen v1 fields. Missing anything = EnvelopeError."""
    version = env.get("envelope_version")
    if version != ENVELOPE_VERSION:
        raise EnvelopeError(
            f"envelope_version must be {ENVELOPE_VERSION}, got {version!r}", path=path
        )
    fmt = env.get("output_format")
    if fmt != ENVELOPE_FORMAT:
        raise EnvelopeError(
            f"output_format must be '{ENVELOPE_FORMAT}', got {fmt!r}", path=path
        )
    _require_str(env, "task_id", path)
    _require_str(env, "objective", path)

    submission = env.get("submission")
    if not isinstance(submission, dict):
        raise EnvelopeError("envelope field 'submission' must be an object", path=path)
    _require_str(submission, "pathway", f"{path}.submission")
    _require_str(submission, "base_branch", f"{path}.submission")
    _require_str(submission, "pr_title_prefix", f"{path}.submission")

    scope = env.get("scope")
    if not isinstance(scope, dict):
        raise EnvelopeError("envelope field 'scope' must be an object", path=path)
    touching = scope.get("touching_files")
    if not isinstance(touching, list) or not touching or not all(
        isinstance(t, str) and t.strip() for t in touching
    ):
        raise EnvelopeError(
            "scope.touching_files must be a non-empty list of non-empty strings",
            path=f"{path}.scope",
        )

    if submission.get("issue_reference_required"):
        issue = env.get("issue")
        if issue in (None, "", 0):
            raise EnvelopeError(
                "submission.issue_reference_required=true but envelope field "
                "'issue' is missing — Closes #N could never ride (AGENTS.md U8)",
                path=f"{path}.submission",
            )


def build_envelope_from_issue(
    *,
    task_id: str,
    issue: str | int,
    objective: str,
    touching_files: Iterable[str],
    pr_title_prefix: str = "feat(open):",
    pathway: str = "bridge_submit_patch",
    forbidden_paths: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Convenience builder — the minimal valid envelope the runner accepts.

    Real runs should consume the loop's ``--task-envelope`` output; this
    builder exists so tests, demos, and tooling can construct the same
    shape without tribal knowledge.
    """
    return {
        "envelope_version": ENVELOPE_VERSION,
        "output_format": ENVELOPE_FORMAT,
        "task_id": task_id,
        "issue": str(issue),
        "objective": objective,
        "scope": {
            "touching_files": list(touching_files),
            "forbidden_paths": list(forbidden_paths) if forbidden_paths else list(FORBIDDEN_DEFAULTS),
        },
        "submission": {
            "pathway": pathway,
            "base_branch": "main",
            "pr_title_prefix": pr_title_prefix,
            "issue_reference_required": True,
        },
    }


# ---------------------------------------------------------------------------
# Scope matching + redaction helpers
# ---------------------------------------------------------------------------


def normalize_path(path: str) -> str:
    """Repo-relative POSIX path; rejects traversal and absolute escapes."""
    p = (path or "").strip().replace("\\", "/")
    if p.startswith("./"):
        p = p[2:]
    if p.startswith("/") or ".." in p.split("/"):
        raise ScopeViolation(f"path escapes the repository workspace: {path!r}", path=path)
    return p.rstrip("/")


def path_matches(path: str, pattern: str) -> bool:
    """fnmatch with directory-prefix support ('runner' matches 'runner/x.py')."""
    norm = normalize_path(path)
    pat = pattern.strip().replace("\\", "/").rstrip("/")
    if not pat:
        return False
    if fnmatch.fnmatch(norm, pat):
        return True
    if fnmatch.fnmatch(norm, pat + "/*") or fnmatch.fnmatch(norm, pat + "/**"):
        return True
    return norm == pat


def path_matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(path_matches(path, pat) for pat in patterns)


def redact(text: str) -> str:
    """Best-effort secret redaction for captured output (never a leak channel)."""
    out = text or ""
    for pattern, replacement in SECRET_HINTS:
        out = pattern.sub(replacement, out)
    return out


def run_command(
    cmd: list[str], cwd: str | Path, timeout_s: int = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Run one verification command; capture redacted tail + exit + duration."""
    started = time.monotonic()
    try:
        proc = subprocess.run(  # nosec B603 - argv list from contract callers, timeout + check=False + redacted output; noqa: S603 — fixed argv list, never a shell
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        tail = redact(proc.stdout or "")
        err_tail = redact(proc.stderr or "")
        combined = (tail + ("\n" + err_tail if err_tail.strip() else "")).strip()
        return {
            "command": " ".join(shlex.quote(c) for c in cmd),
            "exit_code": proc.returncode,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "output_tail": combined[-MAX_OUTPUT_TAIL:],
            "passed": proc.returncode == 0,
        }
    except FileNotFoundError:
        return {
            "command": " ".join(shlex.quote(c) for c in cmd),
            "exit_code": None,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "output_tail": f"executable not found: {cmd[0]!r}",
            "passed": False,
        }
    except subprocess.TimeoutExpired:
        return {
            "command": " ".join(shlex.quote(c) for c in cmd),
            "exit_code": None,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "output_tail": f"timed out after {timeout_s}s",
            "passed": False,
        }
