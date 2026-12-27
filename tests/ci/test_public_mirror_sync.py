"""Bi-directional public-mirror sync — exact tracked-tree mirror, loop-free echo, safety rails."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops" / "ops"))
import public_mirror_sync as pms

MIRROR_WORKFLOW = (Path(__file__).resolve().parents[2] / ".github/workflows/_ci-mirror-sync.yml").read_text(encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit_all(repo: Path) -> None:
    _git(repo, "add", "-A", "-f")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")


def _repos(tmp_path: Path) -> tuple[Path, Path]:
    public, private = tmp_path / "public", tmp_path / "private"
    for repo in (public, private):
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "core.autocrlf", "false")
    # W9: the mirror now keeps the public *contract + docs* surface, not a
    # byte-copy of the app. Fixtures live where real mirrored files live, so
    # these tests exercise the paths that actually ship.
    (public / "packages" / "contracts").mkdir(parents=True)
    (public / "packages" / "contracts" / "app.ts").write_text("export const a = 1;\n")
    (public / "functions").mkdir()
    (public / "functions" / "run.sh").write_text("#!/bin/sh\n")
    (public / "functions" / "run.sh").chmod(0o755)
    (public / "README.md").write_text("pub\n")
    _commit_all(public)
    (private / "core.py").write_text("x = 1\n")
    _commit_all(private)
    return public, private


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    def fake(repo, pathspec, branch, target, title, body, dry):
        calls.append({"repo": repo, "branch": branch, "target": target, "title": title})
        _commit_all(repo)  # emulate the merged PR so the next round sees the new tree
        return "opened"

    monkeypatch.setattr(pms, "commit_and_pr", fake)
    return calls


def test_pull_requires_explicit_seed_then_mirrors_exactly(tmp_path, captured):
    public, private = _repos(tmp_path)
    assert pms.sync("pull", private, public).startswith("skipped")
    assert pms.sync("pull", private, public, allow_seed=True, source_sha="abc") == "opened"
    mirror = private / pms.MIRROR_DIR
    assert (mirror / "packages" / "contracts" / "app.ts").read_text() == "export const a = 1;\n"
    if sys.platform != "win32":
        assert (mirror / "functions" / "run.sh").stat().st_mode & 0o111
    assert captured[0]["branch"] == "mirror/public-to-private" and pms.SKIP_TAG in captured[0]["title"]
    assert pms.sync("pull", private, public) == "in-sync"
    assert pms.sync("push", private, public) == "in-sync"  # echo after merge is a no-op


def test_private_edit_and_delete_flow_to_public_then_echo_is_noop(tmp_path, captured):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    mirror = private / pms.MIRROR_DIR
    (mirror / "packages" / "contracts" / "app.ts").write_text("export const a = 2;\n")
    (mirror / "README.md").unlink()
    _commit_all(private)
    assert pms.sync("push", private, public) == "opened"
    assert (public / "packages" / "contracts" / "app.ts").read_text() == "export const a = 2;\n"
    assert not (public / "README.md").exists()
    assert captured[-1]["target"] == pms.PUBLIC_REPO
    assert pms.sync("pull", private, public) == "in-sync"


def test_push_refuses_when_mirror_missing_and_on_mass_delete(tmp_path, captured):
    public, private = _repos(tmp_path)
    with pytest.raises(pms.MirrorRefused):
        pms.sync("push", private, public)
    pms.sync("pull", private, public, allow_seed=True)
    mirror = private / pms.MIRROR_DIR
    for rel in ("packages/contracts/app.ts", "functions/run.sh"):
        (mirror / rel).unlink()
    _commit_all(private)
    with pytest.raises(pms.MirrorRefused):
        pms.sync("push", private, public)
    assert (public / "functions" / "run.sh").exists()


def test_untracked_junk_is_never_mirrored_and_check_reports_drift(tmp_path, captured):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    (public / "node_modules").mkdir()
    (public / "node_modules" / "junk.js").write_text("x")
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 0
    (public / "README.md").write_text("changed\n")
    _commit_all(public)
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 1
    assert not (private / pms.MIRROR_DIR / "node_modules").exists()


def test_unseeded_pull_skip_is_a_visible_warning_not_silent(tmp_path, captured, capsys):
    """#1371: public-mirror/ সিড না থাকলে প্রতিটি pull নীরব no-op ছিল — এখন ::warning:: annotation।"""
    public, private = _repos(tmp_path)
    assert pms.main(["pull", "--repo-dir", str(private), "--public-dir", str(public)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("::warning::mirror pull: skipped") and "not seeded" in out
    assert captured == []  # সিড ছাড়া কোনো PR নয়


def _pointer(payload: bytes) -> bytes:
    import hashlib
    return (f"version https://git-lfs.github.com/spec/v1\noid sha256:{hashlib.sha256(payload).hexdigest()}\nsize {len(payload)}\n").encode()


@pytest.mark.parametrize("direction", ["pull", "push"])
@pytest.mark.parametrize("dry", [False, True])
def test_unresolved_pointer_refused_before_any_copy_or_delete(tmp_path, captured, direction, dry):
    """বাংলা মন্তব্য: দুই দিকেই pointer ছড়ানো/false-green dry-run রুট থেকে বন্ধ।"""
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    source = public if direction == "pull" else private / pms.MIRROR_DIR
    source_repo = public if direction == "pull" else private
    binp = source / "examples" / "icon.png"
    binp.parent.mkdir(parents=True, exist_ok=True)
    binp.write_bytes(_pointer(b"original-png"))
    (source / "README.md").unlink()
    _commit_all(source_repo)
    destination = private / pms.MIRROR_DIR if direction == "pull" else public
    before = len(captured)
    with pytest.raises(pms.MirrorRefused, match="LFS"):
        pms.sync(direction, private, public, dry=dry)
    assert (destination / "README.md").read_text() == "pub\n"
    assert not (destination / "examples" / "icon.png").exists()
    assert len(captured) == before


def test_pull_never_overwrites_verified_hydrated_binary_with_pointer(tmp_path, captured, capsys):
    public, private = _repos(tmp_path)
    binary = b"\x89PNG\r\n\x1a\noriginal-binary"
    (public / "examples").mkdir()
    (public / "examples" / "icon.png").write_bytes(binary)
    _commit_all(public)
    pms.sync("pull", private, public, allow_seed=True)
    (public / "examples" / "icon.png").write_bytes(_pointer(binary))
    _commit_all(public)
    before = len(captured)
    assert pms.sync("pull", private, public) == "in-sync"
    assert (private / pms.MIRROR_DIR / "examples" / "icon.png").read_bytes() == binary
    assert len(captured) == before
    assert "::warning::" in capsys.readouterr().out
    # বাংলা মন্তব্য: pull-এর নিরাপদ preservation মানে public healthy নয়; check অবশ্যই nonzero।
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 2


@pytest.mark.parametrize("bad_destination", [b"different-binary", b"same-length--!!", None])
def test_pointer_does_not_authorize_unverified_destination(tmp_path, captured, bad_destination):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)
    pointer = _pointer(b"expected-binary")
    (public / "examples").mkdir(exist_ok=True)
    (public / "examples" / "icon.png").write_bytes(pointer)
    mirror = private / pms.MIRROR_DIR
    (mirror / "examples").mkdir(parents=True, exist_ok=True)
    (mirror / "examples" / "icon.png").write_bytes(pointer if bad_destination is None else bad_destination)
    _commit_all(public)
    _commit_all(private)
    with pytest.raises(pms.MirrorRefused, match="LFS"):
        pms.sync("pull", private, public)


def test_materialized_push_repairs_public_pointer_and_echo_is_noop(tmp_path, captured):
    public, private = _repos(tmp_path)
    binary = b"\x89PNG\r\n\x1a\nrecovered-binary"
    (public / "examples").mkdir()
    (public / "examples" / "icon.png").write_bytes(_pointer(binary))
    _commit_all(public)
    mirror = private / pms.MIRROR_DIR
    mirror.mkdir()
    for rel in pms.tracked_files(public):
        src, dst = public / rel, mirror / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        dst.chmod(src.stat().st_mode)
    (mirror / "examples" / "icon.png").write_bytes(binary)
    _commit_all(private)
    assert pms.sync("push", private, public) == "opened"
    assert (public / "examples" / "icon.png").read_bytes() == binary
    assert pms.sync("pull", private, public) == "in-sync"
    assert pms.sync("push", private, public) == "in-sync"


def test_pull_only_doctrine_hydration_and_direction_wiring():
    """বাংলা মন্তব্য: 2026-12-26 Frontend-SSOT সিদ্ধান্তে mirror ১-ওয়ে pull-only —
    core→public অটো-পুশ নেই; hydration (lfs) ও pull+evict wiring pin থাকে,
    push শাখা Sync step-এর shell গার্ডে module-স্তরে রয়ে গেছে (manual হস্তক্ষেপের পথ)।"""
    workflow = MIRROR_WORKFLOW
    assert "lfs: true" in workflow
    # push event-এ direction ইচ্ছাকৃতভাবে খালি (Sync step skip) — SSOT doctrine-এর লাইনসহ
    assert "Frontend SSOT = supremeai-public" in workflow
    assert "direction=pull" in workflow
    assert "direction=push" not in workflow
    assert "ops/ops/public_mirror_sync.py pull" in workflow
    assert "ops/ops/public_mirror_sync.py evict" in workflow
    assert '[ "$DIRECTION" = "push" ]' in workflow


# --------------------------------------------------------------------------- #
# MIRROR_SCOPE (Batch 3b) — the copy must be able to shrink *deliberately*,
# and the shrink must be measurable and test-caught, never accidental.
# --------------------------------------------------------------------------- #
def test_scope_vocabulary_handles_top_level_and_nested_matches():
    """`**/x/**` must match top-level `x/a` too -- fnmatch does not do this.

    This is the bug that made the first attempt at _matches() wrong: fnmatch's
    `*` crosses slashes, so `**/node_modules/**` matched only nested copies and
    left a top-level node_modules/ inside the scope.
    """
    assert pms._matches("node_modules/a.js", "**/node_modules/**")
    assert pms._matches("packages/x/node_modules/a.js", "**/node_modules/**")
    assert pms._matches("packages/a.ts", "packages/**")
    assert pms._matches("packages/deep/x/y.ts", "packages/**")
    assert not pms._matches("src/x.ts", "packages/**")
    assert pms._matches("anything/at/all.ts", "**")
    assert not pms._matches("src/x.ts", "functions/**")


def test_technical_ignores_are_never_in_scope():
    """node_modules/dist/build are excluded regardless of what scope says."""
    for rel in ("node_modules/a.js", "packages/x/node_modules/a.js", "dist/b.js", "build/c.js"):
        assert not pms.in_scope(rel), f"{rel} must never be mirrored"
    assert pms.in_scope("packages/contracts/app.ts")
    assert pms.in_scope("functions/run.sh")
    assert pms.in_scope("src/app.ts")
    # Unsynced/private paths stay OUT of the mirror.
    assert not pms.in_scope("ops/build.py")


def test_scope_counts_is_measurable_proof():
    """The declared scope must be describable in numbers, not adjectives."""
    files = {"ops/build.py", "packages/a.ts", "functions/b.ts"}
    assert pms.scope_counts(files) == {"in_scope": 2, "out_of_scope": 1}
    assert pms.scope_counts({"README.md", "docs/x.md", "src/app.ts"}) == {"in_scope": 3, "out_of_scope": 0}


def test_narrowing_scope_makes_check_report_drift(tmp_path, captured):
    """A scope change is allowed, but it can never be silent.

    `check` reports how much of the mirror is *outside* the scope, so shrinking
    MIRROR_SCOPE is always visible as a number instead of quietly stranding
    files that are already committed under public-mirror/.
    """
    public, private = _repos(tmp_path)
    assert pms.sync("pull", private, public, allow_seed=True) == "opened"
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 0

    original = pms.MIRROR_SCOPE
    try:
        pms.MIRROR_SCOPE = ("nothing-matches/**",)
        rc = pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)])
        # root .md files stay in scope by contract, so this is not zero -- but
        # every directory-scoped file must now be reported as out of scope.
        assert rc == 0, "narrowing the scope means those files are simply not compared"
        mirrored = pms.tracked_files(private, "public-mirror")
        counts = pms.scope_counts(mirrored)
        assert counts["in_scope"] == 1, "only README.md (root .md) survives the fake scope"
        assert counts["out_of_scope"] == len(mirrored) - 1
    finally:
        pms.MIRROR_SCOPE = original


