"""P3: the duplicate guard's baseline scans are cached by base SHA + args + engine.

A cache must only ever save work — never change the verdict. So: a hit skips the
baseline scan *and* the baseline worktree, the gate still flags a genuinely new
clone, any change of input (SHA, kind, thresholds, ignore list, jscpd version,
guard code) is a different key, and a corrupt or mismatched entry is a miss.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "ops" / "ci"))

import detect_new_duplicates as dupes  # noqa: E402

# বাংলা: guard যে module object ব্যবহার করে ঠিক সেটিই (package import) — monkeypatch যেন একই জিনিসে লাগে
cache = dupes.baseline_cache

SHA = "a" * 40
PINNED = [dupes.JSCPD_NPX_SPEC]


def _args(**over):
    base = dict(min_lines=8, min_tokens=50, similarity=0.9, ignore="**/x/**")
    base.update(over)
    return argparse.Namespace(**base)


def _key(**over):
    params = dict(base_sha=SHA, kind="exact", args=_args(), jscpd=["npx", "--yes", *PINNED],
                  pinned_spec=dupes.JSCPD_NPX_SPEC, engine="e1")
    params.update(over)
    return cache.cache_key(**params)


def _clone(a="core/a.py", b="core/b.py", kind="exact"):
    return dupes.Clone(kind=kind, format="python", lines=12, tokens=80,
                       file_a=a, start_a=1, end_a=12, file_b=b, start_b=3, end_b=14)


@pytest.mark.parametrize("change", [
    {"base_sha": "b" * 40}, {"kind": "ast"}, {"args": _args(min_lines=9)}, {"args": _args(min_tokens=60)},
    {"args": _args(similarity=0.8)}, {"args": _args(ignore="**/y/**")}, {"engine": "e2"},
    {"jscpd": ["npx", "--yes", "jscpd@9.9.9"], "pinned_spec": "jscpd@9.9.9"},
])
def test_every_input_that_can_change_the_baseline_changes_the_key(change):
    assert _key() == _key()
    assert _key(**change) != _key()


def test_unpinned_local_jscpd_is_never_cached():
    # বাংলা: local jscpd-এর version অজানা — ভুল version-এর baseline পড়ার ঝুঁকি নয়
    assert _key(jscpd=["/usr/bin/jscpd"]) is None


def test_engine_fingerprint_tracks_the_guard_code(tmp_path):
    for name in ("detect_new_duplicates.py", "jscpd_baseline_cache.py"):
        (tmp_path / name).write_text("v1", encoding="utf-8")
    first = cache.engine_fingerprint(tmp_path)
    (tmp_path / "detect_new_duplicates.py").write_text("v2", encoding="utf-8")
    assert cache.engine_fingerprint(tmp_path) != first


def test_round_trip_and_every_kind_of_bad_entry_is_a_miss(tmp_path):
    key, clones = _key(), [asdict(_clone())]
    assert cache.load(tmp_path, "exact", key) is None
    cache.save(tmp_path, "exact", key, clones)
    assert cache.load(tmp_path, "exact", key) == clones
    assert cache.load(tmp_path, "ast", key) is None
    path = next(tmp_path.glob("baseline-exact-*.json"))
    good = json.loads(path.read_text(encoding="utf-8"))
    bad_entries = [
        "{not json", json.dumps({**good, "key": "x"}), json.dumps({**good, "schema": 0}),
        json.dumps({**good, "clones": {}}), json.dumps({**good, "clones": [{**clones[0], "kind": "ast"}]}),
        json.dumps({**good, "clones": [{**clones[0], "lines": "12"}]}),
        json.dumps({**good, "clones": [{k: v for k, v in clones[0].items() if k != "end_b"}]}),
    ]
    for raw in bad_entries:
        path.write_text(raw, encoding="utf-8")
        assert cache.load(tmp_path, "exact", key) is None, raw
    assert not list(tmp_path.glob(".baseline-*"))  # বাংলা: atomic write কোনো tmp ফেলে যায় না


def _wire(monkeypatch, tmp_path, current, *, cached=None, worktree_ok=True):
    """Run _run_repo_scope with a fake jscpd: returns (rc, scans, worktrees)."""
    scans: list[str] = []
    worktrees: list[str] = []
    monkeypatch.setattr(dupes, "_changed_files_against_base", lambda *a: {"core/a.py"})
    monkeypatch.setattr(dupes, "resolve_jscpd", lambda *a: ["npx", "--yes", *PINNED])
    warms: list[int] = []  # বাংলা: warm-up-এর মুহূর্তে কতগুলো scan হয়ে গেছে (০ হতে হবে)
    monkeypatch.setattr(dupes, "warm_npx_engine", lambda jscpd: warms.append(len(scans)))
    monkeypatch.setattr(cache, "resolve_commit", lambda ref, root: SHA)
    monkeypatch.setattr(dupes, "_isolated_clone_exists", lambda **kw: False)

    def add(*a):
        worktrees.append("add")
        if not worktree_ok:
            raise RuntimeError("worktree must not be needed on a full cache hit")
        return tmp_path / "base"

    monkeypatch.setattr(dupes, "_add_baseline_worktree", add)
    monkeypatch.setattr(dupes, "_remove_baseline_worktree", lambda *a: None)

    def scan(*, kind, report_name, **kw):
        scans.append(report_name)
        return [] if report_name.endswith("-baseline") else [c for c in current if c.kind == kind]

    monkeypatch.setattr(dupes, "scan_clones", scan)
    cache_dir = tmp_path / "cache"
    argv = ["--base-ref", "origin/main", "--max-new", "0", "--baseline-cache-dir", str(cache_dir)]
    if cached is not None:
        args = dupes.parse_args(argv)
        engine = cache.engine_fingerprint()
        for kind in ("exact", "ast"):
            key = cache.cache_key(base_sha=SHA, kind=kind, args=args, jscpd=["npx", "--yes", *PINNED],
                                  pinned_spec=dupes.JSCPD_NPX_SPEC, engine=engine)
            cache.save(cache_dir, kind, key, [asdict(c) for c in cached if c.kind == kind])
    rc = dupes._run_repo_scope(dupes.parse_args(argv))
    assert warms == [0], "npx engine warmed exactly once, before any parallel scan"
    return rc, scans, worktrees, cache_dir


def test_cold_run_scans_baselines_once_and_stores_them(monkeypatch, tmp_path):
    rc, scans, worktrees, cache_dir = _wire(monkeypatch, tmp_path, [])
    assert rc == 0 and worktrees == ["add"]
    assert sorted(scans) == ["jscpd-ast", "jscpd-ast-baseline", "jscpd-exact", "jscpd-exact-baseline"]
    assert len(list(cache_dir.glob("baseline-*.json"))) == 2


def test_full_hit_skips_baseline_scans_and_the_worktree(monkeypatch, tmp_path):
    known = _clone()
    rc, scans, worktrees, _ = _wire(monkeypatch, tmp_path, [known], cached=[known], worktree_ok=False)
    assert rc == 0, "a clone already in the cached baseline is not new"
    assert worktrees == [] and sorted(scans) == ["jscpd-ast", "jscpd-exact"]


def test_a_hit_still_fails_a_genuinely_new_clone(monkeypatch, tmp_path):
    rc, scans, _, _ = _wire(monkeypatch, tmp_path, [_clone(b="core/new.py")], cached=[_clone()],
                            worktree_ok=False)
    assert rc == 1
    assert not any(name.endswith("-baseline") for name in scans)


def test_partial_hit_rescans_only_the_missing_pass(monkeypatch, tmp_path):
    rc, scans, _, cache_dir = _wire(monkeypatch, tmp_path, [])
    for path in cache_dir.glob("baseline-ast-*.json"):
        path.unlink()
    scans.clear()
    args = dupes.parse_args(["--base-ref", "origin/main", "--max-new", "0", "--baseline-cache-dir", str(cache_dir)])
    assert dupes._run_repo_scope(args) == 0
    assert sorted(scans) == ["jscpd-ast", "jscpd-ast-baseline", "jscpd-exact"]
    assert len(list(cache_dir.glob("baseline-*.json"))) == 2


def test_without_a_cache_dir_the_guard_behaves_exactly_as_before(monkeypatch, tmp_path):
    rc, scans, worktrees, cache_dir = _wire(monkeypatch, tmp_path, [])
    scans.clear()
    assert dupes._run_repo_scope(dupes.parse_args(["--base-ref", "origin/main", "--max-new", "0"])) == 0
    assert len(scans) == 4 and worktrees == ["add", "add"]


def test_pipeline_restores_then_saves_only_real_baselines():
    import yaml

    # বাংলা: dup-guard ধাপগুলো unified-pipeline থেকে ci-pr-এ (fast-preflight) সরেছে —
    # টেস্ট সেখানেই চুক্তি পিন করে।
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci-pr.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["checks"]["steps"]
    ids = [step.get("id") for step in steps]
    base, restore, guard = (steps[ids.index(i)] for i in ("dup-base", "dup-cache", "dup-guard"))
    save = next(s for s in steps if s.get("name") == "Save duplicate-guard baseline cache")
    assert ids.index("dup-base") < ids.index("dup-cache") < ids.index("dup-guard") < steps.index(save)
    assert "git rev-parse" in base["run"]
    assert restore["uses"].startswith("actions/cache/restore@") and len(restore["uses"].split("@")[1]) == 40
    assert save["uses"].startswith("actions/cache/save@") and len(save["uses"].split("@")[1]) == 40
    assert "${{ steps.dup-base.outputs.sha }}" in restore["with"]["key"]
    assert "jscpd_baseline_cache.py" in restore["with"]["key"]
    assert save["with"]["key"] == "${{ steps.dup-cache.outputs.cache-primary-key }}"
    assert restore["with"]["path"] == save["with"]["path"] == "${{ runner.temp }}/jscpd-baseline"
    # বাংলা: হুবহু-hit-এ পুনঃসেভ নয়; scan না হলে (খালি dir) সেভ নয়; লাল gate-এও baseline সেভ (বৈধ তথ্য)
    assert "cache-hit != 'true'" in save["if"] and "stored == 'true'" in save["if"] and "!cancelled()" in save["if"]
    assert '--baseline-cache-dir "$BASELINE_CACHE_DIR"' in guard["run"] and '--max-new 0' in guard["run"]
    assert guard["run"].rstrip().endswith('exit "$rc"')


def test_npx_warm_up_installs_the_pinned_engine_once_and_fails_closed(monkeypatch):
    """বাংলা (২০২৬-১২-১০): ঠান্ডা npx cache-এ সমান্তরাল দুই pass → ETXTBSY → exit 2 (CI-তে #2055/#2057/#2014)।"""
    calls = []
    rc = {"code": 0}
    monkeypatch.setattr(dupes.subprocess, "run", lambda argv, **kw: calls.append(argv) or
                        argparse.Namespace(returncode=rc["code"]))
    dupes.warm_npx_engine(["jscpd"])  # বাংলা: PATH-এর jscpd — install নেই, warm-up নয়
    assert calls == []
    dupes.warm_npx_engine(["/usr/bin/npx", "--yes", *PINNED])
    assert calls == [["/usr/bin/npx", "--yes", *PINNED, "--version"]]
    rc["code"] = 1
    with pytest.raises(RuntimeError, match="could not be installed"):
        dupes.warm_npx_engine(["/usr/bin/npx", "--yes", *PINNED])


def test_failed_warm_up_is_a_loud_engine_error_not_a_scan(monkeypatch, tmp_path):
    monkeypatch.setattr(dupes, "_changed_files_against_base", lambda *a: {"core/a.py"})
    monkeypatch.setattr(dupes, "resolve_jscpd", lambda *a: ["npx", "--yes", *PINNED])

    def broken(jscpd):
        raise RuntimeError("npx down")

    monkeypatch.setattr(dupes, "warm_npx_engine", broken)
    monkeypatch.setattr(dupes, "scan_clones", lambda **kw: pytest.fail("no scan after a failed engine install"))
    assert dupes._run_repo_scope(dupes.parse_args(["--base-ref", "origin/main", "--max-new", "0"])) == 2
