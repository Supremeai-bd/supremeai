"""Mirror correctness: duplicate pairs must be justified, copies must be exact.

বাংলা: এখানে দুটো আলাদা প্রশ্ন আছে — (১) baseline-এ থাকা जोड़ा সত্যিই ন্যায্য কি
না (Batch 3a), আর (২) `public-mirror/` byte-সমান থাকতে পারে কি না (Batch 3b,
যেখানে LFS filter হস্তক্ষেপ করত)।
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# ── Batch 3a: an unexplained duplicate must not be silently "known" ──────────


def _cls_module():
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import detect_new_duplicates as dnd

    return dnd


def test_baseline_pair_with_no_allowlist_is_unexplained() -> None:
    """Being in the baseline only means "old", never "justified".

    Measured on main before this: 5 of 10 cross-repo pairs had no allowlist
    entry, including duplicated security primitives. `diff_baseline` treats
    them as known, so nothing ever asked who guards them.
    """
    dnd = _cls_module()
    baseline = {
        "pairs": [
            {"repo_a": "supremeai", "path_a": "a.ts", "repo_b": "supremeai-public",
             "path_b": "b.ts", "kind": "exact", "lines": 10}
        ]
    }
    result = dnd.classify_baseline(baseline, [])
    assert [r["classification"] for r in result] == ["unexplained"]
    assert len(dnd.unexplained_pairs(baseline, [])) == 1


def test_baseline_pair_covered_by_allowlist_is_intentional() -> None:
    dnd = _cls_module()
    baseline = {
        "pairs": [
            {"repo_a": "supremeai", "path_a": "x.py", "repo_b": "supremeai-public",
             "path_b": "x.py", "kind": "exact", "lines": 5}
        ]
    }
    entries = [{"glob": "supremeai-public:x.py", "expiry": "2099-01-01", "reason": "declared"}]
    result = dnd.classify_baseline(baseline, entries)
    assert result[0]["classification"] == "intentional"


def test_debt_classification_is_preserved_not_flattened() -> None:
    """Debt must stay visibly debt -- calling it 'intentional' hides real work.

    The edge-runtime duplicates are parallel implementations, not a shared
    module, so marking them intentional would let them live forever.
    """
    dnd = _cls_module()
    baseline = {
        "pairs": [
            {"repo_a": "supremeai", "path_a": "e.ts", "repo_b": "supremeai-public",
             "path_b": "e.ts", "kind": "exact", "lines": 10}
        ]
    }
    entries = [{
        "glob": "supremeai:e.ts", "expiry": "2099-01-01",
        "classification": "debt", "reason": "two implementations",
    }]
    assert dnd.classify_baseline(baseline, entries)[0]["classification"] == "debt"


def test_expired_allowlist_entry_becomes_unexplained() -> None:
    """Debt escalates on its own date -- no manual cleanup step required."""
    dnd = _cls_module()
    baseline = {
        "pairs": [
            {"repo_a": "supremeai", "path_a": "e.ts", "repo_b": "supremeai-public",
             "path_b": "e.ts", "kind": "exact", "lines": 10}
        ]
    }
    entries = [{"glob": "supremeai:e.ts", "expiry": "2020-01-01", "reason": "old"}]
    result = dnd.classify_baseline(baseline, entries)
    assert result[0]["classification"] == "unexplained"
    assert "EXPIRED" in result[0]["reason"]


def test_every_committed_baseline_pair_is_classified() -> None:
    """Live check: the shipped baseline must have no unexplained pair."""
    import json as _json

    from pathlib import Path

    dnd = _cls_module()
    base = _json.loads((ROOT / "scripts" / "ci" / "cross_repo_clone_baseline.json").read_text(encoding="utf-8"))
    entries, _expired = dnd.load_allowlist(ROOT / "scripts" / "ci" / "cross_repo_clone_allowlist.json")
    unexplained = dnd.unexplained_pairs(base, entries)
    assert unexplained == [], f"{len(unexplained)} baseline pair(s) have no allowlist entry"


# ── Batch 3b: the mirror must not be LFS-filtered ────────────────────────────
def test_public_mirror_is_exempt_from_git_filters() -> None:
    """public-mirror/ is transport, not storage.

    Without the exemption, `*.png filter=lfs` from the global rules converts
    public's real binaries into pointers on commit here. public_mirror_sync
    refuses to push an unverifiable pointer, so a sync would either refuse
    forever or repair one side with a pointer. Byte-equality is also the
    loop-guard invariant, and a filter that rewrites bytes breaks it silently.

    Measured when this was added: 63 *.png inside public-mirror/ were already
    pointers (this clone has no LFS filter), i.e. they were being compared and
    transported as opaque files by luck rather than by design.
    """
    import subprocess

    result = subprocess.run(
        ["git", "check-attr", "filter", "diff", "text", "--", "public-mirror/public/pwa-192x192.png"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    # 'unset' == attribute explicitly disabled for the path; 'unspecified' means
    # no .gitattributes rule applies, which also works but is weaker.
    for line in result.stdout.splitlines():
        assert "unset" in line or "unspecified" in line, line
    assert "filter: lfs" not in result.stdout, "public-mirror must never be LFS-filtered"
