#!/usr/bin/env python3
"""DEPRECATED entrypoint — cross-repo clone watch merged into detect_new_duplicates.py (#1090).

বাংলা মন্তব্য (#1090): DEDUP_DETECT MERGE — দুই সমান্তরাল ইঞ্জিন একটিতে। এই ফাইল আর
স্বতন্ত্র বাস্তবায়ন নয়: detect_new_duplicates.py-এর `--scope cross-repo` চুক্তিতে
CLI-সামঞ্জস্য ডেলিগেট করে, আর পুরনো পাবলিক সারফেস (ফাংশন/ধ্রুবক) re-export করে —
ops-maintenance.yml ও deep-audit action-এর `--report-dir` ইনভোকেশন ও টেস্ট-ইমপোর্ট
অক্ষত থাকে। ফাইলটি মুছে ফেলার সিদ্ধান্ত landing-lane admin-এর (ব্রিজে deletion নেই)।
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import _repo_bootstrap  # noqa: F401  — repo-root import path SSOT (direct-run lane)
except ModuleNotFoundError:  # package-import lane: scripts/ci এখনো sys.path-এ নেই
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _repo_bootstrap  # noqa: F401

from scripts.ci.detect_new_duplicates import (  # noqa: E402
    DEFAULT_ALLOWLIST,
    DEFAULT_BASELINE,
    DEFAULT_PUBLIC_REPO,
    XR_DEFAULT_IGNORES,
    _ORG_RE,
    _clone_from_jscpd,
    _date_today,
    _get_json,
    _repo_and_rel,
    build_inventory,
    classify_pairs,
    diff_baseline,
    domain_of_pair,
    fetch_public_snapshot,
    load_allowlist,
    pair_allowed,
    render_summary_markdown,
    run_jscpd,
    snapshot_private,
    summarize_per_domain,
)

#: বাংলা: পুরনো মডিউলের DEFAULT_IGNORES ছিল cross-repo ignore string — পুরনো নাম অক্ষত।
DEFAULT_IGNORES = XR_DEFAULT_IGNORES

_DEPRECATION = (
    "[cross-repo-clones] DEPRECATED: engine merged into scripts/ci/detect_new_duplicates.py "
    "--scope cross-repo (Issue #1090); this shim delegates and will be deleted by the landing lane."
)


def main(argv: list[str] | None = None) -> int:
    # বাংলা: পুরনো CLI চুক্তি অক্ষত — argv None মানে sys.argv[1:] (parse_args-এর
    # ডিফল্ট); --scope cross-repo সেই effective argv-তেই স্প্লাইস হয়।
    print(_DEPRECATION, file=sys.stderr)
    effective = list(sys.argv[1:]) if argv is None else list(argv)
    from scripts.ci import detect_new_duplicates as _engine  # noqa: PLC0415 — shim-local
    return _engine.main(["--scope", "cross-repo", *effective])


if __name__ == "__main__":
    sys.exit(main())
