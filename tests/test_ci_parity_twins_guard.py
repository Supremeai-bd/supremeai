"""tests/test_ci_parity_twins_guard.py — প্রাইভেট CI parity-twin guard (#2226 A3).

১) লাইভ রিপোতে guard পাস করছে কিনা (sidecar sync)।
২) exact-twin drift ও directional sidecar drift ধরা পড়ছে কিনা (tmp fixture)।
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "scripts" / "ci" / "verify_ci_parity_twins.py"
MANIFEST = REPO / "public-mirror" / "packages" / "contracts" / "ci-parity-twins.json"
SIDECAR = REPO / "config" / "ci" / "ci-parity-twins.private.json"


def _load_guard():
    spec = importlib.util.spec_from_file_location("_ci_twin_guard", GUARD)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_live_repo_passes() -> None:
    mod = _load_guard()
    errors = mod.verify()
    assert errors == [], errors


def test_exact_twin_drift_detected() -> None:
    mod = _load_guard()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        # একটি exact-twin ফাইল কপি করে বানানো ড্রিফ্ট
        for entry in manifest["twins"]:
            if entry["mode"] == "exact-twin":
                target = root / entry["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(REPO / entry["path"], target)
                target.write_text(
                    target.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8"
                )
                break
        else:
            raise AssertionError("manifest-এ কোনো exact-twin নেই")
        errors = mod.verify(manifest_path=MANIFEST, sidecar_path=SIDECAR, root=root)
        assert any("exact-twin drift" in e for e in errors), errors


def test_directional_drift_detected() -> None:
    mod = _load_guard()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        # সব twin ফাইল কপি; একটি directional ফাইলে পরিবর্তন + sidecar-এ পুরনো digest
        for entry in manifest["twins"]:
            src = REPO / entry["path"]
            dst = root / entry["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dst)
            if entry["mode"] == "directional-twin" and "apply_cross_repo_patch" in entry["path"]:
                dst.write_text(
                    dst.read_text(encoding="utf-8") + "\n# unintended drift\n",
                    encoding="utf-8",
                )
        errors = mod.verify(manifest_path=MANIFEST, sidecar_path=SIDECAR, root=root)
        assert any("directional-twin private drift" in e for e in errors), errors
