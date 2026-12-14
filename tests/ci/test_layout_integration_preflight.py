"""Hermetic Git-tree contracts for the Phase 8 integration preflight."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from layout_integration_git_support import (
    GitRepo,
    PreflightError,
    load_manifest,
    unapproved_surfaces,
    validate_manifest,
)
from layout_integration_overlay import (
    materialize_audit_overlay,
    simulate_observed_overlay,
)
from layout_integration_preflight import (
    _finalize_ready,
    main,
    preflight,
)
from layout_integration_render_support import audit_render_tree

ROOT = Path(__file__).resolve().parents[2]
PROTECTED = [
    "config/ci/reorg_2297_ownership_manifest.json",
    "tests/ci/test_reorg_ownership_manifest.py",
]


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout.strip()


def _write(root: Path, rel: str, text: str = "pass\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _branch(root: Path, name: str, start: str) -> None:
    _git(root, "checkout", "-b", name, start)


def _ownership(status: str = "proposal_only_no_ownership_or_surface_approval") -> str:
    disposition = "approved" if status == "approved" else "not_approved"
    return json.dumps(
        {
            "issue": 2297,
            "status": status,
            "surfaces": [
                {"id": "core", "current": "core/", "disposition": disposition},
                {"id": "ops", "current": "scripts/ops/", "disposition": disposition},
                {"id": "ci", "current": "scripts/ci/", "disposition": disposition},
                {"id": "config", "current": "config/", "disposition": "retain_review"},
                {"id": "tests", "current": "tests/", "disposition": "retain_review"},
                {"id": "github", "current": ".github/", "disposition": "required_root"},
            ],
        }
    )


def _render() -> str:
    return """services:
  - type: web
    name: tower
    env: node
    rootDir: infrastructure/mcp-control-plane
    buildCommand: cp ../../scripts/ops/data.json docs/generated/ || true
    startCommand: python3 ../../scripts/runtime/infisical_bootstrap.py npm start
    envVars:
      - key: INFISICAL_SECRET_PATH
        value: /vault/shared
      - key: DEVTOOLS_CHROME_PATH
        value: /opt/render/project/src/infrastructure/mcp-control-plane/.devtools-browser/chrome
