#!/usr/bin/env python3
"""
webhook_signature_checker.py
============================
Audit tool to detect unverified Webhook endpoints across the backend (Trap #86).
Scans for:
1. Endpoints receiving webhooks (@router.post("/webhook"), etc.)
2. Verifies each webhook route either:
   - Invokes signature verification (hmac, verify_signature, X-Hub-Signature, etc.)
   - Uses an explicit authentication/authorization guard dependency
3. Warns or flags any unprotected public webhook receiver.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

# বাংলা মন্তব্য: শূন্য ফাইল স্ক্যানে মিথ্যা সবুজ সংকেত রোধে core/ ও gateway/ ডিরেক্টরি যাচাই করা হচ্ছে
from repo_paths import REPO_ROOT, resolve

SCAN_ROOTS = [p for p in (resolve("backend"), REPO_ROOT / "gateway") if p is not None and p.exists()]

SIGNATURE_INDICATORS = {
    "verify",
    "signature",
    "hmac",
    "x-hub-signature",
    "x-supabase-signature",
    "x-n8n-signature",
    "secret",
    "compare_digest",
}


def analyze_route_function(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, file_content: str, rel_path: str) -> list[str]:
    issues = []
    # Check decorators for webhook routes
    is_webhook_route = False
    route_path = ""
    for dec in fn_node.decorator_list:
        dec_str = ast.unparse(dec).lower()
        if "router.post" in dec_str or "app.post" in dec_str:
            if "webhook" in dec_str or "callback" in dec_str:
                is_webhook_route = True
                route_path = dec_str

    if not is_webhook_route:
        # Check function name
        if "webhook" in fn_node.name.lower() or "callback" in fn_node.name.lower():
            for dec in fn_node.decorator_list:
                dec_str = ast.unparse(dec).lower()
                if "router.post" in dec_str or "app.post" in dec_str:
                    is_webhook_route = True
                    route_path = dec_str

    if not is_webhook_route:
        return []

    # Exclude health endpoints on webhooks (e.g. GET /cdc/health)
    if "get(" in route_path.lower():
        return []

    # Inspect function body for signature check calls or docstring exclusions
    fn_body_str = ast.unparse(fn_node).lower()

    # Check if signature verification or security dependency is called
    has_signature_check = any(ind in fn_body_str for ind in SIGNATURE_INDICATORS)

    # Check dependencies in parameters
    for arg in fn_node.args.args:
        # e.g., verified: bool = Depends(...)
        pass
    for default in fn_node.args.defaults:
        def_str = ast.unparse(default).lower()
        if any(ind in def_str for ind in SIGNATURE_INDICATORS):
            has_signature_check = True

    if not has_signature_check:
        issues.append(
            f"Potential unverified webhook endpoint in {rel_path}:{fn_node.lineno} "
            f"(`def {fn_node.name}`) - route '{route_path}' lacks signature/HMAC verification!"
        )

    return issues


def scan_backend_webhooks() -> list[str]:
    all_issues = []
    py_files = [f for root in SCAN_ROOTS for f in root.rglob("*.py")]
    if not py_files:
        raise RuntimeError("Zero backend Python files discovered for webhook signature scan.")
    for py_file in py_files:
        if any(part.startswith(".") or part in ("tests", "venv", ".venv") for part in py_file.parts):
            continue

        try:
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            if "webhook" not in content.lower() and "callback" not in content.lower():
                continue

            tree = ast.parse(content, filename=str(py_file))
            rel_path = str(py_file.relative_to(REPO_ROOT))

            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    issues = analyze_route_function(node, content, rel_path)
                    all_issues.extend(issues)
        except Exception as e:
            all_issues.append(f"Error analyzing {py_file.relative_to(REPO_ROOT)}: {e}")

    return all_issues


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in raw
    dest = sys.stderr if as_json else sys.stdout
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print("Auditing Webhook HMAC/Signature Verification (Trap #86)...", file=dest)
    issues = scan_backend_webhooks()

    if issues:
        for issue in issues:
            print(f"[WARN] {issue}", file=dest)
        print(f"\nTotal potential webhook signature gaps detected: {len(issues)}", file=dest)
        # Non-blocking audit mode
        if as_json:
            print(json.dumps({"ok": False, "issues": issues, "count": len(issues)},
                             ensure_ascii=False, indent=2))
        return 0

    print("[PASS] All detected webhook endpoints implement HMAC signature verification.", file=dest)
    if as_json:
        print(json.dumps({"ok": True, "issues": [], "count": 0}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
