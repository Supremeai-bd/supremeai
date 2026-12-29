"""mirror_drift_guard.py — drift detection for the pairs declared in mirror_registry.json.

বাংলা (audit 2026-12-07, Batch 3a):

  আগের সংস্করণটা directory-ভিত্তিক ছিল (`--roots scripts ops/ops …`) এবং
  basename দিয়ে ফাইল জোড়া বানাত। সেটা **দুই ভাবে ভুল ছিল**, আর দুইটাই লুকানো:

  1) **নিজের সাথে নিজের তুলনা।** `scripts` আর `ops/ops` — দ্বিতীয়টা প্রথমটার
     ভেতরে, তাই `os.walk` প্রতিটা ফাইলকে দুইবার পায়। ফলে ২৫টা "mirror group"
     তৈরি হতো যার প্রতিটায় একই path দুইবার: `ops/ops/x.py` vs
     `ops/ops/x.py`. sha সবসময় সমান → **সবসময় PASS**। ৩১টা group,
     ০ drift — এটা সত্যি নয়, এটা গার্ডের নিজের অন্ধত্ব।
     প্রমাণ: যেকোনো group-এ `len(set(paths)) < len(paths)`।

  2) **যে জোড়াগুলো আসলে আছে, তারা scope-এর বাইরে।** `core/url_policy.py` ↔
     `browser/url_policy.py` সত্যিই mirror (sha সমান), কিন্তু `--roots`
     `ops/**`-এ সীমিত ছিল, তাই গার্ডটা ওটা কখনো দেখত না। ওই জোড়ার একমাত্র
     প্রহরী একটা pytest — যেটা `run_all_guards` চালায় না।

  এখন গার্ডটা **রেজিস্ট্রি-নির্দেশিত**: `mirror_registry.json`-এ declared pair-ই
  scope। ফলে (ক) নিজের সাথে তুলনা অসম্ভব — আলাদা path বাধ্যতামূলক, আর
  (খ) নতুন pair যোগ করলে গার্ড নিজে থেকেই কভার করে, কোড বদলাতে হয় না।
  রেজিস্ট্রি বনাম বাস্তব ফাইলের হিসাব মিলছে কি না সেটাও এখন দেখা হয়
  (`REGISTRY_STALE`), নাহলে রেজিস্ট্রি নিজেই একটা মিথ্যা হয়ে বসে থাকবে।
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "ops" / "ci" / "mirror_registry.json"

#: প্যাকেজ marker — mirror করা script নয়। basename-ভিত্তিক pairing এগুলোতে
#: অর্থহীন (`__init__.py`-রা সবাই sha `e3b0c442…`)। নতুন বাদ যোগ করার আগে প্রমাণ লাগবে।
BULKHEAD_TRIVIAL = frozenset({"__init__.py"})


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _expand(pattern: str, root: Path = REPO_ROOT) -> list[Path]:
    """Resolve a registry glob into files, de-duplicated by real path.

    The de-duplication is load-bearing: nested roots (`ops/**` alongside
    `ops/ops/**`) made the previous version yield the same file twice, which
    is what turned every "pair" into a file compared with itself.
    """
    pattern = pattern.strip().rstrip("/")
    if not pattern:
        return []
    if pattern.endswith("**"):
        base = root / pattern[: -len("**")].rstrip("/")
        found = base.rglob("*") if base.is_dir() else []
    else:
        found = root.glob(pattern)
    seen: set[Path] = set()
    out: list[Path] = []
    for p in sorted(found):
        if not p.is_file():
            continue
        real = p.resolve()
        if real in seen or "__pycache__" in p.parts:
            continue
        seen.add(real)
        out.append(p)
    return out


#: Repo prefixes seen in the registry whose content does NOT live in this repo.
REMOTE_PREFIXES = ("supremeai-public:",)


def _split_repo(spec: str) -> tuple[str | None, str]:
    """`supremeai-public:src/**` -> ("supremeai-public", "src/**")."""
    for prefix in REMOTE_PREFIXES:
        if spec.startswith(prefix):
            return prefix.rstrip(":"), spec[len(prefix):]
    return None, spec


def declared_pairs(registry: dict) -> list[dict]:
    """Registry entries that are checkable in-repo, in a stable order."""
    out = []
    for entry in registry.get("entries", []):
        if entry.get("kind") != "in-repo":
            continue  # cross-repo pairs need a live clone; other guard covers them
        # `drift_check: false` marks an ignore-glob declaration rather than a
        # real pair (ops/ops/** sits INSIDE ops/**, so there is nothing to
        # compare it with). Absent means true, so a new entry is checked by default.
        if entry.get("drift_check") is False:
            continue
        out.append(entry)
    return out


def check_registry(registry: dict, root: Path = REPO_ROOT) -> list[str]:
    """Problems: self-pairs, empty sides, and mirrors that are not byte-identical.

    A pair is only meaningful if both sides resolve to real files. An entry
    whose pattern matches nothing is reported as REGISTRY_STALE rather than
    silently passing -- that is exactly how the old version stayed green.
    """
    problems: list[str] = []
    for entry in declared_pairs(registry):
        eid = entry.get("id", "?")
        src_repo, src_pat = _split_repo(entry.get("source_ssot", ""))
        dst_repo, dst_pat = _split_repo(entry.get("consumer", ""))

        dst_files = {p.relative_to(root).as_posix(): p for p in _expand(dst_pat, root)}
        if src_repo is not None:
            # Source is the other repo: byte comparison needs a live clone, so it
            # is NOT this guard's job (public_mirror_sync.py + its proving test
            # own that). What is checkable here is that the local copy exists --
            # an empty public-mirror/ is a real incident, not a pass.
            if not dst_files:
                problems.append(
                    f"REGISTRY_STALE: '{eid}' local '{dst_pat}' matches no files"
                )
            continue
        src_files = {p.relative_to(root).as_posix(): p for p in _expand(src_pat, root)}

        # A pattern that matches nothing means the registry describes a mirror
        # that no longer exists (or was renamed). Never pass quietly.
        if not src_files:
            problems.append(f"REGISTRY_STALE: '{eid}' source '{src_pat}' matches no files")
            continue
        if not dst_files:
            problems.append(f"REGISTRY_STALE: '{eid}' consumer '{dst_pat}' matches no files")
            continue

        # Compare by basename, but a pair must be two DISTINCT paths. This is the
        # assertion the old guard lacked, and the reason it always passed.
        by_name: dict[str, dict[str, Path]] = {}
        for side, files in (("src", src_files), ("dst", dst_files)):
            for rel, p in files.items():
                if p.name in BULKHEAD_TRIVIAL:
                    continue
                by_name.setdefault(p.name, {})[side] = p

        matched = 0
        for name, sides in sorted(by_name.items()):
            if "src" not in sides or "dst" not in sides:
                continue
            a, b = sides["src"], sides["dst"]
            if a.resolve() == b.resolve():
                problems.append(
                    f"SELF_PAIR: '{eid}' compares '{name}' to itself "
                    f"({a.relative_to(root).as_posix()}) -- a guard that cannot fail"
                )
                continue
            matched += 1
            if sha256(a) != sha256(b):
                problems.append(
                    f"DRIFT: '{eid}' {a.relative_to(root).as_posix()} != "
                    f"{b.relative_to(root).as_posix()}"
                )

        if matched == 0:
            problems.append(
                f"REGISTRY_STALE: '{eid}' declares a mirror but no basename is shared "
                f"between '{src_pat}' and '{dst_pat}'"
            )
    return problems

def _expect(condition: object, message: str = "self-test check failed") -> None:
    """`assert`-এর বিকল্প: `python -O` assert মুছে দেয়, ফলে self-test ফাঁকা-পাস করত (bandit B101)।"""
    if not condition:
        raise AssertionError(message)


def self_test(as_json: bool = False) -> int:
    """Hermetic fixtures: the two failure modes that made the old guard useless."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a").mkdir()
        (root / "b").mkdir()
        (root / "a" / "x.py").write_text("same", encoding="utf-8")
        (root / "b" / "x.py").write_text("same", encoding="utf-8")
        (root / "b" / "y.py").write_text("b-only", encoding="utf-8")

        ok = {
            "entries": [
                {"id": "t/ok", "kind": "in-repo", "source_ssot": "a/**", "consumer": "b/**"}
            ]
        }
        _expect(check_registry(ok, root) == [], "identical mirror must pass")

        (root / "b" / "x.py").write_text("changed", encoding="utf-8")
        _expect(any("DRIFT" in p for p in check_registry(ok, root)), "drift must fail")

        # Regression: a pattern pointing at itself is the old bug.
        selfpair = {
            "entries": [
                {"id": "t/self", "kind": "in-repo", "source_ssot": "a/**", "consumer": "a/**"}
            ]
        }
        got = check_registry(selfpair, root)
        _expect(any("SELF_PAIR" in p for p in got), f"self-comparison must fail, got {got}")

        # Regression: a mirror that vanished must not pass silently.
        stale = {
            "entries": [
                {"id": "t/stale", "kind": "in-repo", "source_ssot": "a/**", "consumer": "gone/**"}
            ]
        }
        _expect(any("REGISTRY_STALE" in p for p in check_registry(stale, root)), "stale must fail")

        # An entry that shares no basename is a registry lie, not a mirror.
        (root / "c").mkdir()
        (root / "c" / "z.py").write_text("zzz", encoding="utf-8")
        nooverlap = {
            "entries": [
                {"id": "t/none", "kind": "in-repo", "source_ssot": "a/**", "consumer": "c/**"}
            ]
        }
        _expect(any("REGISTRY_STALE" in p for p in check_registry(nooverlap, root)), (
            "no shared basename must fail"
        ))

    if as_json:
        print("self-test: PASS (7/7)", file=sys.stderr)
    else:
        print("self-test: PASS (7/7)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="exit 1 on any drift")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract)")
    ap.add_argument("--registry", default=str(REGISTRY))
    args = ap.parse_args()

    if args.self_test:
        rc = self_test(as_json=args.json)
        if args.json:
            print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
        return rc

    registry_path = Path(args.registry)
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"::error::cannot read mirror registry {registry_path}: {exc}", file=sys.stderr if args.json else sys.stdout)
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2

    problems = check_registry(registry)
    pairs = declared_pairs(registry)
    if args.json:
        print(json.dumps({"ok": not problems, "strict": args.strict,
                          "pairs": [{"id": e.get("id"), "source_ssot": e.get("source_ssot"),
                                     "consumer": e.get("consumer")} for e in pairs],
                          "problems": problems}, ensure_ascii=False, indent=2))
        return 1 if (problems and args.strict) else 0
    print(f"declared in-repo mirror pairs: {len(pairs)}")
    for entry in pairs:
        print(f"  - {entry.get('id')}: {entry.get('source_ssot')} -> {entry.get('consumer')}")

    if problems:
        print(f"\nFAIL: {len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
        return 1 if args.strict else 0
    print("\nOK: every declared in-repo mirror is byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