def test_shipped_scope_is_the_contract_surface():
    """W9 tripwire: the mirror keeps the contract + docs surface, not the app.

    Phase 2 (#2371): the scope is DERIVED from repo_sync_manifest.yml's
    `two_way` zone — this test pins the derivation result so a manifest edit
    that silently re-widens the scope (back to a full 18 MB byte-copy) or
    drops a declared surface file fails loudly. Exact tuples, not aspirational.
    """
    assert pms.MIRROR_SCOPE == (
        "functions/**",
        "packages/**",
        "docs/**",
        "examples/**",
        "src/**",
        "src-tauri/**",
        "e2e/**",
        "public/**",
    )
    assert pms.MIRROR_ROOT_FILES == (
        "index.html",
        "server.ts",
        "package.json",
        "vite.config.ts",
        "vitest.config.ts",
        "playwright.config.ts",
        "tsconfig.json",
        "tsconfig.edge.json",
        "eslint.config.js",
        ".prettierrc.json",
        "version.json",
        "README.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "AGENTS.md",
    )
    # workflow isolation and non-surface root/ops files stay OUT
    for rel in (
        "knowledge-share/x.md", "ops/build.py",
        ".github/workflows/unified-pipeline.yml", "CHANGELOG.md",
        "ADMIN_DASHBOARD.md", "package-lock.json",
    ):
        assert not pms.in_scope(rel), f"{rel} should not be in the mirror any more"
    # declared two_way surface IS in scope
    for rel in (
        "README.md", "AGENTS.md", "functions/api/x.ts", "docs/guide.md", "package.json",
        "src/app.ts", "src-tauri/main.rs", "e2e/smoke.spec.ts", "public/favicon.ico",
    ):
        assert pms.in_scope(rel), f"{rel} is declared two_way and must be mirrored"


