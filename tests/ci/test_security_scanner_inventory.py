"""#2443 coverage inventory — security scanner wiring + reverse ratchet.

Inventory of WHERE each security check actually runs (workflows + guard
roster), pinned so wiring drift fails consciously:

* forward: every pinned scanner's wiring markers must still exist in its file;
* reverse: any workflow mentioning a scanner keyword must be pinned for that
  keyword — a new scanner cannot land silently;
* honest gaps are pinned as gaps (gitleaks has config but no in-repo CI
  runner; GitHub-side push protection is not verifiable from this repo).

The gap analysis lives in issue #2443 (per that issue's rule: decisions and
progress stay IN the issue, not in a detached Markdown plan).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"

# scanner → (file relative to repo root, markers that must appear in it)
PINNED_WIRING: dict[str, tuple[str, tuple[str, ...]]] = {
    "codeql-pr": (".github/workflows/ci-pr.yml", ("PR CodeQL", "codeql-action/init")),
    "codeql-weekly": (
        ".github/workflows/ops-maintenance.yml",
        ("codeql-weekly", "codeql-action/init"),
    ),
    # unified-pipeline carries CodeQL references at job/comment level; presence
    # is the pin (job wiring itself is exercised by its own runs).
    "codeql-unified": (".github/workflows/unified-pipeline.yml", ("CodeQL",)),
    "trivy-pr": (
        ".github/workflows/ci-pr.yml",
        ("aquasecurity/trivy-action", "Trivy repo scan"),
    ),
    "osv-pr": (".github/workflows/ci-pr.yml", ("osv-pr",)),
    "osv-full-weekly": (
        ".github/workflows/ops-maintenance.yml",
        ("osv-full", "osv-scanner-action"),
    ),
    "semgrep-pr": (".github/workflows/ci-pr.yml", ("semgrep_guard.py",)),
    "bandit-guard-roster": (
        "ops/ci/run_all_guards.py",
        ("bandit_sast_guard.py", "--check"),
    ),
    "frontend-secrets-guard-roster": (
        "ops/ci/run_all_guards.py",
        ("check_frontend_secrets.py",),
    ),
    "nightly-vuln-sbom": (
        ".github/workflows/_nightly-audits.yml",
        ("auto_vulnerability_scanner.py", "--generate-sbom"),
    ),
}

# keyword (lowercase) → exact set of workflow FILES that may mention it.
PINNED_KEYWORD_WORKFLOWS: dict[str, tuple[str, ...]] = {
    "codeql": (
        ".github/workflows/ci-pr.yml",
        ".github/workflows/ops-maintenance.yml",
        ".github/workflows/unified-pipeline.yml",
    ),
    "trivy": (".github/workflows/ci-pr.yml",),
    "osv-scanner": (
        ".github/workflows/ci-pr.yml",
        ".github/workflows/ops-maintenance.yml",
    ),
    "semgrep": (".github/workflows/ci-pr.yml",),
    # Roster-run in PR lanes (run_all_guards) + nightly detector jobs name it.
    "bandit": (
        ".github/workflows/_nightly-audits.yml",
        ".github/workflows/_nightly-db-security.yml",
    ),
    # HONEST GAP: config exists, no in-repo CI/hook runner names it.
    "gitleaks": (),
    "auto_vulnerability_scanner": (".github/workflows/_nightly-audits.yml",),
}

# IDOR / authorization probe surface (static test coverage; dynamic probes
# need staging authorization per #2443 — out of scope here).
PINNED_IDOR_PROBE_FILES: tuple[str, ...] = (
    "tests/security/test_idor_runtime_matrix.py",
    "apps/core/tests/security/test_cross_account_memory_isolation.py",
)

# .gitleaksignore is ALLOWED by the boundary registry but not present —
# only the live config is pinned.
PINNED_SECRET_CONFIG_FILES: tuple[str, ...] = (
    ".gitleaks.toml",
)


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="ignore")


def test_pinned_wiring_markers_still_exist():
    missing: list[str] = []
    for scanner, (rel, markers) in PINNED_WIRING.items():
        if not (ROOT / rel).is_file():
            missing.append(f"{scanner}: file {rel} missing")
            continue
        text = _read(rel)
        for marker in markers:
            if marker not in text:
                missing.append(f"{scanner}: marker {marker!r} not in {rel}")
    assert missing == []


def test_reverse_ratchet_keyword_workflows_match_pins():
    drifted: list[str] = []
    wf_files = sorted(p for p in WF.glob("*.yml"))
    for keyword, expected in PINNED_KEYWORD_WORKFLOWS.items():
        actual = tuple(
            p.relative_to(ROOT).as_posix() for p in wf_files if keyword in p.read_text(
                encoding="utf-8", errors="ignore"
            ).lower()
        )
        if actual != tuple(sorted(expected)):
            drifted.append(f"{keyword}: expected {expected}, found {actual}")
    assert drifted == []


def test_idor_probe_files_exist():
    missing = [rel for rel in PINNED_IDOR_PROBE_FILES if not (ROOT / rel).is_file()]
    assert missing == []


def test_secret_scan_config_files_exist():
    missing = [rel for rel in PINNED_SECRET_CONFIG_FILES if not (ROOT / rel).is_file()]
    assert missing == []


def test_gitleaks_gap_is_pinned_honestly():
    """Config present, no in-repo runner: the gap itself is the assertion.

    When a CI runner for gitleaks lands, PINNED_KEYWORD_WORKFLOWS['gitleaks']
    must move with it (reverse ratchet fails until then) — conscious update.
    """
    assert (ROOT / ".gitleaks.toml").is_file()
    mentioning = [
        p.relative_to(ROOT).as_posix()
        for p in WF.glob("*.yml")
        if "gitleaks" in p.read_text(encoding="utf-8", errors="ignore").lower()
    ]
    assert mentioning == []
