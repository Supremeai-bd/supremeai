#!/usr/bin/env python3
"""sync_versions.py — ভার্সন-এক-উৎস (SSOT) গেট (Q2 quick-win)।

রিপোর্ট-ফাইন্ডিং: তিনটি পরস্পরবিরোধী সত্য-উৎস —
  root ``VERSION`` (2.0.0, API public health এখান থেকে পড়ে — status_publication.resolve_version),
  ``public-mirror/*`` + tauri + vscode (2.5.19), এবং
  ``infra/edge-gateway/wrangler.toml`` SUPREMEAI_APP_VERSION (2.5.4)।

চুক্তি (AGENTS.md সম্মত):
  - SSOT = রিপো-রুটের ``VERSION``।
  - private-repo surface (fixable) ড্রিফট = হার্ড ফেইল; ``--fix`` লিখে দেয়।
  - public-mirror surface = check-only (byte-exact মিরর, হাতে এডিট নিষিদ্ধ —
    ফিক্স হবে supremeai-public-এ, তারপর sync)। এরা ``mirror_drift`` রিপোর্টে থাকে;
    ``--strict-mirror`` দিলে exit 1, নইলে লাউড রিপোর্ট (exit 0)।

ব্যবহার::
    python ops/ci/sync_versions.py --check            # CI গেট (exit 1 = private drift)
    python ops/ci/sync_versions.py --fix              # fixable surface-গুলো SSOT-এ align
    python ops/ci/sync_versions.py --report           # JSON প্রতিবেদন (stdout)
    python ops/ci/sync_versions.py --self-test        # hermetic unittest

stdlib-only, import-safe (probe/CLI পথ কখনো ভাঙবে না — status_publication চুক্তি)।
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# ---- Surface registry -------------------------------------------------------
# kind: "fixable" (private repo — --fix লিখতে পারে) | "mirror" (check-only)
# read(path, ssot) -> (current_version or None, rewrite(text, ssot) -> new_text)


def _wrangler_surface(path: Path):
    """infra/edge-gateway/wrangler.toml — SUPREMEAI_APP_VERSION = "x.y.z"."""
    pat = re.compile(r'(SUPREMEAI_APP_VERSION\s*=\s*")([^"]+)(")')

    def read(text: str):
        m = pat.search(text)
        return (m.group(2) if m else None), (lambda t, v: pat.sub(lambda mm: mm.group(1) + v + mm.group(3), t, count=1))

    return read


def _fallback_surface(path: Path):
    """apps/gateway/service/status_publication.py — _FALLBACK_VERSION = "x.y.z"."""
    pat = re.compile(r'(_FALLBACK_VERSION\s*=\s*")([^"]+)(")')

    def read(text: str):
        m = pat.search(text)
        return (m.group(2) if m else None), (lambda t, v: pat.sub(lambda mm: mm.group(1) + v + mm.group(3), t, count=1))

    return read


def _json_field_surface(field: str):
    """version.json ধাঁচের ফাইল — top-level "version" (এবং releaseTag mirror করে)।"""

    def impl(path: Path):
        def read(text: str):
            try:
                data = json.loads(text)
            except ValueError:
                return None, (lambda t, v: t)
            return data.get(field), (lambda t, v: _rewrite_json_version(t, v))

        return read

    return impl


def _rewrite_json_version(text: str, version: str) -> str:
    """JSON-এ "version" (এবং থাকলে "releaseTag": "v<version>") প্রতিস্থাপন —
    ফরম্যাট/কি-অর্ডার সংরক্ষণে regex-পথ (json.dumps নয়)।"""
    text = re.sub(r'("version"\s*:\s*")[^"]+(")', lambda m: m.group(1) + version + m.group(2), text, count=1)
    text = re.sub(r'("releaseTag"\s*:\s*")v[^"]+(")', lambda m: m.group(1) + "v" + version + m.group(2), text, count=1)
    return text


def _toml_field_surface(path: Path):
    """tauri.conf.json-এর মতো JSON, আর Cargo.toml-এ `version = "x.y.z"`।"""
    pat = re.compile(r'(^\s*version\s*=\s*")([^"]+)(")', re.MULTILINE)

    def read(text: str):
        m = pat.search(text)
        return (m.group(2) if m else None), (lambda t, v: pat.sub(lambda mm: mm.group(1) + v + mm.group(3), t, count=1))

    return read


SURFACES = [
    # ---- fixable (private repo) ----
    {"kind": "fixable", "path": "infra/edge-gateway/wrangler.toml", "impl": _wrangler_surface, "name": "edge-gateway SUPREMEAI_APP_VERSION"},
    {"kind": "fixable", "path": "apps/gateway/service/status_publication.py", "impl": _fallback_surface, "name": "gateway _FALLBACK_VERSION"},
    # ---- mirror (check-only; হাতে এডিট নিষিদ্ধ) ----
    {"kind": "mirror", "path": "public-mirror/version.json", "impl": _json_field_surface("version"), "name": "mirror version.json"},
    {"kind": "mirror", "path": "public-mirror/public/version.json", "impl": _json_field_surface("version"), "name": "mirror public/version.json"},
    {"kind": "mirror", "path": "public-mirror/src-tauri/tauri.conf.json", "impl": _json_field_surface("version"), "name": "mirror tauri.conf.json"},
    {"kind": "mirror", "path": "public-mirror/src-tauri/Cargo.toml", "impl": _toml_field_surface, "name": "mirror Cargo.toml"},
    {"kind": "mirror", "path": "public-mirror/packages/vscode-extension/package.json", "impl": _json_field_surface("version"), "name": "mirror vscode-extension package.json"},
    {"kind": "mirror", "path": "public-mirror/package.json", "impl": _json_field_surface("version"), "name": "mirror package.json"},
]

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def read_ssot(repo: Path = REPO) -> str:
    """root VERSION ফাইল — একমাত্র সত্য-উৎস। অনুপস্থিত/অবৈধ হলে ত্রুটি (fail-closed)।"""
    text = (repo / "VERSION").read_text(encoding="utf-8").strip()
    if not _VERSION_RE.match(text):
        raise ValueError(f"root VERSION অবৈধ: {text!r} (semver x.y.z আশা করা হয়েছিল)")
    return text


def survey(repo: Path = REPO, ssot: str | None = None) -> dict:
    """সব surface পড়ে ড্রিফট-প্রতিবেদন দেয় (কোনো লেখা নয়)।"""
    if ssot is None:
        ssot = read_ssot(repo)
    fixable_drift, mirror_drift, unreadable = [], [], []
    for s in SURFACES:
        p = repo / s["path"]
        if not p.exists():
            unreadable.append({"surface": s["name"], "path": s["path"], "reason": "missing"})
            continue
        current, _rewrite = s["impl"](p)(p.read_text(encoding="utf-8"))
        if current is None:
            unreadable.append({"surface": s["name"], "path": s["path"], "reason": "version field not found"})
        elif current != ssot:
            row = {"surface": s["name"], "path": s["path"], "current": current, "ssot": ssot}
            (fixable_drift if s["kind"] == "fixable" else mirror_drift).append(row)
    return {
        "ssot": ssot,
        "ok": not fixable_drift and not unreadable,
        "fixable_drift": fixable_drift,
        "mirror_drift": mirror_drift,
        "unreadable": unreadable,
    }


def apply_fix(repo: Path = REPO, ssot: str | None = None) -> list:
    """শুধু fixable surface-গুলো SSOT-এ align করে; mirror কখনো লেখে না।"""
    if ssot is None:
        ssot = read_ssot(repo)
    changed = []
    for s in SURFACES:
        if s["kind"] != "fixable":
            continue
        p = repo / s["path"]
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        current, rewrite = s["impl"](p)(text)
        if current is not None and current != ssot:
            p.write_text(rewrite(text, ssot), encoding="utf-8")
            changed.append({"surface": s["name"], "path": s["path"], "from": current, "to": ssot})
    return changed


# ---- CLI -------------------------------------------------------------------

def main(argv=None, repo: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description="ভার্সন-SSOT গেট: root VERSION ↔ সব surface (Q2)")
    ap.add_argument("--check", action="store_true", help="ড্রিফট পরীক্ষা (private drift = exit 1)")
    ap.add_argument("--fix", action="store_true", help="fixable surface লিখে SSOT-এ align (mirror নয়)")
    ap.add_argument("--report", action="store_true", help="JSON প্রতিবেদন stdout-এ")
    ap.add_argument("--strict-mirror", action="store_true", help="mirror drift-কেও exit 1 করা (CI opt-in)")
    ap.add_argument("--self-test", action="store_true", help="hermetic self-tests")
    args = ap.parse_args(argv)

    if args.self_test:
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromTestCase(TestSyncVersions)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if args.fix:
        changed = apply_fix(repo or REPO)
        for c in changed:
            print(f"[fix] {c['path']}: {c['from']} -> {c['to']}")
        if not changed:
            print("[fix] ইতিমধ্যে aligned — কিছু লেখা হয়নি")
    rep = survey(repo or REPO)
    if args.report or not (args.check or args.fix):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    if rep["fixable_drift"] or rep["unreadable"]:
        for row in rep["fixable_drift"] + rep["unreadable"]:
            print(f"[drift] {row.get('surface', '?')}: {row}", file=sys.stderr)
        return 1
    if args.strict_mirror and rep["mirror_drift"]:
        for row in rep["mirror_drift"]:
            print(f"[mirror-drift] {row['surface']}: {row['current']} != {row['ssot']}", file=sys.stderr)
        return 1
    if rep["mirror_drift"]:
        for row in rep["mirror_drift"]:
            print(f"[mirror-drift, upstream] {row['surface']}: {row['current']} != {row['ssot']} "
                  f"(ফিক্স supremeai-public-এ, তারপর sync — মিরর হাতে এডিট নিষিদ্ধ)", file=sys.stderr)
    if args.check:
        print(f"sync_versions: PASS — root VERSION {rep['ssot']} ↔ সব fixable surface aligned")
    return 0


# ---- Self-tests (hermetic, tmp-path fixture repo) --------------------------

class TestSyncVersions(unittest.TestCase):
    """hermetic self-tests — ফিক্সচার রিপো tmpdir-এ; নেটওয়ার্ক/মূল রিপো নেই।"""

    def _fixture_repo(self, root: Path, version: str, wrangler: str, fallback: str,
                      mirror: str = "2.5.19") -> Path:
        (root / "VERSION").write_text(version + "\n", encoding="utf-8")
        eg = root / "infra" / "edge-gateway"
        eg.mkdir(parents=True)
        (eg / "wrangler.toml").write_text(
            f'name = "edge-gateway"\nSUPREMEAI_APP_VERSION = "{wrangler}"\n', encoding="utf-8")
        gw = root / "apps" / "gateway" / "service"
        gw.mkdir(parents=True)
        (gw / "status_publication.py").write_text(
            f'_FALLBACK_VERSION = "{fallback}"\n', encoding="utf-8")
        mj = root / "public-mirror"
        (mj / "public").mkdir(parents=True)
        (mj / "src-tauri").mkdir(parents=True)
        (mj / "packages" / "vscode-extension").mkdir(parents=True)
        (mj / "version.json").write_text(
            json.dumps({"version": mirror, "tag": "latest", "releaseTag": f"v{mirror}"}), encoding="utf-8")
        (mj / "public" / "version.json").write_text(
            json.dumps({"version": mirror, "tag": "latest", "releaseTag": f"v{mirror}"}), encoding="utf-8")
        (mj / "src-tauri" / "tauri.conf.json").write_text(
            json.dumps({"identifier": "com.test", "version": mirror}), encoding="utf-8")
        (mj / "src-tauri" / "Cargo.toml").write_text(
            f'[package]\nname = "app"\nversion = "{mirror}"\n', encoding="utf-8")
        (mj / "packages" / "vscode-extension" / "package.json").write_text(
            json.dumps({"name": "vscode-extension", "version": mirror}), encoding="utf-8")
        (mj / "package.json").write_text(
            json.dumps({"name": "studio", "version": mirror}), encoding="utf-8")
        return root

    def test_ssot_read_and_validate(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture_repo(root, "2.5.19", "2.5.19", "2.5.19")
            self.assertEqual(read_ssot(root), "2.5.19")
            (root / "VERSION").write_text("garbage", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_ssot(root)

    def test_survey_detects_fixable_and_mirror_drift(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture_repo(root, "2.5.19", "2.5.4", "2.0.0", mirror="2.5.19")
            rep = survey(root)
            self.assertFalse(rep["ok"])
            self.assertEqual({d["path"] for d in rep["fixable_drift"]},
                             {"infra/edge-gateway/wrangler.toml", "apps/gateway/service/status_publication.py"})
            self.assertEqual(rep["mirror_drift"], [])

    def test_apply_fix_touches_only_fixable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture_repo(root, "2.5.19", "2.5.4", "2.0.0", mirror="2.5.0")
            changed = apply_fix(root)
            self.assertEqual(len(changed), 2)
            rep = survey(root)
            self.assertTrue(rep["ok"])  # fixable সব aligned
            self.assertEqual(len(rep["mirror_drift"]), 6)  # সব mirror অতিরিক্ত অক্ষত (check-only)
            self.assertTrue(all(d["current"] == "2.5.0" for d in rep["mirror_drift"]))

    def test_missing_version_field_is_unreadable_fail_closed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture_repo(root, "2.5.19", "2.5.19", "2.5.19")
            eg = root / "infra" / "edge-gateway"
            (eg / "wrangler.toml").write_text("name = \"edge-gateway\"\n", encoding="utf-8")
            rep = survey(root)
            self.assertFalse(rep["ok"])
            self.assertTrue(any(u["reason"] == "version field not found" for u in rep["unreadable"]))

    def test_release_tag_follows_version_in_json_rewrite(self):
        text = json.dumps({"version": "1.0.0", "tag": "latest", "releaseTag": "v1.0.0"})
        out = _rewrite_json_version(text, "2.5.19")
        data = json.loads(out)
        self.assertEqual(data["version"], "2.5.19")
        self.assertEqual(data["releaseTag"], "v2.5.19")
        self.assertEqual(data["tag"], "latest")

    def test_cli_exit_codes_on_fixture_repo(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # ড্রিফট অবস্থায় exit 1 (private drift = hard fail)
            self._fixture_repo(root, "2.5.19", "2.5.4", "2.0.0")
            self.assertEqual(main(["--check"], repo=root), 1)
            # --fix এর পরে exit 0, এবং mirror drift কেবল লাউড রিপোর্ট (exit 0)
            self.assertEqual(main(["--fix"], repo=root), 0)
            self.assertEqual(main(["--check"], repo=root), 0)
            # --strict-mirror: mirror drift থাকলে exit 1
            (root / "public-mirror" / "version.json").write_text(
                json.dumps({"version": "2.5.0", "tag": "latest", "releaseTag": "v2.5.0"}), encoding="utf-8")
            self.assertEqual(main(["--check"], repo=root), 0)
            self.assertEqual(main(["--check", "--strict-mirror"], repo=root), 1)


if __name__ == "__main__":
    raise SystemExit(main())