def _write_manifest(tmp_path: Path, two_way: dict) -> Path:
    import yaml
    path = tmp_path / "repo_sync_manifest.yml"
    path.write_text(
        yaml.safe_dump({"schema": "repo-sync-manifest/1", "two_way": two_way}), encoding="utf-8"
    )
    return path


def test_scope_derives_from_manifest_two_way(tmp_path):
    """Phase 2 (#2371): add/change/delete a manifest entry → scope follows it."""
    import yaml
    base = {"dirs": ["functions", "packages"], "files": ["README.md", "server.ts"]}
    path = _write_manifest(tmp_path, base)
    assert pms.derive_scope(path) == (
        ("functions/**", "packages/**"),
        ("README.md", "server.ts"),
    )
    # ADD a dir + a root file
    base["dirs"].append("docs")
    base["files"].append("version.json")
    path.write_text(yaml.safe_dump({"schema": "repo-sync-manifest/1", "two_way": base}), encoding="utf-8")
    assert pms.derive_scope(path) == (
        ("functions/**", "packages/**", "docs/**"),
        ("README.md", "server.ts", "version.json"),
    )
    # CHANGE (rename a dir)
    base["dirs"][0] = "edge"
    # DELETE a root file
    base["files"].remove("server.ts")
    path.write_text(yaml.safe_dump({"schema": "repo-sync-manifest/1", "two_way": base}), encoding="utf-8")
    assert pms.derive_scope(path) == (
        ("edge/**", "packages/**", "docs/**"),
        ("README.md", "version.json"),
    )


