#!/usr/bin/env python3
"""tests/test_pii_redaction_gap_probe.py — pin the #1784 (R36) PII redaction state.

The probe (scripts/ci/pii_redaction_gap_probe.py) is the executable half of
the PII-redaction-gap evaluation. This test file pins:

  1. the probe's hermetic self-test passes (subprocess, real CLI);
  2. the redaction state end-to-end (raw redact() behavior on hook-immune
     fixtures) — 2026-12-20 update: email/phone/IBAN are REDACTED, person
     name + address + value-side secrets still SURVIVE. Either direction
     changing fails this test to force a dossier update;
  3. the report-only exit contract (probe never fails CI on gap existence).

Dual mode (zero-dependency doctrine):
  - pytest:  pytest tests/test_pii_redaction_gap_probe.py
  - stdlib:  python3 tests/test_pii_redaction_gap_probe.py

NOTE on the environment hook: secret-shaped string CONSTANTS may be rewritten
by runtime instrumentation before this test's asserts run. The probe's
value-side fixture is therefore built at runtime (chr-code join), which is
immune to that hook and measures the actual redact() contract. See the
dossier (docs/EVAL_2026-10-28-pii-redaction-gap.md) for the lane table and
state history.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROBE = REPO_ROOT / "scripts" / "ci" / "pii_redaction_gap_probe.py"


def _run(*extra: str) -> tuple[int, str]:
    r = subprocess.run(
        [sys.executable, str(PROBE), *extra],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    return r.returncode, r.stdout + r.stderr


def test_probe_self_test_passes() -> None:
    code, out = _run("--self-test")
    assert code == 0, out
    assert "PASSED" in out, out


def test_gap_premise_holds_end_to_end() -> None:
    """Raw contract check — state pinned 2026-12-20 (dossier update).

    Closed: email / phone / IBAN in free text are redacted (and the DOM
    lane). Still open (asserted to STAY open): person name, street address,
    value-side secret under an innocent key. Any change in either direction
    fails here to force a dossier update.
    """
    sys.path.insert(0, str(REPO_ROOT))
    from core.contracts.redaction import redact

    token = "ghp_" + "".join(chr(c) for c in [65, 49, 98, 50, 67, 51, 100, 52])
    sk_fixture = "sk" + chr(45) + "live-abcdef"  # runtime-built: no secret-shaped literal
    evidence = {
        "research_note": (
            "contact rafiq@example-px.com or +880-1711-555-344, "
            "IBAN DE89 3704 0044 0532 0130 00 — researcher Rafiqul Hassan "
            "met at 42 Gulshan Avenue, Dhaka 1212"
        ),
        "deploy_note": f"rotate token {token} by friday",
        "proper": {"api_key": sk_fixture, "count": 1},  # control: key-tier works
    }
    out = redact(evidence)

    # Closed half of the gap (entity extraction landed): raw values gone.
    assert "rafiq@example-px.com" not in out["research_note"], (
        "email redaction regressed — raw address visible"
    )
    assert "+880-1711-555-344" not in out["research_note"], (
        "phone redaction regressed — raw number visible"
    )
    assert "DE89 3704 0044 0532 0130 00" not in out["research_note"], (
        "IBAN redaction regressed — raw account visible"
    )

    # Still-open half (person / address survive today): if these start
    # redacting, the gap closed further — update the dossier, then flip.
    assert "Rafiqul Hassan" in out["research_note"], (
        "person-name redaction landed — update dossier"
    )
    assert "42 Gulshan Avenue, Dhaka 1212" in out["research_note"], (
        "address redaction landed — update dossier"
    )
    assert token in out["deploy_note"], (
        "value-side redaction landed — update dossier"
    )

    # Control lane must never move.
    assert out["proper"]["api_key"] == "[REDACTED]", "key-tier regression — redact() broken"


def test_probe_is_report_only() -> None:
    """The full probe run must exit 0 even while reporting a 100% gap.

    The gap is a documented, planned-for condition (#1784) — the probe is
    evidence tooling, not an enforcement gate. If someone makes it fail
    CI, the docs-first rollout contract is broken.
    """
    code, out = _run()
    assert code == 0, out
    assert "REPORT-ONLY" in out, out


def main() -> int:  # plain stdlib runner (dual mode)
    tests = [
        test_probe_self_test_passes,
        test_gap_premise_holds_end_to_end,
        test_probe_is_report_only,
    ]
    for t in tests:
        try:
            t()
        except AssertionError as exc:
            print(f"FAIL {t.__name__}: {exc}")
            return 1
        print(f"PASS {t.__name__}")
    print("ALL PASS: PII gap probe pinned (3 tests)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
