"""Composed public-root parity gate tests — migration plan §6.6/§6.7।

বাংলা মন্তব্য: pinned (PRIVATE_SHA, PUBLIC_SHA) pair-এ `compose(S, K) == P`
invariant — IN_SYNC / DRIFT / UNAVAILABLE তিন অবস্থাই সৎ, fail-closed।
Symlink দুই দিকে অভিন্ন হলেও parity কখনো green নয় — সেটিও এখানেই প্রমাণিত।
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ops"))

import check_public_composed_parity as cpp

ROOT = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit_all(repo: Path) -> None:
    _git(repo, "add", "-A", "-f")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")


def _head(repo: Path) -> str:
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def _repos(tmp_path: Path) -> tuple[Path, Path]:
    """Private (public-mirror + knowledge-inbox) ও composed-সমান Public root fixture।"""
    private, public = tmp_path / "private", tmp_path / "public"
    for repo in (private, public):
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")

    (private / "public-mirror" / "packages" / "contracts").mkdir(parents=True)
    (private / "public-mirror" / "packages" / "contracts" / "app.ts").write_text("export const a = 1;\n")
    (private / "public-mirror" / "README.md").write_text("mirror\n")
    (private / "knowledge-inbox" / "public").mkdir(parents=True)
    (private / "knowledge-inbox" / "public" / "pkt-1.json").write_text('{"agent_name":"bot"}\n')
    _commit_all(private)

    (public / "packages" / "contracts").mkdir(parents=True)
    (public / "packages" / "contracts" / "app.ts").write_text("export const a = 1;\n")
    (public / "README.md").write_text("mirror\n")
    (public / "knowledge-share").mkdir()
    (public / "knowledge-share" / "pkt-1.json").write_text('{"agent_name":"bot"}\n')
    _commit_all(public)
    return private, public


def _run(private: Path, public: Path, *extra: str) -> int:
    return cpp.main([
        "--private-dir", str(private),
        "--public-dir", str(public),
        "--private-sha", _head(private),
        "--public-sha", _head(public),
        *extra,
    ])


def test_composed_parity_in_sync_on_pinned_pair(tmp_path: Path) -> None:
    """S + knowledge-share→K == P হলে IN_SYNC (exit 0)।"""
    private, public = _repos(tmp_path)
    assert _run(private, public) == 0


def test_empty_k_omits_mount_when_public_has_no_knowledge_share(tmp_path: Path) -> None:
    """বাংলা: K না থাকলে knowledge-share entry omit — Public-ও খালি হলে IN_SYNC।"""
    private, public = _repos(tmp_path)
    shutil.rmtree(private / "knowledge-inbox")
    _commit_all(private)
    shutil.rmtree(public / "knowledge-share")
    _commit_all(public)
    assert _run(private, public) == 0


def test_public_extra_file_is_drift(tmp_path: Path) -> None:
    """বাংলা: unowned public root file = extra → DRIFT (exit 1)।"""
    private, public = _repos(tmp_path)
    (public / "rogue.ts").write_text("x\n")
    _commit_all(public)
    assert _run(private, public) == 1


def test_public_changed_blob_is_drift(tmp_path: Path) -> None:
    """বাংলা: একই path-এ ভিন্ন content → changed → DRIFT।"""
    private, public = _repos(tmp_path)
    (public / "packages" / "contracts" / "app.ts").write_text("export const a = 2;\n")
    _commit_all(public)
    assert _run(private, public) == 1


def test_mode_change_is_drift_even_with_identical_blob(tmp_path: Path) -> None:
    """বাংলা: একই blob, ভিন্ন file mode → mode_changed → DRIFT।"""
    private, public = _repos(tmp_path)
    (public / "README.md").chmod(0o755)
    _commit_all(public)
    assert _run(private, public) == 1


def test_missing_public_file_is_drift(tmp_path: Path) -> None:
    """বাংলা: expected compose-এ আছে কিন্তু public root-এ নেই → missing → DRIFT।"""
    private, public = _repos(tmp_path)
    (public / "README.md").unlink()
    _commit_all(public)
    assert _run(private, public) == 1


def test_studio_overlap_of_knowledge_mount_is_violation_drift(tmp_path: Path) -> None:
    """বাংলা: public-mirror-এর ভেতরে top-level knowledge-share = S/K overlap → DRIFT।"""
    private, public = _repos(tmp_path)
    (private / "public-mirror" / "knowledge-share").mkdir()
    (private / "public-mirror" / "knowledge-share" / "nested.json").write_text("{}\n")
    _commit_all(private)
    assert _run(private, public) == 1


def test_identical_symlink_on_both_sides_is_still_drift(tmp_path: Path) -> None:
    """বাংলা (fail-closed): দুই দিকে অভিন্ন symlink হলেও parity কখনো green নয়।"""
    private, public = _repos(tmp_path)
    (private / "public-mirror" / "link.json").symlink_to("README.md")
    _commit_all(private)
    (public / "link.json").symlink_to("README.md")
    _commit_all(public)
    assert _run(private, public) == 1


def test_missing_public_mirror_tree_is_unavailable_not_drift(tmp_path: Path) -> None:
    """বাংলা: private-এ public-mirror-ই নেই = compose করা যাচ্ছে না → UNAVAILABLE (exit 2)।"""
    private, public = _repos(tmp_path)
    shutil.rmtree(private / "public-mirror")
    _commit_all(private)
    assert _run(private, public) == 2


def test_public_dir_not_a_git_repo_is_unavailable(tmp_path: Path) -> None:
    """বাংলা: public checkout-ই নেই = সৎ UNAVAILABLE, ভান করা pass নয়।"""
    private, _public = _repos(tmp_path)
    empty = tmp_path / "not-a-repo"
    empty.mkdir()
    # বাংলা: non-repo-তে _head নয় — স্ক্রিপ্টের নিজের HEAD-default পাথই fail-closed হচ্ছে কি না দেখি।
    assert cpp.main([
        "--private-dir", str(private), "--public-dir", str(empty),
        "--private-sha", _head(private),
    ]) == 2


def test_pinned_public_sha_sees_old_tree_not_moving_head(tmp_path: Path) -> None:
    """বাংলা: pinned pair অপরিবর্তিত — public HEAD এগোলেও পুরনো pinned SHA-তে সেই পুরনো tree-ই যাচাই হয়।"""
    private, public = _repos(tmp_path)
    assert _run(private, public) == 0
    pinned_public = _head(public)
    (public / "rogue.ts").write_text("x\n")
    _commit_all(public)
    # pinned SHA দিয়ে চালালে এখনো IN_SYNC (verified immutable pair, moving head নয়)
    assert cpp.main([
        "--private-dir", str(private), "--public-dir", str(public),
        "--private-sha", _head(private), "--public-sha", pinned_public,
    ]) == 0
    # HEAD দিয়ে চালালে DRIFT
    assert _run(private, public) == 1


def test_json_report_carries_pinned_pair_and_counts(tmp_path: Path, capsys) -> None:
    """বাংলা: --json stdout-এ machine-readable রিপোর্ট — pinned pair ও drift গণনাসহ।"""
    private, public = _repos(tmp_path)
    (public / "rogue.ts").write_text("x\n")
    _commit_all(public)
    rc = _run(private, public, "--json")
    assert rc == 1
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["status"] == cpp.STATUS_DRIFT
    assert report["counts"]["extra"] == 1
    assert report["drift_paths"]["extra"] == ["rogue.ts"]
    assert len(report["private_sha"]) == 40 and len(report["public_sha"]) == 40
    assert set(report["trees"]) == {"S", "K", "E", "P"}
    assert report["trees"]["K"] is not None


def test_warn_only_returns_zero_on_drift_but_not_on_unavailable(tmp_path: Path) -> None:
    """বাংলা: --warn-only (PUBLIC_PARITY_FAIL_OPEN) DRIFT-এ exit 0; UNAVAILABLE তখনও exit 2।"""
    private, public = _repos(tmp_path)
    (public / "rogue.ts").write_text("x\n")
    _commit_all(public)
    assert _run(private, public, "--warn-only") == 0
    empty = tmp_path / "not-a-repo"
    empty.mkdir()
    assert cpp.main([
        "--private-dir", str(private), "--public-dir", str(empty),
        "--private-sha", _head(private), "--warn-only",
    ]) == 2


def test_cd_deploy_wires_parity_gate_before_pages_promotion() -> None:
    """বাংলা (wiring tripwire): §6.7 gate অবশ্যই Pages promotion-এর আগে, এবং কেবল
    সেটিকেই আটকাবে — edge worker deploy এই gate-এর অধীন নয়।"""
    text = (ROOT / ".github" / "workflows" / "_cd-deploy.yml").read_text(encoding="utf-8")
    job = text.split("\n  deploy-cloudflare:", 1)[1].split("\n  deploy-vercel:", 1)[0]
    assert "scripts/ops/check_public_composed_parity.py" in job
    assert "PUBLIC_PARITY_FAIL_OPEN" in job
    assert job.index("id: parity") < job.index("Build & Deploy Studio to Cloudflare Pages")
    pages = job.split("Build & Deploy Studio to Cloudflare Pages", 1)[1]
    assert "steps.parity.outputs.production_ok == 'true'" in pages
    # edge worker ধাপগুলো parity gate-এর আগে ও তার শর্তের বাইরে — অপরিবর্তিত
    assert "if: steps.cf_changes.outputs.keepwarm == 'true'" in job
    assert "if: steps.cf_changes.outputs.edge_gw == 'true'" in job