def test_scope_derivation_fails_closed(tmp_path):
    """Missing/unreadable/empty manifest must stop the engine, never guess."""
    import pytest as _pytest
    with _pytest.raises(RuntimeError, match="derivation failed"):
        pms.derive_scope(tmp_path / "missing.yml")
    empty = _write_manifest(tmp_path, {"dirs": [], "files": []})
    with _pytest.raises(RuntimeError, match="empty"):
        pms.derive_scope(empty)


def test_derived_scope_matches_the_shipped_manifest():
    """The live engine scope IS the repo manifest (single source of truth)."""
    import yaml
    manifest = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "ops" / "ci" / "repo_sync_manifest.yml").read_text(encoding="utf-8")
    )
    dirs, files = pms.derive_scope()
    assert dirs == tuple(f"{d}/**" for d in manifest["two_way"]["dirs"])
    assert files == tuple(manifest["two_way"]["files"])
    assert pms.MIRROR_SCOPE == dirs and pms.MIRROR_ROOT_FILES == files


def test_root_scope_is_exact_names_not_suffixes():
    """Suffix sync (any *.md) is gone — only declared root files mirror."""
    assert pms.in_scope("README.md")
    assert pms.in_scope("AGENTS.md")
    assert pms.in_scope("package.json")
    for rel in ("CHANGELOG.md", "ECOSYSTEM_MAP.md", "admin_notes.md"):
        assert not pms.in_scope(rel), f"{rel} is not in two_way.files"


