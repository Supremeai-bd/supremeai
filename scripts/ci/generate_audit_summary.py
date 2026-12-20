import os

try:
    from scripts.ci.emit_finding import _LEVEL_FILES
except ImportError:  # pragma: no cover - direct script execution
    from emit_finding import _LEVEL_FILES


def classify_assessment_status(
    *,
    passed: list[str],
    errors: list[str],
    warnings: list[str],
    hints: list[str],
    not_assessed: list[str],
) -> tuple[str, str]:
    """বাংলা মন্তব্য (#2443): complete, partial, not_assessed ও failed আলাদা রাখা —
    আংশিক বা না-চলা রানকে কখনোই clean/PASSED বলা যাবে না।"""
    if errors:
        return "failed", "### ❌ Status: **FAILED**"
    if not_assessed and not passed:
        return "not_assessed", "### ⚪ Status: **NOT ASSESSED**"
    if not_assessed:
        return "partial", "### 🟠 Status: **PARTIAL (INCOMPLETE ASSESSMENT)**"
    if not passed and not warnings and not hints:
        return "not_assessed", "### ⚪ Status: **NOT ASSESSED**"
    if warnings:
        return "complete", "### ⚠️ Status: **PASSED WITH WARNINGS**"
    if hints:
        return "complete", "### 💡 Status: **PASSED WITH HINTS**"
    return "complete", "### ✅ Status: **PASSED**"


def generate_summary():
    """Build a consolidated CI audit report from ci-reports/* files.

    Reads summary.txt (passed checks), errors.txt, warnings.txt, hints.txt,
    and not_assessed.txt (#2443 honest assessment status contract).
    """
    report_dir = "ci-reports"
    summary_file = os.path.join(report_dir, "summary.txt")
    errors_file = os.path.join(report_dir, "errors.txt")
    warnings_file = os.path.join(report_dir, _LEVEL_FILES["warning"])
    hints_file = os.path.join(report_dir, _LEVEL_FILES["hint"])
    not_assessed_file = os.path.join(report_dir, _LEVEL_FILES["not_assessed"])

    summary_md = ["# 🛡️ SupremeAI CI Audit Report\n"]

    def read_lines(filepath):
        if os.path.exists(filepath):
            with open(filepath, 'r', encoding='utf-8') as f:
                return [line.strip() for line in f if line.strip()]
        return []

    passed = read_lines(summary_file)
    errors = read_lines(errors_file)
    warnings = read_lines(warnings_file)
    hints = read_lines(hints_file)
    not_assessed = read_lines(not_assessed_file)

    _state, status_heading = classify_assessment_status(
        passed=passed,
        errors=errors,
        warnings=warnings,
        hints=hints,
        not_assessed=not_assessed,
    )
    summary_md.append(status_heading)

    summary_md.append("\n---\n")

    summary_md.append("| Metric | Count |")
    summary_md.append("|--------|-------|")
    summary_md.append(f"| ✅ Passed Checks | {len(passed)} |")
    summary_md.append(f"| ⚠️ Warnings | {len(warnings)} |")
    summary_md.append(f"| 💡 Hints | {len(hints)} |")
    summary_md.append(f"| ❌ Errors | {len(errors)} |\n")

    if errors:
        summary_md.append("### ❌ Critical Errors")
        summary_md.append("```text")
        for e in errors:
            summary_md.append(e)
        summary_md.append("```\n")

    if warnings:
        summary_md.append("### ⚠️ Warnings")
        summary_md.append("<details><summary>Click to view warnings</summary>\n")
        summary_md.append("```text")
        for w in warnings:
            summary_md.append(w)
        summary_md.append("```\n")
        summary_md.append("</details>\n")

    if hints:
        summary_md.append("### 💡 Hints (advisory — safe, actionable)")
        summary_md.append("<details><summary>Click to view hints</summary>\n")
        summary_md.append("```text")
        for h in hints:
            summary_md.append(h)
        summary_md.append("```\n")
        summary_md.append("</details>\n")

    if passed:
        summary_md.append("### ✅ Successful Checks")
        summary_md.append("<details><summary>Click to view passed checks</summary>\n")
        for p in passed:
            summary_md.append(f"- {p.replace('PASS: ', '')}")
        summary_md.append("\n</details>\n")

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write("\n".join(summary_md) + "\n")
    else:
        print("\n".join(summary_md))

if __name__ == "__main__":
    generate_summary()
