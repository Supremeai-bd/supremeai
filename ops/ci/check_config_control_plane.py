#!/usr/bin/env python3
"""Fail only on structural violations of the canonical configuration contract."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from apps.core.configuration.config_control_plane import ALIAS_TO_CANONICAL, BY_NAME

PATTERNS = (
    re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"),
    re.compile(r"os\.environ\.get\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"),
    re.compile(r"os\.environ\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]"),
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]*)"),
    re.compile(r"import\.meta\.env\.([A-Z][A-Z0-9_]*)"),
)
SENSITIVE = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PRIVATE|CREDENTIAL|AUTH)", re.IGNORECASE)
# বাংলা: public-mirror/ = supremeai-public-এর মিরর — তার ENV চুক্তি পাবলিক রিপোর নিজস্ব গার্ডে যাচাই হয়।
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".pytest_cache", "public-mirror"}
EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".yml", ".yaml"}


# বাংলা মন্তব্য: Windows ও লিনাক্সে ডিরেক্টরি প্রুনিং সহ দ্রুত ফাইল ট্রাভার্সাল (os.walk)
def scan() -> set[str]:
    import os
    found: set[str] = set()
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        for f in files:
            if f in {".env", ".env.example", "secrets_registry.yaml"}:
                continue
            p = Path(root) / f
            if p.suffix.lower() not in EXTS:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pattern in PATTERNS:
                found.update(pattern.findall(text))
    return found


# ── Scattered endpoint-env ratchet (2026-12-07 audit backlog, ex-hardcode_config_scanner rule) ──
# বাংলা মন্তব্য: canonical endpoint ENV (SUPABASE_URL ইত্যাদি) রানটাইম কোডে (core/, gateway/;
# টেস্ট বাদে) সরাসরি os.getenv দিয়ে পড়া নিষেধ — এক নিয়মে এক পাঠক। SUPABASE_URL শূন্যে নামানো
# হয়েছে (apps.core.utils.environment / apps.gateway.service.supabase_settings)। বাকিগুলোর ক্যাপ shrink-only:
# সংখ্যা বাড়লে FAIL; কমলে ক্যাপ কমাতে notice। নতুন পাঠ দরকার হলে canonical reader ব্যবহার করো।
ENDPOINT_ENV_CAPS: dict[str, int] = {
    "SUPABASE_URL": 0,
    "DATABASE_URL": 4,
    "BACKEND_URL": 5,
    "ADMIN_URL": 1,
    "FRONTEND_URL": 0,
    "APP_BASE_URL": 0,
}
ENDPOINT_RUNTIME_ROOTS = ("apps/core", "apps/gateway")
# canonical readers — the only files allowed to read these vars directly.
ENDPOINT_ENV_READERS = frozenset({
    "apps/core/config.py",
    "apps/core/configuration/config_fields.py",
    "apps/core/utils/environment.py",
    # Brain runs as an isolated flat-module image without apps.core.utils installed.
    "apps/core/services/brain/experience_store.py",
    "apps/gateway/service/supabase_settings.py",
})
_ENDPOINT_READ = re.compile(
    r"os\.(?:getenv|environ\.get)\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]|os\.environ\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]"
)
_TEST_PATH = re.compile(r"(^|/)(tests?|conftest\.py$)|(^|/)test_[^/]*\.py$|_test\.py$")


def scattered_endpoint_reads(root: Path = ROOT) -> dict[str, list[str]]:
    """``{VAR: ["path:line", ...]}`` for direct runtime reads of capped endpoint vars."""
    hits: dict[str, list[str]] = {var: [] for var in ENDPOINT_ENV_CAPS}
    for top in ENDPOINT_RUNTIME_ROOTS:
        for path in sorted((root / top).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel in ENDPOINT_ENV_READERS or _TEST_PATH.search(rel) or any(part in SKIP for part in path.parts):
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, 1):
                for match in _ENDPOINT_READ.finditer(line):
                    var = match.group(1) or match.group(2)
                    if var in hits:
                        hits[var].append(f"{rel}:{lineno}")
    return hits


def endpoint_env_failures(hits: dict[str, list[str]]) -> list[str]:
    failures: list[str] = []
    for var, cap in ENDPOINT_ENV_CAPS.items():
        found = hits.get(var, [])
        if len(found) > cap:
            failures.append(
                f"scattered os.getenv('{var}') in runtime code: {len(found)} > cap {cap} "
                f"({', '.join(found[:6])}) — read it via the canonical reader "
                "(apps.core.utils.environment / apps.gateway.service.supabase_settings / apps.core.config)"
            )
        elif len(found) < cap:
            print(f"::notice::{var} scattered reads {len(found)} < cap {cap} — lower ENDPOINT_ENV_CAPS (shrink-only)")
    return failures


def main() -> int:
    failures = []
    failures.extend(endpoint_env_failures(scattered_endpoint_reads()))
    for alias, canonical in ALIAS_TO_CANONICAL.items():
        if canonical not in BY_NAME:
            failures.append(f"alias {alias} -> missing canonical {canonical}")
        if alias in BY_NAME and alias != canonical:
            failures.append(f"alias {alias} is duplicated as canonical")

    used = scan()
    unknown_sensitive = sorted(k for k in used if k not in BY_NAME and k not in ALIAS_TO_CANONICAL and SENSITIVE.search(k))
    if unknown_sensitive:
        failures.extend(f"unclassified security-sensitive ENV reference: {k}" for k in unknown_sensitive)

    print(f"canonical keys: {len(BY_NAME)}")
    print(f"aliases: {len(ALIAS_TO_CANONICAL)}")
    print(f"scanned env references: {len(used)}")
    if failures:
        for failure in failures:
            print(f"::error::{failure}")
        print("FAIL: configuration control-plane contract violated")
        return 1
    print("PASS: configuration control-plane contract is valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