def test_scope_aware_check_still_sees_real_drift_inside_scope(tmp_path, captured):
    """Scope-awareness must not blind the guard to actual drift.

    Narrowing the compared set is fine; letting a genuinely different file pass
    because it happens to be inside the scope would be the failure mode that
    makes the whole change pointless.
    """
    public, private = _repos(tmp_path)
    assert pms.sync("pull", private, public, allow_seed=True) == "opened"
    mirror_file = private / "public-mirror" / "README.md"
    mirror_file.write_text("tampered\n")
    _commit_all(private)
    assert pms.main(["check", "--repo-dir", str(private), "--public-dir", str(public)]) == 1


# --------------------------------------------------------------------------- #
# 3-way race safety — public #840 was silently reverted by a stale push (#861)
# and the revert then pulled back into the monorepo (#2041).
# --------------------------------------------------------------------------- #
def _head(repo: Path) -> str:
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def _message(repo: Path) -> str:
    return subprocess.check_output(["git", "-C", str(repo), "log", "-1", "--format=%B"], text=True)


@pytest.fixture
def merged(monkeypatch):
    """Emulate the auto-sync PR being merged with its real title + body (squash = title + description)."""
    def fake(repo, pathspec, branch, target, title, body, dry):
        _git(repo, "add", "-A", "-f")
        _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", title, "-m", body, "--allow-empty")
        return "opened"

    monkeypatch.setattr(pms, "commit_and_pr", fake)


def _seeded(tmp_path: Path) -> tuple[Path, Path]:
    public, private = _repos(tmp_path)
    assert pms.sync("pull", private, public, allow_seed=True, source_sha=_head(public)) == "opened"
    return public, private


def _push(private: Path, public: Path) -> str:
    return pms.sync("push", private, public, source_sha=_head(private), require_base=True)


def _pull(private: Path, public: Path) -> str:
    return pms.sync("pull", private, public, source_sha=_head(public), require_base=True)


def test_stale_push_never_reverts_a_newer_public_change_then_pull_adopts_it(tmp_path, merged, capsys):
    public, private = _seeded(tmp_path)
    (public / "functions" / "run.sh").write_text("#!/bin/sh\necho honest\n")   # #840: edit
    (public / "docs").mkdir()
    (public / "docs" / "PLAN.md").write_text("plan\n")                          # #840: new doc
    _commit_all(public)
    before = _head(public)

    assert _push(private, public) == "in-sync (held 2)"   # was: revert + delete (#861)
    assert _head(public) == before
    assert (public / "docs" / "PLAN.md").read_text() == "plan\n"
    assert "dest-newer" in capsys.readouterr().out

    mirror = private / pms.MIRROR_DIR
    assert _pull(private, public) == "opened"              # the real change flows the right way
    assert (mirror / "docs" / "PLAN.md").read_text() == "plan\n"
    assert (mirror / "functions" / "run.sh").read_text() == "#!/bin/sh\necho honest\n"
    assert _push(private, public) == "in-sync" and _pull(private, public) == "in-sync"


