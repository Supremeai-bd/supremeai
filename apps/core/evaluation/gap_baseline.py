"""Architecture gap baseline generator (Phase 0)।

Tower-এর architecture_gaps tool যা পড়তে চায় তার analogue:
  architecture_gap_baseline.json — dead/unreachable ও floating module, duplicate,
  sys.path mutation-এর সংখ্যা। SupremeAI-তে বাস্তব জায়গা:
  ops/ci/architecture_gap_guardian.py → CI artifact (এখন অনুপস্থিত, এই pass-এ প্রমাণিত)

Ratchet নীতি (MODULE_MAP-এর মতো): baseline থেকে সংখ্যা বাড়লেই regression।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক। ২০২৬-১২-২৯ audit P1 triage: default ON — শুধু explicit "0/false/no/off" বন্ধ করে) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_GAP_BASELINE_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").strip().lower() not in ("0", "false", "no", "off")

import json
from collections import Counter
from pathlib import Path

from core.evaluation.repo_map import iter_python_files, parse_file

ENTRYPOINT_NAMES = {"main", "__main__", "manage", "app", "__init__"}


def analyze_gaps(root: str | Path) -> dict:
    root = Path(root)
    files = iter_python_files(root)

    basenames = Counter(p.name for p in files)
    duplicates = {name: c for name, c in basenames.most_common() if c > 1}

    # sys.path mutation গোনা (text scan — MODULE_MAP-এর মতো)
    sys_path_mutations = 0
    sys_path_files = 0
    imported_stems: set[str] = set()
    parsed = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="ignore")
        n = text.count("sys.path")
        if n:
            sys_path_mutations += n
            sys_path_files += 1
        fs = parse_file(p, root)
        parsed.append((p, fs))
        for imp in fs.imports:
            imported_stems.add(imp.split(".")[0])
            imported_stems.add(imp)
            for part in imp.split("."):
                imported_stems.add(part)

    # orphan = কোনো ফাইল import করে না + entrypoint নয় + নিজে __init__ নয়
    orphans: list[str] = []
    for p, _fs in parsed:
        if p.stem in ENTRYPOINT_NAMES:
            continue
        if p.stem not in imported_stems:
            orphans.append(str(p.relative_to(root)))

    return {
        "available": True,
        "root": str(root),
        "fileCount": len(files),
        "counts": {
            "duplicateBasenames": len(duplicates),
            "sysPathMutations": sys_path_mutations,
            "sysPathFiles": sys_path_files,
            "orphanModules": len(orphans),
        },
        "duplicateBasenames": dict(list(duplicates.items())[:50]),
        "orphanModulesSample": sorted(orphans)[:50],
        "generatedBy": "supremeai-adoption gaps (stdlib AST)",
    }


def write_baseline(root: str | Path, out_path: str | Path) -> dict:
    baseline = analyze_gaps(root)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(baseline, indent=1, ensure_ascii=False), encoding="utf-8")
    return baseline


def check_ratchet(new: dict, old: dict) -> list[str]:
    """নতুন baseline পুরনো baseline-এর চেয়ে খারাপ হলে regression তালিকা।"""
    regressions: list[str] = []
    for key in ("duplicateBasenames", "sysPathMutations", "orphanModules"):
        if new["counts"][key] > old["counts"].get(key, 0):
            regressions.append(f"{key}: {old['counts'].get(key,0)} -> {new['counts'][key]}")
    return regressions
