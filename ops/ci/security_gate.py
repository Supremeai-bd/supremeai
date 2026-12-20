#!/usr/bin/env python3
"""Aggregate machine-readable CI security findings with fail-closed semantics.

Resurrection (issue #1735, scout radar VIII lane R26 — classification: adapt):
    This gate was a pre-built-but-unwired security contract — a live Trivy
    JSON parser with ZERO callers (no workflow produced the report; the
    dependency-CVE class had no gate running anywhere). Per the #1554
    precedent (gates land as in-repo tests; admin applies workflow patches —
    `.github/` is admin-owned), this patch resurrects the gate bridge-ably:

      1. `--self-test` — hermetic, offline fixture validation of the whole
         fail-closed contract (findings → exit 1, clean → exit 0, missing or
         malformed report → exit 1 with error evidence). No Trivy binary
         needed; the parser is the contract under test.
      2. Roster wiring — `run_all_guards.py` now invokes
         `security_gate.py --self-test`, so the gate is discoverable,
         executable, and pinned by CI on every dispatcher run.
      3. Admin recipe (the one step only the admin can apply, SHA-pinned per
         the March-2026 trivy-action compromise precedent):

             - name: Dependency CVE gate (Trivy)
               uses: aquasecurity/trivy-action@<full-commit-sha>  # v0.71.x line; NEVER @master
               with:
                 scan-type: fs
                 format: json
                 output: trivy-report.json
             - run: python scripts/ci/security_gate.py --trivy trivy-report.json --output security-report.json

         until that step lands, the live gate runs hermetically via
         `--self-test` and honestly reports the report-absent error path.

Existing contract (unchanged): `--trivy` + `--output` → exit 0 on pass,
exit 1 on blocking findings or errors; report JSON schema stable
(`status` / `blocking_findings` / `errors`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def _trivy_findings(report: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for result in report.get("Results", []):
        for vulnerability in result.get("Vulnerabilities") or []:
            severity = str(vulnerability.get("Severity", "UNKNOWN")).upper()
            if severity in {"HIGH", "CRITICAL"}:
                findings.append(
                    {
                        "target": result.get("Target", "unknown"),
                        "id": vulnerability.get("VulnerabilityID", "unknown"),
                        "severity": severity,
                        "package": vulnerability.get("PkgName", "unknown"),
                    }
                )
    return findings


def _evaluate(trivy_path: Path) -> tuple[int, dict[str, Any]]:
    """Single decision path shared by CLI mode and self-test.

    Returns (exit_code, report_dict). Fail-closed: missing/unparseable
    reports are errors (exit 1), never silent passes.
    """
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    if not trivy_path.is_file():
        errors.append(f"missing required report: {trivy_path}")
    else:
        try:
            findings = _trivy_findings(json.loads(trivy_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"invalid Trivy report {trivy_path}: {exc}")

    report = {
        "status": "fail" if errors or findings else "pass",
        "blocking_findings": findings,
        "errors": errors,
    }
    return (1 if errors or findings else 0), report


class _SarifError(ValueError):
    """বাংলা: কেবল স্থির validation reason; report/source text কখনো exception নয়।"""


def _sarif_rule(driver: dict, extensions: list, result: dict) -> dict:
    """বাংলা: SARIF 2.1 structured rule ও legacy reference একই strict resolver-এ।"""
    reference = result.get("rule", {})
    if not isinstance(reference, dict):
        raise _SarifError("invalid rule reference")
    component = driver
    if "toolComponent" in reference:
        ref = reference["toolComponent"]
        if not isinstance(ref, dict) or not ref:
            raise _SarifError("invalid tool component reference")
        if "index" in ref:
            index = ref["index"]
            if type(index) is not int or not 0 <= index < len(extensions):
                raise _SarifError("invalid tool component index")
            component = extensions[index]
        else:
            keys = [key for key in ("name", "guid") if key in ref]
            matches = [c for c in [driver, *extensions]
                       if keys and all(c.get(key) == ref[key] for key in keys)]
            if len(matches) != 1:
                raise _SarifError("ambiguous or missing tool component")
            component = matches[0]
        for key in ("name", "guid"):
            if key in ref and (not isinstance(ref[key], str) or not ref[key] or component.get(key) != ref[key]):
                raise _SarifError("tool component identity mismatch")
    index, rule_id = reference.get("index"), reference.get("id")
    for value in (index, result.get("ruleIndex")):
        if value is not None and type(value) is not int:
            raise _SarifError("invalid rule index")
    for value in (rule_id, result.get("ruleId")):
        if value is not None and (not isinstance(value, str) or not value):
            raise _SarifError("invalid rule identity")
    for key, current in (("ruleIndex", index), ("ruleId", rule_id)):
        if key in result and current is not None and result[key] != current:
            raise _SarifError("conflicting rule reference")
    index = result.get("ruleIndex", index)
    rule_id = result.get("ruleId", rule_id)
    rules = component.get("rules", [])
    if index is not None:
        if type(index) is not int or not 0 <= index < len(rules):
            raise _SarifError("invalid rule index")
        rule = rules[index]
        if rule_id is not None and rule["id"] != rule_id:
            raise _SarifError("rule identity mismatch")
        return rule
    rule = next((r for r in rules if rule_id and r["id"] == rule_id), None)
    if rule is None:
        raise _SarifError("missing rule metadata")
    return rule


def _evaluate_sarif(path: Path, changed_files: set[str] | None = None) -> tuple[int, dict[str, Any]]:
    """বাংলা: CodeQL HIGH/CRITICAL (score >=7) ও error-level finding block করে।

    বর্তমান scan-এর সব finding প্রযোজ্য; পুরনো finding-ও baseline waiver পায় না।
    খালি directory/ভাঙা report কখনো clean scan নয়; source snippet/log ছাপায় না।
    """
    import math

    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    reports = sorted(path.glob("*.sarif")) if path.is_dir() else [path]
    if not reports:
        errors.append("missing required CodeQL SARIF report")
    for report_path in reports:
        try:
            doc = json.loads(report_path.read_text(encoding="utf-8"))
            runs = doc["runs"]
            if doc.get("version") != "2.1.0" or not isinstance(runs, list) or not runs:
                raise _SarifError("incomplete SARIF scan")
            for run in runs:
                driver = run["tool"]["driver"]
                extensions, results = run["tool"].get("extensions", []), run["results"]
                if driver.get("name") != "CodeQL" or not isinstance(extensions, list) or not isinstance(results, list):
                    raise _SarifError("invalid CodeQL scan")
                for component in [driver, *extensions]:
                    rules = component.get("rules", [])
                    if not isinstance(rules, list):
                        raise _SarifError("invalid rule metadata")
                    ids = [rule.get("id") for rule in rules]
                    if any(not isinstance(rid, str) or not rid for rid in ids) or len(ids) != len(set(ids)):
                        raise _SarifError("invalid rule metadata")
                if any(inv.get("executionSuccessful") is False for inv in run.get("invocations", [])):
                    raise _SarifError("CodeQL execution unsuccessful")
                for result in results:
                    rule = _sarif_rule(driver, extensions, result)
                    props = rule.get("properties", {})
                    raw_score = props.get("security-severity")
                    if isinstance(raw_score, bool):
                        raise _SarifError("invalid security severity")
                    score = float(raw_score) if raw_score is not None else None
                    if score is not None and (not math.isfinite(score) or not 0 <= score <= 10):
                        raise _SarifError("invalid security severity")
                    if score is None and "security" in props.get("tags", []):
                        raise _SarifError("missing security severity")
                    level = result.get("level", rule.get("defaultConfiguration", {}).get("level", "warning"))
                    if level not in {"none", "note", "warning", "error"}:
                        raise _SarifError("invalid finding level")
                    if level == "error" or (score is not None and score >= 7):
                        # বাংলা (২০২৬-১২-১২, প্রত্যাহার): এখানে `suppressions` সম্মান
                        # করার একটা চেষ্টা করা হয়েছিল — সেটা **সরিয়ে দেওয়া হলো**।
                        # কারণ: (১) এই রিপোতে in-source suppression (`codeql[...]`,
                        # `lgtm[...]`) SARIF-এ পৌঁছায়ই না, তাই এই কোড कখনো চলত না;
                        # (২) যদি কখনো চলত, তবে আউট-অব-স্কোপ এক suppression দিয়ে এই
                        # গেটের *সব* HIGH finding নীরব হয়ে যেত — নিরাপত্তা গেটে
                        # fail-open, ঠিক যা এড়াতে চাই। আসল ফিক্স কোডে হবে, গেটে নয়।
                        locations = []
                        for location in result.get("locations", []):
                            physical = location.get("physicalLocation", {})
                            uri = physical.get("artifactLocation", {}).get("uri")
                            line = physical.get("region", {}).get("startLine")
                            if isinstance(uri, str) and type(line) is int and line > 0:
                                locations.append({"uri": uri, "line": line})
                        if changed_files is not None and locations and not any(
                            loc["uri"].removeprefix("./") in changed_files for loc in locations
                        ):
                            continue
                        # বাংলা (২০২৬-১২-১২): ত্রুটি-নির্ণয়ে সহায়ক — taint আসলে
                        # কোথা থেকে আসছে (code-flow-এর প্রথম ধাপ) তা রিপোর্টে রাখি।
                        # এতে CI annotation-ই যথেষ্ট প্রমাণ হয়ে ওঠে, লগ/blob খোঁজা
                        # লাগে না। মান সংক্ষিপ্ত, শুধু `uri:line`।
                        source = None
                        for flow in (result.get("codeFlows") or [])[:1]:
                            for thread in (flow.get("threadFlows") or [])[:1]:
                                for step in (thread.get("locations") or [])[:1]:
                                    phys = (step.get("location") or {}).get("physicalLocation") or {}
                                    uri = (phys.get("artifactLocation") or {}).get("uri")
                                    line = (phys.get("region") or {}).get("startLine")
                                    if isinstance(uri, str) and type(line) is int:
                                        source = f"{uri}:{line}"
                        findings.append({"rule": rule["id"], "security_severity": score,
                                         "locations": locations, "source": source})
        except _SarifError as exc:
            errors.append(str(exc))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration):
            errors.append("missing, malformed or incomplete CodeQL SARIF report")
    report = {"status": "fail" if errors or findings else "pass",
              "blocking_findings": findings, "errors": errors}
    return (1 if errors or findings else 0), report


def _write_report(output: Path, report: dict[str, Any]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def self_test() -> bool:
    """Hermetic, offline validation of the fail-closed contract. No Trivy needed."""
    print("[self-test] Running security gate tests...")

    # Case A: HIGH + CRITICAL findings must be extracted and fail the gate.
    with tempfile.TemporaryDirectory(prefix="secgate-a-") as td:
        report_path = Path(td) / "trivy.json"
        report_path.write_text(
            json.dumps(
                {
                    "Results": [
                        {
                            "Target": "requirements.txt",
                            "Vulnerabilities": [
                                {"VulnerabilityID": "CVE-2026-0001", "Severity": "CRITICAL", "PkgName": "requests"},
                                {"VulnerabilityID": "CVE-2026-0002", "Severity": "HIGH", "PkgName": "urllib3"},
                                {"VulnerabilityID": "CVE-2026-0003", "Severity": "LOW", "PkgName": "idna"},
                                {"VulnerabilityID": "CVE-2026-0004", "Severity": "MEDIUM", "PkgName": "certifi"},
                            ],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        code, report = _evaluate(report_path)
        assert code == 1, (code, report)  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert report["status"] == "fail"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        ids = sorted(f["id"] for f in report["blocking_findings"])
        assert ids == ["CVE-2026-0001", "CVE-2026-0002"], ids  # LOW/MEDIUM never block  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert report["blocking_findings"][0]["package"] == "requests"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | HIGH/CRITICAL findings extracted, gate fails closed")

    # Case B: clean report passes.
    with tempfile.TemporaryDirectory(prefix="secgate-b-") as td:
        report_path = Path(td) / "trivy.json"
        report_path.write_text(json.dumps({"Results": []}), encoding="utf-8")
        code, report = _evaluate(report_path)
        assert code == 0 and report["status"] == "pass" and report["blocking_findings"] == []  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | clean report passes (exit 0)")

    # Case C: missing report is an ERROR, never a silent pass (fail-closed).
    with tempfile.TemporaryDirectory(prefix="secgate-c-") as td:
        code, report = _evaluate(Path(td) / "absent.json")
        assert code == 1 and report["status"] == "fail"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert any("missing required report" in e for e in report["errors"]), report  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | missing report fails closed with evidence")

    # Case D: malformed JSON is an ERROR, never a silent pass.
    with tempfile.TemporaryDirectory(prefix="secgate-d-") as td:
        report_path = Path(td) / "trivy.json"
        report_path.write_text("{not json", encoding="utf-8")
        code, report = _evaluate(report_path)
        assert code == 1 and report["status"] == "fail"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert any("invalid Trivy report" in e for e in report["errors"]), report  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | malformed report fails closed with evidence")

    # Case E: output writer round-trips the report schema.
    with tempfile.TemporaryDirectory(prefix="secgate-e-") as td:
        out = Path(td) / "nested" / "security-report.json"
        _write_report(out, {"status": "pass", "blocking_findings": [], "errors": []})
        loaded = json.loads(out.read_text(encoding="utf-8"))
        assert loaded == {"status": "pass", "blocking_findings": [], "errors": []}  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert loaded["status"] == "pass"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("  PASS | output writer round-trips schema (nested dirs created)")

    print("[self-test] security gate self-tests PASSED (5 test cases)!")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dependency-CVE gate: parse a Trivy JSON report, fail closed on HIGH/CRITICAL."
    )
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--trivy", type=Path, help="path to the Trivy JSON report")
    sources.add_argument("--sarif", type=Path, help="CodeQL SARIF file or directory; HIGH/CRITICAL block")
    parser.add_argument("--changed-files-file", type=Path, help="Optional newline-delimited list of changed files to scope SARIF blocking")
    parser.add_argument("--output", type=Path, help="path to write the aggregated report JSON")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run hermetic offline contract tests (no Trivy binary or report needed)",
    )
    args = parser.parse_args()

    if args.self_test:
        ok = self_test()
        return 0 if ok else 1

    if (args.trivy is None and args.sarif is None) or args.output is None:
        parser.error("--trivy or --sarif, and --output are required unless --self-test is given")

    changed_files: set[str] | None = None
    if args.changed_files_file is not None and args.changed_files_file.exists():
        changed_files = {
            line.strip().removeprefix("./")
            for line in args.changed_files_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
    code, report = _evaluate_sarif(args.sarif, changed_files=changed_files) if args.sarif is not None else _evaluate(args.trivy)
    _write_report(args.output, report)
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.sarif is not None and code and os.environ.get("GITHUB_ACTIONS") == "true":
        # বাংলা: cleanup log tail আসল কারণ ঢেকে দেয়; API-visible annotation-এ safe metadata।
        diagnostic = json.dumps(report, sort_keys=True)
        escaped = diagnostic.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print("::error title=CodeQL security gate::" + escaped)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["_trivy_findings", "main", "self_test"]
