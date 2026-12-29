#!/usr/bin/env python3
"""Validate SupremeAI's canonical configuration contract without reading secrets.

This is a PR-time structural gate. It deliberately does NOT assert that production
secrets exist (that belongs to deployment/vault validation). It checks that:
  * the canonical registry has unique names and aliases;
  * documented aliases resolve to a canonical key;
  * code/frontend references do not silently introduce new security-sensitive keys;
  * .env.example uses canonical names or documented aliases;
  * legacy aliases are visible as deprecation candidates.

Roadmap S2 (2026-12-29): legacy-alias warnings are now *usage-aware*. Alias
entries in `.env.example` are classified against `config/legacy_alias_policy.json`:
  * tracked alias WITH live code references  → ``::notice::`` (explained, not noise);
  * tracked alias WITHOUT live references    → ``::warning::`` (retire it now);
  * untracked alias                          → ``::warning::`` (cannot sneak in).

No secret values are printed or loaded.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_classification_locator import config_dir, repo_root

ROOT = Path(__file__).resolve().parents[2]
# Shared locator: see ops/ci/config_classification_locator.py (the guard
# infrastructure moved to core/ during the monorepo flattening).
CONFIG_DIR = config_dir()
CLASSIFICATION = CONFIG_DIR / "config_classification.py"
ENV_EXAMPLE = ROOT / ".env.example"

ENV_PATTERNS = (
    re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"),
    re.compile(r"os\.environ\.get\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"),
    re.compile(r"os\.environ\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]"),
    re.compile(r"process\.env\.([A-Z][A-Z0-9_]*)"),
    re.compile(r"import\.meta\.env\.([A-Z][A-Z0-9_]*)"),
)
SECRETISH = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PRIVATE|CREDENTIAL|AUTH)", re.IGNORECASE)
# বাংলা (roadmap S2, 2026-12-29): legacy alias গভর্নেন্স লেজার — tracking ledger।
ALIAS_POLICY = ROOT / "config" / "legacy_alias_policy.json"
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "dist-admin",
    "dist-user",
    "build",
    ".pytest_cache",
    ".kilo",
    "scratch",
    ".gemini",
    ".agents",
    "htmlcov",
    ".playwright-mcp",
    ".github",
    "tests",
    "qa",
}
SKIP_FILES = {"secrets_registry.yaml", ".env", ".env.example"}
SOURCE_EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".yml", ".yaml"}


def load_registry():
    """Load the metadata-only registry safely as a real Python module.

    ``dataclasses`` expects the class's module to be present in ``sys.modules``
    while the module is executed. ``module_from_spec`` does not register it
    automatically, so explicitly register it before ``exec_module`` and remove it
    again if execution fails.
    """
    import importlib.util

    module_name = "supremeai_config_classification"
    # The metadata table lives in core/config_specs_data.py since the split, so
    # config_classification.py does `from apps.core.configuration.config_specs_data import ...`.
    # Loading the file by path alone does not make `core` importable -- put the
    # repo root on sys.path first, or the load fails with
    # "ModuleNotFoundError: No module named 'core'".
    # #2199: the module now lives in core/configuration/, so `parent.parent` is
    # no longer the repo root — ask the locator instead of guessing depth.
    _root = str(repo_root())
    if _root not in sys.path:
        sys.path.insert(0, _root)
    spec = importlib.util.spec_from_file_location(module_name, CLASSIFICATION)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {CLASSIFICATION}")

    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous
        raise

    return module.BY_NAME, module.ALIAS_TO_CANONICAL


def scan_code() -> set[str]:
    import os

    found: set[str] = set()
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for file in files:
            if file in SKIP_FILES:
                continue
            ext = os.path.splitext(file)[1].lower()
            if ext not in SOURCE_EXTS:
                continue
            filepath = os.path.join(root, file)
            try:
                with open(filepath, "r", encoding="utf-8", errors="ignore") as handle:
                    text = handle.read()
            except OSError:
                continue
            for pattern in ENV_PATTERNS:
                found.update(pattern.findall(text))
    return found


def env_example_names() -> set[str]:
    if not ENV_EXAMPLE.exists():
        return set()
    names: set[str] = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name = stripped.split("=", 1)[0].strip()
        if re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            names.add(name)
    return names


def load_alias_policy() -> dict:
    """বাংলা: S2 লেজার লোড — না থাকলে খালি dict (পুরনো আচরণ: সবই warning)।
    ভাঙা JSON হলে fail-closed নয় — structural gate এটার জন্য দাঁড়ায় না; স্পষ্ট
    নোটিশ দিয়ে খালি লেজার ধরা হয়, যাতে লেজার-ভাঙা কমিট অন্য গার্ডে ধরা পড়ে।"""
    if not ALIAS_POLICY.exists():
        return {}
    try:
        data = json.loads(ALIAS_POLICY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"::notice::legacy alias policy unreadable ({exc}) — treating as empty", flush=True)
        return {}
    return data.get("aliases") or {}


def main() -> int:
    by_name, aliases = load_registry()
    all_names = set(by_name) | set(aliases)
    failures: list[str] = []
    warnings: list[str] = []

    for alias, canonical in sorted(aliases.items()):
        if canonical not in by_name:
            failures.append(f"alias {alias} points to missing canonical key {canonical}")
        if alias in by_name and alias != canonical:
            failures.append(f"alias {alias} is also declared as a canonical key")

    used = scan_code()
    unknown_sensitive = sorted(k for k in used if k not in all_names and SECRETISH.search(k))
    for key in unknown_sensitive:
        warnings.append(f"code uses security-sensitive env key not yet classified: {key}")

    documented = env_example_names()
    # #2566 / #2596 E1: provider keys are server-side oil — intentionally absent
    # from the operator template (generate_env_example filters them); do not warn.
    from provider_key_inventory import is_provider_key
    for key in sorted(by_name):
        if is_provider_key(key):
            continue
        aliases_for_key = next((s.aliases for s in by_name.values() if s.name == key), ())
        if key not in documented and not any(alias in documented for alias in aliases_for_key):
            warnings.append(f"canonical key is absent from .env.example: {key}")

    tracked = load_alias_policy()
    tracked_notices: list[str] = []
    deprecated_hidden = 0
    for alias, canonical in sorted(aliases.items()):
        entry = tracked.get(alias)
        if alias in documented:
            if entry and entry.get("status") == "tracked_active_legacy" and alias in used:
                refs = entry.get("code_files_referencing_snapshot")
                tracked_notices.append(
                    f"tracked active legacy alias: {alias} -> {canonical} "
                    f"(live code references present; snapshot {refs} files; retirement: "
                    f"{entry.get('retirement_trigger', 'zero live refs')})"
                )
            elif entry and alias not in used:
                warnings.append(
                    f"tracked legacy alias has NO live code references — retire now: {alias} -> {canonical}"
                )
            elif entry:
                warnings.append(
                    f"tracked legacy alias status not eligible for tracking "
                    f"(status={entry.get('status')!r}): {alias} -> {canonical}"
                )
            else:
                warnings.append(
                    f"legacy alias present in .env.example and UNTRACKED in "
                    f"config/legacy_alias_policy.json: {alias} -> {canonical}"
                )
        elif entry and entry.get("status") == "deprecated_pending_removal":
            # বাংলা (roadmap S2): controlled deprecation — template থেকে সরানো হয়েছে,
            # কিন্তু runtime alias resolution (ALIAS_TO_CANONICAL) বজায় আছে, তাই
            # পুরনো ডিপ্লয়মেন্ট ভাঙে না। প্রতি রানে স্পষ্ট নোটিশ — নীরব নয়।
            deprecated_hidden += 1
            tracked_notices.append(
                f"deprecated alias hidden from .env.example, runtime resolution retained: {alias} -> {canonical}"
            )

    print("=== SupremeAI Canonical Configuration Registry ===")
    print(f"canonical keys: {len(by_name)}")
    print(f"aliases: {len(aliases)}")
    print(f"code env references: {len(used)}")
    print(f"security-sensitive unclassified references: {len(unknown_sensitive)}")
    print(f"tracked active legacy aliases: {len(tracked_notices) - deprecated_hidden}")
    print(f"deprecated aliases hidden from template: {deprecated_hidden}")

    for notice in tracked_notices:
        print(f"::notice::{notice}")
    for warning in warnings:
        print(f"::warning::{warning}")
    for failure in failures:
        print(f"::error::{failure}")

    if failures:
        print("[FAIL] canonical configuration registry integrity is broken")
        return 1

    print("[PASS] canonical registry is structurally valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
