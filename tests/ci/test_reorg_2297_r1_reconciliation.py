"""Guard #2297 Phase R1 reconciliation artifact integrity and non-approval status."""
# বাংলা মন্তব্য: এই টেস্ট নিশ্চিত করে R1 reconciliation JSON-টি প্রস্তাবনা (approval নয়),
# সব SHA/সংখ্যা ভেতর থেকে সামঞ্জস্যপূর্ণ, এবং রেফারেন্স করা রিপো পাথগুলো বাস্তবে বিদ্যমান।
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
R1_JSON = ROOT / "config/ci/reorg_2297_r1_reconciliation.json"
MANIFEST_JSON = ROOT / "config/ci/reorg_2297_ownership_manifest.json"
AUDIT_DOC = ROOT / "docs/audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md"

HEX40 = re.compile(r"^[0-9a-f]{40}$")
MD_LINK = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
VALID_DISPOSITIONS = {"retain", "canonicalize", "compatibility_shim", "approved_move", "defer"}


def _load_r1() -> dict:
    return json.loads(R1_JSON.read_text(encoding="utf-8"))


def _assert_repo_path_exists(rel_path: str, label: str) -> None:
    normalized = PurePosixPath(rel_path)
    assert not normalized.is_absolute() and ".." not in normalized.parts, (label, rel_path)
    assert (ROOT / normalized).exists(), (label, rel_path)


def test_r1_pinned_and_explicitly_not_an_approval():
    # বাংলা মন্তব্য: owner সিদ্ধান্ত (DEC-1..6) রেকর্ড হলেও unapproved surface/services move অনুমোদিত নয়।
    data = _load_r1()
    assert data["issue"] == 2297
    assert data["phase"] == "R8"
    assert data["status"] == "r1_r8_complete_with_scoped_holds"
    assert data["surface_and_services_approval"] == "not_approved_or_hold"
    assert data["sync_work"] == "excluded"
    assert HEX40.match(data["pinned_base"]["sha"])
    assert HEX40.match(data["pinned_base"]["previous_snapshot_sha"])
    assert HEX40.match(data["previous_manifest_ref"]["base_sha"])
    assert data["previous_manifest_ref"]["modified_in_r1"] is False

    manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    assert manifest["status"] == "proposal_only_no_ownership_or_surface_approval"

    decisions = {row["id"]: row for row in data["owner_decisions_required"]}
    assert set(decisions) == {"DEC-1", "DEC-2", "DEC-3", "DEC-4", "DEC-5", "DEC-6"}
    assert decisions["DEC-1"]["status"] == "completed_r3_r6"
    assert decisions["DEC-4"]["support_window_days"] == 30
    assert decisions["DEC-4"]["support_window_release_cycles"] == 2
    assert decisions["DEC-4"]["support_window_start"] == "2026-12-15"
    assert decisions["DEC-4"]["support_window_end"] == "2027-01-14"
    assert decisions["DEC-5"]["status"] == "hold"
    assert decisions["DEC-6"]["status"] == "completed"
    cleanup = data["branch_cleanup_dec6"]
    assert cleanup["deleted_count"] == len(cleanup["deleted_branches"]) == 13
    assert cleanup["remaining_count"] == 5
    for row in decisions.values():
        assert row["decided_by"] == "owner"
        assert row["decided_date"] == "2026-12-15"

    clusters = {row["id"]: row for row in data["remaining_candidate_dispositions"]}
    knowledge = clusters["cluster-knowledge-indexing"]
    assert len(knowledge["completed_in_r3_1a"]) == 3
    assert set(knowledge["completed_in_r3_1b"]) == {"apps/core/unified_memory.py", "apps/core/embeddings.py"}
    assert knowledge["candidates"] == {}
    routing = clusters["cluster-routing-orchestration"]
    routing_done = (
        routing["completed_in_r3_2a"]
        + routing["completed_in_r3_2b"]
        + routing["completed_in_r3_2c_i"]
        + routing["completed_in_r3_2c_ii"]
    )
    assert len(routing_done) == 7 and routing["candidates"] == {}
    sec = clusters["cluster-security-mcp"]
    assert len(sec["completed_in_r3_3a"]) == 4
    assert len(sec["completed_in_r3_3b_i"] + sec["completed_in_r3_3b_ii"]) == 5
    assert set(sec["candidates"]) == {
        "apps/core/secret_utils.py",
        "apps/core/secret_policy.py",
        "apps/core/url_policy.py",
        "apps/core/firebase_auth.py",
    }
    assert data["boundary_guard_findings"]["flagged_relocated_surfaces"] == []
    assert data["boundary_guard_findings"]["flagged_root_targets"] == []
    assert data["r4_compatibility_lifecycle"]["shims_deleted"] == 0
    assert data["r5_runtime_matrix"]["services_dir_created"] is False
    assert data["r6_tooling_config_audit"]["github_root_preserved"] is True