def test_concurrent_edits_on_different_files_both_survive_and_converge(tmp_path, merged):
    public, private = _seeded(tmp_path)
    mirror = private / pms.MIRROR_DIR
    (mirror / "packages" / "contracts" / "app.ts").write_text("export const a = 2;\n")
    (mirror / "docs").mkdir()
    (mirror / "docs" / "new.md").write_text("private-new\n")
    _commit_all(private)
    (public / "README.md").write_text("pub v2\n")
    _commit_all(public)

    # a public push lands first: the pending private edits must not be undone in the mirror
    assert _pull(private, public) == "opened"
    assert (mirror / "packages" / "contracts" / "app.ts").read_text() == "export const a = 2;\n"
    assert (mirror / "docs" / "new.md").exists()
    assert (mirror / "README.md").read_text() == "pub v2\n"
    assert "held-path: docs/new.md" in _message(private)

    assert _push(private, public) == "opened"
    assert (public / "packages" / "contracts" / "app.ts").read_text() == "export const a = 2;\n"
    assert (public / "docs" / "new.md").read_text() == "private-new\n"
    assert _push(private, public) == "in-sync" and _pull(private, public) == "in-sync"


def test_held_file_takes_its_base_from_an_older_sync_point(tmp_path, merged):
    """A push that held README must not become README's base — else the newer public README looks stale forever."""
    public, private = _seeded(tmp_path)
    mirror = private / pms.MIRROR_DIR
    (mirror / "packages" / "contracts" / "app.ts").write_text("export const a = 3;\n")
    _commit_all(private)
    (public / "README.md").write_text("pub v3\n")
    _commit_all(public)

    assert _push(private, public) == "opened"
    assert "held-path: README.md" in _message(public)
    assert (public / "README.md").read_text() == "pub v3\n"
    assert _pull(private, public) == "opened"
    assert (mirror / "README.md").read_text() == "pub v3\n"


def test_true_conflict_is_held_on_both_sides_and_reported(tmp_path, merged, capsys):
    public, private = _seeded(tmp_path)
    mirror = private / pms.MIRROR_DIR
    (mirror / "packages" / "contracts" / "app.ts").write_text("export const a = 'private';\n")
    _commit_all(private)
    (public / "packages" / "contracts" / "app.ts").write_text("export const a = 'public';\n")
    _commit_all(public)

    assert _push(private, public) == "in-sync (held 1)"
    assert _pull(private, public) == "in-sync (held 1)"
    assert (public / "packages" / "contracts" / "app.ts").read_text() == "export const a = 'public';\n"
    assert (mirror / "packages" / "contracts" / "app.ts").read_text() == "export const a = 'private';\n"
    assert capsys.readouterr().out.count("(conflict since the last sync)") == 2


def test_require_base_refuses_a_race_unsafe_two_way_overwrite(tmp_path, captured):
    public, private = _repos(tmp_path)
    pms.sync("pull", private, public, allow_seed=True)   # legacy "c" commits — no sync point recorded
    (private / pms.MIRROR_DIR / "README.md").write_text("edit\n")
    _commit_all(private)
    with pytest.raises(pms.MirrorRefused, match="no sync base"):
        pms.sync("push", private, public, require_base=True)
    assert (public / "README.md").read_text() == "pub\n"
    assert pms.main(["push", "--repo-dir", str(private), "--public-dir", str(public), "--require-base"]) == 2


def test_hydrated_binary_matches_its_lfs_pointer_base():
    payload = b"\x89PNG-binary"
    pointer = _pointer(payload)
    assert pms._equals_base(payload, pointer)
    assert not pms._equals_base(payload + b"x", pointer)
    assert not pms._equals_base(payload[:-1] + b"X", pointer)   # same size, different bytes
    assert not pms._equals_base(pointer.replace(b"version", b"Version"), pointer)
    assert pms._equals_base(None, None) and not pms._equals_base(None, b"x")


def test_mirror_job_runs_with_require_base():
    workflow = MIRROR_WORKFLOW
    job = workflow.split("\n  public-mirror-sync:", 1)[1].split("\n  regenerate-architecture-gap-baseline:", 1)[0]
    assert "--require-base" in job


