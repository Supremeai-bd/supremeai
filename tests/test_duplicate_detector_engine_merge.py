"""#1090 DEDUP_DETECT merge contract tests — offline, no network.

The single-engine contract: detect_new_duplicates.py hosts both scopes; the
legacy detect_cross_repo_duplicates entrypoint is a re-export shim whose public
surface is object-identical to the engine's.
"""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import detect_cross_repo_duplicates as shim  # noqa: E402
from scripts.ci import detect_new_duplicates as engine  # noqa: E402

_LEGACY_SURFACE = (
    "load_allowlist", "pair_allowed", "classify_pairs", "diff_baseline",
    "run_jscpd", "fetch_public_snapshot", "snapshot_private", "domain_of_pair",
    "summarize_per_domain", "build_inventory", "render_summary_markdown",
    "_clone_from_jscpd", "_repo_and_rel", "_get_json", "_date_today",
    "DEFAULT_PUBLIC_REPO", "DEFAULT_BASELINE", "DEFAULT_ALLOWLIST",
)


def test_shim_reexports_full_legacy_surface_object_identical():
    for name in _LEGACY_SURFACE:
        assert hasattr(shim, name), f"shim lost legacy name: {name}"
        assert getattr(shim, name) is getattr(engine, name), f"shim {name} is not the engine object"
    # বাংলা: পুরনো মডিউলের DEFAULT_IGNORES ছিল cross-repo ignore string — ইঞ্জিনে
    # XR_DEFAULT_IGNORES নামে বহন, shim-এ পুরনো নামেই থাকে।
    assert shim.DEFAULT_IGNORES is engine.XR_DEFAULT_IGNORES


def test_shim_main_delegates_to_cross_repo_scope():
    # org-refusal path proves the dispatch reached the cross-repo lane — offline, no network
    assert shim.main(["--public-repo", "not-our-org/rogue-repo"]) == 2


def test_engine_scope_flag_defaults():
    args = engine.parse_args(["--allow-missing-engine"])
    assert args.scope == "repo"          # old default behavior preserved
    assert args.max_new is None          # repo lane resolves None -> 0 (old default 0)
    xr_args = engine.parse_args(["--scope", "cross-repo"])
    assert xr_args.max_new is None       # report-only default preserved


def test_engine_repo_scope_resolves_max_new_zero():
    # বাংলা: পুরনো repo-গেট default max-new=0 চুক্তি — None-সেন্টিনেল থেকে রেজলভ হয়
    args = engine.parse_args([])
    assert args.max_new is None
    max_new = 0 if args.max_new is None else args.max_new
    assert max_new == 0


def test_injected_cross_repo_clone_is_new_pair_in_engine():
    # বাংলা: কৃত্রিম ক্লোন ইনজেকশন — classify + baseline-diff + allowlist তিন স্তরেই ধরা পড়ে
    item = {
        "firstFile": {"name": "public/functions/_lib/evil.ts", "start": 1, "end": 40},
        "secondFile": {"name": "main/gateway/rogue.py", "start": 5, "end": 44},
        "lines": 40, "tokens": 360, "format": "python",
    }
    clone = engine._clone_from_jscpd(item, "exact")
    pairs = engine.classify_pairs([clone])
    assert len(pairs) == 1
    assert (pairs[0]["repo_a"], pairs[0]["path_a"]) == ("supremeai", "gateway/rogue.py")
    assert engine.diff_baseline({"pairs": []}, pairs) == pairs  # empty baseline -> NEW
    empty, _ = engine.load_allowlist(Path("/nonexistent/allowlist.json"))
    assert not engine.pair_allowed(empty, "supremeai", "gateway/rogue.py",
                                   "supremeai-public", "functions/_lib/evil.ts")


def test_same_repo_pairs_stay_out_of_cross_scope():
    # বাংলা: same-repo জোড়া cross-স্কোপের এখতিয়ারে নেই — এক-ইঞ্জিন হলেও চুক্তি অক্ষত
    item = {
        "firstFile": {"name": "main/core/x.py", "start": 1, "end": 20},
        "secondFile": {"name": "main/core/y.py", "start": 2, "end": 21},
        "lines": 20, "tokens": 180, "format": "python",
    }
    assert engine.classify_pairs([engine._clone_from_jscpd(item, "exact")]) == []