def test_surviving_branches_are_unique_pinned_and_reference_valid_risks():
    # বাংলা মন্তব্য: ১৮টি surviving branch-এর SHA, ঝুঁকি-আইডি ও স্ট্যাটাস যাচাই।
    data = _load_r1()
    branches = data["surviving_branches"]
    risk_ids = set(data["regression_risk_catalog"].keys())
    assert len(branches) == 18
    assert len({row["branch"] for row in branches}) == 18
    for row in branches:
        assert row["branch"].startswith("agent/") and "2297" in row["branch"]
        assert HEX40.match(row["tip_sha"]), row["branch"]
        assert HEX40.match(row["merge_base_sha"]), row["branch"]
        assert row["commits"] >= 0
        assert set(row["risk_ids"]).issubset(risk_ids), (row["branch"], row["risk_ids"])

    for pr in data["merged_2297_prs"]:
        assert HEX40.match(pr["sha"]), pr["pr"]
    for rem in data["deduplicated_remaining_diffs"]:
        assert HEX40.match(rem["tip_sha"]), rem["id"]


def test_already_relocated_map_and_core_partition_are_consistent():
    # বাংলা মন্তব্য: `core/` রুট বিভাজনের যোগফল ১৪০ এবং সব canonical পাথ বিদ্যমান থাকতে হবে।
    data = _load_r1()
    part = data["core_root_py_partition"]
    assert (
        part["sys_modules_aliases"]
        + part["reexport_or_entrypoint_facades"]
        + part["special_init_conftest_version"]
        + part["non_facade_implementations"]
        == part["total_tracked"]
    )
    rows = data["already_relocated_map"]
    assert sum(1 for r in rows if r["kind"] == "sys_modules_alias") == part["sys_modules_aliases"]
    assert (
        sum(
            1
            for r in rows
            if r["kind"] in {"reexport_facade", "deprecated_lazy_facade", "asgi_entrypoint_facade"}
        )
        == part["reexport_or_entrypoint_facades"]
    )
    for row in rows:
        assert row["disposition"] in VALID_DISPOSITIONS and row["disposition"] != "approved_move"
        _assert_repo_path_exists(row["canonical"], row["legacy"])
        if not row.get("legacy_removed"):
            _assert_repo_path_exists(row["legacy"], row["canonical"])


def test_dispositions_never_claim_unilateral_approval_and_paths_exist():
    # বাংলা মন্তব্য: কোন candidate move একতরফাভাবে approved নয়; সব evidence ও generated পাথ বৈধ।
    data = _load_r1()
    for row in data["remaining_candidate_dispositions"]:
        assert row["disposition"] in VALID_DISPOSITIONS
        assert row["disposition"] != "approved_move", row["id"]
        assert row["approval_state"] != "approved", row["id"]
        if "current" in row:
            _assert_repo_path_exists(row["current"], row["id"])
        for ev in row.get("evidence", []):
            _assert_repo_path_exists(ev, row["id"])
        for mod_path in row.get("candidates", {}):
            _assert_repo_path_exists(mod_path, row["id"])

    for art in data["generated_artifacts_inventory"]:
        for key in ("artifact", "source_of_truth", "generator"):
            _assert_repo_path_exists(art[key], f"{art['artifact']}:{key}")


def test_audit_doc_links_resolve_and_have_no_file_uris():
    # বাংলা মন্তব্য: অডিট নথিতে কোনো file:/// URI নেই এবং সব আপেক্ষিক লিংক রিপোর ভেতরে মেলে।
    text = AUDIT_DOC.read_text(encoding="utf-8")
    assert "file:///" not in text
    assert "\r" not in text
    for target in MD_LINK.findall(text):
        if "://" in target or target.startswith("mailto:"):
            continue
        resolved = (AUDIT_DOC.parent / target).resolve()
        assert resolved.is_relative_to(ROOT) and resolved.exists(), target
