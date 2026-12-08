"""Critical-path classification helpers for mutation_testing.py (issue #1872)."""

from __future__ import annotations

import importlib.util
import logging
from fnmatch import fnmatch
from pathlib import Path

logger = logging.getLogger(__name__)
BILLING_GLOBS = ("*billing*", "*credit*", "*finops*", "*payment*", "*pricing*", "*topup*")


def load_critical_path_classes() -> dict[str, set[str]]:
    """tiny_brain_pr_guard থেকে GATE/SECRET শ্রেণি import।"""
    try:
        guard_path = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "tiny_brain_pr_guard.py"
        spec = importlib.util.spec_from_file_location("tiny_brain_pr_guard", guard_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return {
            "auth_security": set(mod.GATE_PATHS) | set(mod.GATE_LIST_PATHS) | set(mod.SECRET_PATHS) | set(mod.SECRET_PREFIXES),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"tiny_brain_pr_guard path classes unavailable ({exc!r}) — critical set empty")
        return {"auth_security": set()}


def classify_changed_paths(changed: set[str], classes: dict[str, set[str]]) -> dict[str, list[str]]:
    """changed ফাইলগুলোকে critical-path শ্রেণিতে বিন্যাস করে (auth_security, billing)।"""
    hits: dict[str, list[str]] = {}
    for path in sorted(changed):
        matched_classes: list[str] = []
        for entry in classes.get("auth_security", set()):
            if path == entry or path.startswith(entry):
                matched_classes.append("auth_security")
                break
        if any(fnmatch(path, pat) or fnmatch(Path(path).name, pat) for pat in BILLING_GLOBS):
            matched_classes.append("billing")
        for cls in matched_classes:
            hits.setdefault(cls, []).append(path)
    return hits