"""


@pytest.fixture
def git_tree(tmp_path: Path) -> dict[str, object]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Phase 8 Test")
    _git(root, "config", "user.email", "phase8@example.invalid")
    _write(root, "core/legacy.py")
    _write(root, "core/shared.py", "VALUE = 1\n")
    _write(root, "scripts/ops/data.json", "{}\n")
    _write(root, "scripts/runtime/infisical_bootstrap.py")
    _write(root, "infrastructure/mcp-control-plane/package.json", "{}\n")
    _write(root, "docs/generated/map.json", "{}\n")
    _write(root, "graph.json", "{}\n")
    _write(root, "render.yaml", _render())
    old = _commit(root, "old base")
    _write(root, PROTECTED[0], _ownership())
    _write(root, PROTECTED[1], "def test_manifest():\n    pass\n")
    base = _commit(root, "add ownership authority")
    return {"root": root, "repo": GitRepo(root), "old": old, "base": base}


def _candidate(
    cid: str,
    head: str,
    base: str,
    *,
    change_class: str = "audit_only",
    move: bool = False,
    pr: int | None = 100,
    base_ref: str = "main",
) -> dict[str, object]:
    return {
        "id": cid,
        "phase": 4,
        "pr": pr,
        "head_sha": head,
        "declared_base_sha": base,
        "base_ref": base_ref,
        "change_class": change_class,
        "move_sensitive": move,
        "observed_draft": True if pr else None,
        "known_blockers": [],
    }


def _manifest(base: str, candidates: list[dict[str, object]]) -> dict[str, object]:
    return {
        "schema": 1,
        "issue": 2297,
        "phase": 8,
        "observed_at": "2026-12-15",
        "integration_base_sha": base,
        "ownership_manifest_path": PROTECTED[0],
        "protected_paths": PROTECTED,
        "observed_relocation_set": [
            row["id"] for row in candidates if row["change_class"] == "relocation"
        ],
        "audit_overlay_set": [
            row["id"] for row in candidates if row["change_class"] == "audit_only"
        ],
        "stacks": [],
        "consolidations": [],
        "shared_artifact_policies": {
            "module-layout": {
                "paths": [
                    "config/ci/module_layout_baseline.json",
                    "docs/architecture/MODULE_MAP.md",
                ],
                "action": "regenerate_on_combined_approved_tree",
                "update_command": "python scripts/ci/module_layout_guard.py --update",
                "check_command": "python scripts/ci/module_layout_guard.py --check",
            },
            "render": {"paths": ["render.yaml"], "action": "dry_run"},
        },
        "global_governance_blockers": [],
        "candidates": candidates,
    }


def _commit_audit(root: Path, base: str, cid: str, rel: str) -> str:
    _branch(root, cid, base)
    _write(
        root,
        rel,
        "{}\n" if rel.endswith(".json") else "def test_overlay():\n    pass\n",
    )
    head = _commit(root, cid)
    _git(root, "checkout", "main")
    return head


def test_manifest_rejects_duplicate_and_unsafe_audit_overlay(git_tree) -> None:
    base = str(git_tree["base"])
    row = _candidate("audit", base, base)
    manifest = _manifest(base, [row, dict(row)])
    with pytest.raises(PreflightError, match="duplicate"):
        validate_manifest(manifest)
    unsafe = _manifest(
        base,
        [_candidate("audit", base, str(git_tree["old"]))],
    )
    with pytest.raises(PreflightError, match="unsafe audit overlay"):
        validate_manifest(unsafe)


def test_stale_candidate_deletions_and_tree_drift_hard_block(git_tree) -> None:
    root = Path(git_tree["root"])
    _branch(root, "stale", str(git_tree["old"]))
    (root / "core/legacy.py").rename(root / "core/relocated.py")
    stale = _commit(root, "stale relocation")
    _git(root, "checkout", "main")
    row = _candidate(
        "stale", stale, str(git_tree["old"]), change_class="relocation", move=True
    )
    manifest = _manifest(str(git_tree["base"]), [row])
    report = preflight(git_tree["repo"], manifest)
    candidate = report["candidates"]["stale"]
    assert set(candidate["protected_path_deletions"]) == set(PROTECTED)
    assert "declared_base_vs_integration_tree_drift" in candidate["technical_blockers"]
    assert candidate["skip_observed_apply"] is True
    assert report["ready_for_authorized_integration"] is False


def test_consumer_modification_is_not_surface_move_but_add_delete_is(git_tree) -> None:
    surfaces = [
        {"id": "core", "current": "core/", "disposition": "not_approved"},
        {"id": "ops", "current": "scripts/ops/", "disposition": "not_approved"},
    ]
    assert (
        unapproved_surfaces(
            {"core/api/consumer.py": "M", "docs/architecture/MAP.md": "M"}, surfaces
        )
        == []
    )
    assert unapproved_surfaces(
        {
            "evals/golden/run.py": "D",
            "tooling/evals/golden/run.py": "A",
            "docs/architecture/MAP.md": "A",
        },
        surfaces,
    ) == ["unmapped:evals:unmapped_hold", "unmapped:tooling:unmapped_hold"]
    assert unapproved_surfaces({"core/domain/new.py": "A"}, surfaces) == [
        "core:not_approved"
    ]


def test_observed_simulation_detects_real_patch_conflict(git_tree) -> None:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    heads = []
    for index in (2, 3):
        cid = f"conflict-{index}"
        _branch(root, cid, base)
        _write(root, "core/shared.py", f"VALUE = {index}\n")
        heads.append(_commit(root, cid))
        _git(root, "checkout", "main")
    rows = [
        _candidate(f"conflict-{i}", head, base, change_class="relocation", move=True)
        for i, head in zip((2, 3), heads, strict=True)
    ]
    manifest = _manifest(base, rows)
    report = preflight(git_tree["repo"], manifest)
    simulated = simulate_observed_overlay(
        git_tree["repo"], manifest, report["candidates"]
    )
    assert simulated["status"] == "CONFLICT_PARTIAL_TREE"
    assert [step["status"] for step in simulated["steps"]] == ["APPLIED", "CONFLICT"]
    assert not (Path(git_tree["root"]).parent / "tree").exists()


def _stack_fixture(git_tree, *, reconciled: bool) -> tuple[dict[str, object], str]:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    _branch(root, "member-1", base)
    _write(root, "core/knowledge/policy.py")
    _write(root, "tests/ci/test_gateway_browser_runtime_contract.py")
    first = _commit(root, "member 1 + consolidated phase 5")
    _git(root, "checkout", "-b", "member-2-old")
    _write(root, "core/agents/runtime.py")
    second_old = _commit(root, "member 2 old")
    _git(root, "checkout", "-b", "terminal", second_old)
    if not reconciled:
        (root / "tests/ci/test_gateway_browser_runtime_contract.py").unlink()
    _write(root, "core/agents/routing.py")
    terminal = _commit(root, "terminal")
    if reconciled:
        second_current = second_old
    else:
        _git(root, "checkout", "member-2-old")
        _write(root, "core/agents/newer.py")
        second_current = _commit(root, "member 2 advanced after terminal")
    _git(root, "checkout", "main")
    first_row = _candidate(
        "member-1", first, base, change_class="relocation", move=True, pr=201
    )
    second_row = _candidate(
        "member-2",
        second_current,
        first,
        change_class="relocation",
        move=True,
        pr=202,
        base_ref="member-1",
    )
    terminal_row = _candidate(
        "terminal",
        terminal,
        second_old if not reconciled else second_current,
        change_class="relocation",
        move=True,
        pr=203,
        base_ref="member-2",
    )
    manifest = _manifest(base, [first_row, second_row, terminal_row])
    manifest["observed_relocation_set"] = ["terminal"]
    manifest["stacks"] = [
        {
            "id": "core",
            "members": ["member-1", "member-2", "terminal"],
            "terminal": "terminal",
        }
    ]
    manifest["consolidations"] = [
        {
            "source_pr": 299,
            "source_state": "closed_unmerged",
            "target_candidate": "member-1",
            "terminal_candidate": "terminal",
            "required_paths": ["tests/ci/test_gateway_browser_runtime_contract.py"],
            "governance_blocker": "separate Phase 5 review lost",
        }
    ]
    return manifest, terminal


def test_stale_stack_and_lost_consolidation_block_terminal(git_tree) -> None:
    manifest, _ = _stack_fixture(git_tree, reconciled=False)
    report = preflight(git_tree["repo"], manifest)
    terminal = report["candidates"]["terminal"]
    assert report["stacks"][0]["reconciled"] is False
    assert report["consolidations"][0]["target_required_paths"] == {
        "tests/ci/test_gateway_browser_runtime_contract.py": True
    }
    assert report["consolidations"][0]["terminal_required_paths"] == {
        "tests/ci/test_gateway_browser_runtime_contract.py": False
    }
    assert any(
        "terminal_missing_current_member_head:member-2" in b
        for b in terminal["technical_blockers"]
    )
    assert any(
        "consolidated_path_missing_in_terminal" in b
        for b in terminal["technical_blockers"]
    )


def test_authorized_reconciled_stack_is_non_vacuous_ready_gate(git_tree) -> None:
    root = Path(git_tree["root"])
    _write(root, PROTECTED[0], _ownership("approved"))
    approved_base = _commit(root, "approve ownership in fixture")
    _branch(root, "approved-1", approved_base)
    _write(root, "tests/ci/test_gateway_browser_runtime_contract.py")
    one = _commit(root, "approved member 1")
    _write(root, "core/agents/runtime.py")
    two = _commit(root, "approved member 2")
    _write(root, "core/agents/routing.py")
    three = _commit(root, "approved terminal")
    _git(root, "checkout", "main")
    rows = [
        _candidate(
            "member-1", one, approved_base, change_class="relocation", move=True
        ),
        _candidate(
            "member-2",
            two,
            one,
            change_class="relocation",
            move=True,
            base_ref="member-1",
        ),
        _candidate(
            "terminal",
            three,
            two,
            change_class="relocation",
            move=True,
            base_ref="member-2",
        ),
    ]
    manifest = _manifest(approved_base, rows)
    manifest["observed_relocation_set"] = ["terminal"]
    manifest["stacks"] = [
        {
            "id": "core",
            "members": ["member-1", "member-2", "terminal"],
            "terminal": "terminal",
        }
    ]
    manifest["consolidations"] = [
        {
            "source_pr": 299,
            "source_state": "closed_unmerged",
            "target_candidate": "member-1",
            "terminal_candidate": "terminal",
            "required_paths": ["tests/ci/test_gateway_browser_runtime_contract.py"],
            "governance_blocker": "separate Phase 5 review lost",
        }
    ]
    manifest["ownership_approved"] = True
    report = preflight(git_tree["repo"], manifest)
    report["observed_simulation"] = simulate_observed_overlay(
        git_tree["repo"], manifest, report["candidates"]
    )
    _finalize_ready(report, manifest)
    assert report["candidate_set_technically_clean"] is True
    assert report["observed_simulation_tree_verified"] is True
    assert report["combined_tree_verified"] is False
    assert (
        report["ready_for_authorized_integration"] is False
    )  # Phase 5 governance still unresolved
    report["consolidations"][0]["governance_blocker"] = None
    _finalize_ready(report, manifest)
    assert report["ready_for_authorized_integration"] is True
    assert (
        report["combined_tree_verified"] is False
    )  # regeneration is separate evidence
    assert report["merge_ready"] is False


def test_audit_overlay_materializes_actual_combined_tree_without_code_execution(
    git_tree, tmp_path: Path
) -> None:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    one = _commit_audit(root, base, "audit-1", "tests/ci/test_overlay_one.py")
    two = _commit_audit(
        root, base, "audit-2", "docs/architecture/OVERLAY_TWO_AUDIT.json"
    )
    manifest = _manifest(
        base,
        [_candidate("audit-1", one, base), _candidate("audit-2", two, base)],
    )
    manifest["post_apply_command"] = "touch SHOULD_NEVER_EXIST"
    report = preflight(git_tree["repo"], manifest)
    destination = tmp_path / "combined"
    overlay = materialize_audit_overlay(
        git_tree["repo"], manifest, report["candidates"], destination
    )
    try:
        assert (destination / "tests/ci/test_overlay_one.py").is_file()
        assert (destination / "docs/architecture/OVERLAY_TWO_AUDIT.json").is_file()
        assert not (destination / "SHOULD_NEVER_EXIST").exists()
        assert overlay["combined_tree_sha"] == _git(destination, "write-tree")
        assert overlay["combined_tree_sha"] not in {
            _git(root, "rev-parse", f"{one}^{{tree}}"),
            _git(root, "rev-parse", f"{two}^{{tree}}"),
        }
        assert _git(root, "rev-parse", "HEAD") == base
    finally:
        git_tree["repo"].worktree_remove(destination)


def test_audit_overlay_refuses_out_of_scope_changes_and_nonempty_destination(
    git_tree, tmp_path: Path
) -> None:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    head = _commit_audit(root, base, "bad-audit", "scripts/ci/not_audit.py")
    manifest = _manifest(base, [_candidate("bad-audit", head, base)])
    report = preflight(git_tree["repo"], manifest)
    assert report["audit_overlay_ready"] is False
    with pytest.raises(PreflightError, match="not technically clean"):
        materialize_audit_overlay(
            git_tree["repo"], manifest, report["candidates"], tmp_path / "bad"
        )
    nonempty = tmp_path / "nonempty"
    nonempty.mkdir()
    (nonempty / "keep").write_text("x")
    with pytest.raises(PreflightError, match="non-empty"):
        materialize_audit_overlay(
            git_tree["repo"], manifest, report["candidates"], nonempty
        )


def test_render_fail_open_absolute_coupling_and_secret_metadata(git_tree) -> None:
    root = Path(git_tree["root"])
    clean = audit_render_tree(root)
    assert (
        clean["status"] == "PASS"
    )  # INFISICAL_SECRET_PATH is a locator, not a credential
    (root / "scripts/ops/data.json").unlink()
    (root / "infrastructure/mcp-control-plane").rename(
        root / "infrastructure/tower-moved"
    )
    secret = "DO_NOT_SERIALIZE_SECRET_123"
    (root / "render.yaml").write_text(_render().replace("/vault/shared", secret))
    report = audit_render_tree(root)
    encoded = json.dumps(report)
    reasons = {row["reason"] for row in report["findings"]}
    assert "missing_fail_open_root_relative_source" in reasons
    assert "stale_absolute_render_root_coupling" in reasons
    assert (
        "secret_named_inline_nonplaceholder" not in reasons
    )  # locator suffix stays non-secret
    (root / "render.yaml").write_text(
        _render()
        .replace("INFISICAL_SECRET_PATH", "INFISICAL_CLIENT_SECRET")
        .replace("/vault/shared", secret)
    )
    leaked = audit_render_tree(root)
    assert "secret_named_inline_nonplaceholder" in {
        row["reason"] for row in leaked["findings"]
    }
    assert secret not in json.dumps(leaked)
    assert secret not in encoded


def test_symlink_candidate_is_refused_before_any_overlay(
    git_tree, tmp_path: Path
) -> None:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    _branch(root, "audit-link", base)
    link = root / "tests/ci/link.json"
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to("/etc/passwd")
    except OSError:
        pytest.skip("symlinks unavailable")
    head = _commit(root, "symlink disguised as audit JSON")
    _git(root, "checkout", "main")
    manifest = _manifest(base, [_candidate("audit-link", head, base)])
    report = preflight(git_tree["repo"], manifest)
    candidate = report["candidates"]["audit-link"]
    assert candidate["special_mode_entries"] == {"tests/ci/link.json": "120000"}
    assert candidate["skip_observed_apply"] is True
    assert report["audit_overlay_ready"] is False
    with pytest.raises(PreflightError, match="not technically clean"):
        materialize_audit_overlay(
            git_tree["repo"], manifest, report["candidates"], tmp_path / "linked"
        )


def test_cli_distinguishes_measurement_ready_gate_and_missing_objects(
    git_tree, tmp_path: Path
) -> None:
    root = Path(git_tree["root"])
    base = str(git_tree["base"])
    head = _commit_audit(root, base, "audit-cli", "tests/ci/test_overlay_cli.py")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest(base, [_candidate("audit", head, base)]))
    )
    args = ["--repo", str(root), "--manifest", str(manifest_path)]
    assert main(args) == 0
    assert main([*args, "--require-ready"]) == 1
    broken = json.loads(manifest_path.read_text())
    broken["candidates"][0]["head_sha"] = "f" * 40
    manifest_path.write_text(json.dumps(broken))
    assert main(args) == 2


def test_shipped_candidate_manifest_is_valid_and_pins_separate_phase7_pr() -> None:
    path = ROOT / "docs/architecture/LAYOUT_INTEGRATION_2297_CANDIDATES.json"
    manifest = load_manifest(path)
    assert (
        manifest["integration_base_sha"] == "257be23b3982f85447412612335212ea27e51bb4"
    )
    by_id = {row["id"]: row for row in manifest["candidates"]}
    assert by_id["phase7-tooling-config-audit"]["pr"] == 2322
    assert isinstance(by_id["phase7-tooling-config-audit"]["observed_draft"], bool)
    assert by_id["phase7-golden-evaluator"]["pr"] == 2308
    assert manifest["consolidations"][0]["source_pr"] == 2319