def test_conflict_recorded_by_a_pull_still_blocks_the_next_push(tmp_path, merged):
    """The pull commit's held-path keeps the conflicting file out of that sync point (else push clobbers public)."""
    public, private = _seeded(tmp_path)
    mirror = private / pms.MIRROR_DIR
    (mirror / "packages" / "contracts" / "app.ts").write_text("export const a = 'private';\n")
    _commit_all(private)
    (public / "packages" / "contracts" / "app.ts").write_text("export const a = 'public';\n")
    (public / "README.md").write_text("pub v4\n")
    _commit_all(public)

    assert _pull(private, public) == "opened"                       # README flows, app.ts held
    assert "held-path: packages/contracts/app.ts" in _message(private)
    assert _push(private, public) == "in-sync (held 1)"
    assert (public / "packages" / "contracts" / "app.ts").read_text() == "export const a = 'public';\n"


def test_pull_batching_defers_only_a_new_pr_inside_the_window():
    """বাংলা (governance fix C): শেষ merge-এর ৬ ঘণ্টার মধ্যে নতুন mirror PR নয়; খোলা PR/অজানা সময় = defer নয়।"""
    from datetime import UTC, datetime
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    assert pms.batch_deferral("", "2026-12-07T09:00:00Z", 6, now).startswith("deferred: last mirror PR merged 3.0h")
    assert pms.batch_deferral("", "2026-12-07T05:00:00Z", 6, now) == ""      # window পেরিয়েছে
    assert pms.batch_deferral("2201\n", "2026-12-07T11:00:00Z", 6, now) == ""  # খোলা PR — update চলবে
    assert pms.batch_deferral("", "", 6, now) == ""                           # আগে কখনো merge হয়নি
    assert pms.batch_deferral("", "not-a-date", 6, now) == ""                 # অপার্স্য = sync হারায় না
    assert pms.batch_deferral("", "2026-12-07T11:00:00Z", 0, now) == ""       # batching বন্ধ
    assert pms.batch_deferral("", "2026-12-07T13:00:00Z", 6, now) == ""       # ভবিষ্যতের ঘড়ি-বিচ্যুতি


def test_mirror_job_batches_dispatch_pulls_and_sweeps_nightly():
    workflow = MIRROR_WORKFLOW
    job = workflow.split("\n  public-mirror-sync:", 1)[1].split("\n  regenerate-architecture-gap-baseline:", 1)[0]
    assert "github.event_name == 'schedule'" in job
    assert "BATCH_HOURS: ${{ github.event_name == 'repository_dispatch' && '6' || '0' }}" in job
    assert '--batch-hours "$BATCH_HOURS"' in job


def test_pull_never_deletes_out_of_scope_dst_files(tmp_path, merged):
    """#2568 regression — pull-side dst_files must be scope-filtered like src_files.

    run() pull branch built src_files with `if in_scope(f)` but dst_files raw;
    `deletes = dst_files - src_files` therefore classified every MIRROR_SCOPE
    excluded mirror file (src/**, src-tauri/**, public/** …) as removed-upstream
    and deleted it (72 files in #2568, breaking 5 admin tests' import closure).
    The file still exists upstream — the scope filter on the src side alone
    makes it look missing. Out-of-scope dst files must be invisible to the
    sync; in-scope deletions must still propagate.
    """
    public, private = _repos(tmp_path)
    # out-of-scope file exists on BOTH sides (legacy app content, pre-W9)
    upstream = public / "src" / "assets" / "img.jpg"
    upstream.parent.mkdir(parents=True)
    upstream.write_bytes(b"\xff\xd8\xff\xe0 legacy")
    _commit_all(public)
    pms.sync("pull", private, public, allow_seed=True, source_sha=_head(public))
    mirror = private / pms.MIRROR_DIR
    legacy = mirror / "src" / "assets" / "img.jpg"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(upstream.read_bytes())
    _commit_all(private)
    # upstream removes an in-scope file → that deletion must still propagate
    (public / "functions" / "run.sh").unlink()
    _commit_all(public)
    pms.sync("pull", private, public, source_sha=_head(public))
    assert legacy.is_file(), "pull deleted an out-of-scope dst file (MIRROR_SCOPE contract broken)"
    assert not (mirror / "functions" / "run.sh").exists(), "in-scope deletion must still propagate"
