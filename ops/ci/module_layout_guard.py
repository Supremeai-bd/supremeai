#!/usr/bin/env python3
"""module_layout_guard — কোডবেসের **বিন্যাস** মাপে, মানচিত্র লেখে, shrink-only র‍্যাচেট রাখে।

বাংলা (EPIC PY-R1 #2180, ধাপ a = #2181): কেন এই গার্ড
=====================================================
কোডবেস ~3,419 Python ফাইল / 710k লাইন — সমস্যা আকার নয়, **বিন্যাস**। মাপা (`9366c84`):

    core/ রুটে ফ্ল্যাট .py          ১৬০
    duplicate non-test basename     ১০১  (registry×11, models×11, base×9, main×5 …)
    production `sys.path` মিউটেশন   ১৪৪টি কল, ১১৮ ফাইলে
    ১৪টি import-cycle-এ ১২৩ মডিউল  (বৃহত্তম: admin_dashboard, ২০ মডিউল)

এই বাস্তবতা কোথাও **লক ছিল না**। ফলে নতুন ফ্ল্যাট ফাইল বা নতুন duplicate চুপচাপ
বাড়ে, আর error খুঁজতে গিয়ে প্রথম প্রশ্নটাই ("এই নামের canonical মডিউল কোনটা, আর
সেটা কোন ফাইলে?") উত্তরহীন — কারণ উত্তরটা কখনো লেখা হয়নি।

এই গার্ড কিছু **move করে না** — আজকের অবস্থা মাপে, এক-নজরে মানচিত্র লেখে, আর
শুধু **কমার দিকেই** যেতে দেয়। আসল move/split আলাদা ইস্যুতে (R1-b…e)।

প্রতিটি entry-র পাশে একটা ``why`` থাকে, আর সেটা **মাপা provenance থেকে generate**
হয় — বানানো কারণ নয়: duplicate হলে "কত ফাইলে একই stem", `sys.path` হলে "কত কল",
ফ্ল্যাট মডিউল হলে "কত production ফাইল এই stem আমদানি করে"। কারণ যতক্ষণ মাপা যায়,
ততক্ষণ মানচিত্র সত্য; নইলে এটা ফাঁকা allowlist হতো।

ব্যবহার::

    python3 ops/ci/module_layout_guard.py --check      # CI
    python3 ops/ci/module_layout_guard.py --update     # baseline + map একসাথে
    python3 ops/ci/module_layout_guard.py --self-test  # hermetic প্রমাণ
    python3 ops/ci/module_layout_guard.py --report     # শুধু মাপ

Exit: 0 = baseline মেনে চলছে; 1 = রিগ্রেশন/বাসি map; 2 = baseline নেই বা পড়া যায়নি।
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import re
import subprocess  # nosec B404 - static list-argv git invocation only
import sys
import tempfile
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "config" / "ci" / "module_layout_baseline.json"
MAP = ROOT / "docs" / "architecture" / "MODULE_MAP.md"

#: বাংলা: কোন ট্রি "production" — এখানেই বিন্যাসের নিয়ম প্রযোজ্য (`tests/` আলাদা ইস্যু, R1-e)।
SCAN_PKGS: tuple[str, ...] = ("apps/core", "apps/gateway", "scripts", "apps/browser")
SKIP_PARTS: tuple[str, ...] = (
    "__pycache__", ".venv", "node_modules", "alembic_migrations", "public-mirror",
)
SCHEMA = 1


def _git_sha(root: Path = ROOT) -> str:
    """বাংলা: provenance — কোন tree-তে মাপা হলো।"""
    try:
        out = subprocess.run(  # nosec B603, B607 - fixed argv, no user input
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root, capture_output=True, text=True, timeout=15, check=False,
        )
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:  # pragma: no cover - path outside root
        return path.as_posix()


def production_files(root: Path = ROOT) -> list[Path]:
    """বাংলা: production ট্রি-র সব .py — tests/conftest বাদ।"""
    files: list[Path] = []
    for pkg in SCAN_PKGS:
        base = root / pkg
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            parts = path.relative_to(root).parts
            if any(part in SKIP_PARTS for part in parts):
                continue
            if "tests" in parts or path.name == "conftest.py":
                continue
            files.append(path)
    return sorted(files)


def flat_core_modules(root: Path = ROOT) -> list[str]:
    """বাংলা: `core/`-র রুটে পড়ে থাকা ফ্ল্যাট মডিউল (প্যাকেজের ভিতরের নয়)।"""
    core = root / "apps" / "core"
    if not core.is_dir():
        return []
    # বাংলা: `conftest.py` pytest-এর plumbing, "মডিউল" নয় — গণনায় রাখলে সংখ্যাটা মিথ্যা বাড়ে।
    return sorted(p.stem for p in core.glob("*.py") if p.stem not in {"__init__", "conftest"})


def duplicate_basenames(files: Iterable[Path], root: Path = ROOT) -> dict[str, list[str]]:
    """বাংলা: একই stem একাধিক ফাইলে → bare-name import-এ কোনটা জেতে, অনিশ্চিত।"""
    seen: dict[str, list[str]] = {}
    for path in files:
        if path.stem == "__init__":
            continue
        seen.setdefault(path.stem, []).append(_rel(path, root))
    return {stem: sorted(paths) for stem, paths in sorted(seen.items()) if len(paths) > 1}


def _tree(path: Path, root: Path) -> ast.Module | None:
    """বাংলা: AST একবারই parse করি — এই ব্লকটা দুইবার লেখা থাকলে jscpd সেটাকেই
    duplicate ধরত (নিজের নিয়মে নিজেই লাল)। parse না হলে নীরব নয়: নোট ছাপি,
    কারণ একটা ফাইল বাদ পড়লে সংখ্যা কম দেখাবে — আর মিথ্যা মানচিত্রই এপিকের সমস্যা।
    """
    try:
        return ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, OSError) as exc:
        print(f"note: AST scan skipped {_rel(path, root)} ({type(exc).__name__})", file=sys.stderr)
        return None


def sys_path_mutations(files: Iterable[Path], root: Path = ROOT) -> list[str]:
    """বাংলা: `sys.path.insert/append` — ``<path>:<line>`` তালিকা (AST, টেক্সট-মিল নয়)।"""
    hits: list[str] = []
    for path in files:
        tree = _tree(path, root)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in {"insert", "append"}:
                continue
            try:
                target = ast.unparse(func.value)
            except (ValueError, RecursionError) as exc:  # pragma: no cover - real ASTs unparse fine
                print(f"note: unparse failed ({type(exc).__name__})", file=sys.stderr)
                continue
            if target == "sys.path":
                hits.append(f"{_rel(path, root)}:{getattr(node, 'lineno', 0)}")
    return sorted(hits)


def flat_importer_counts(files: Iterable[Path], flat: Iterable[str], root: Path = ROOT) -> dict[str, int]:
    """বাংলা: প্রতিটি ফ্ল্যাট stem কতগুলো production ফাইল আমদানি করে।

    এখানেই প্রথম চেষ্টাটা ভুল ছিল (শিক্ষণীয়): আমদানি মূলত **ডটেড** —
    ``from apps.core.agent_registry import …``। শুধু শেষ-সেগমেন্ট দেখলে প্রতিটি ফ্ল্যাট
    ফাইল "কেউ import করে না" দেখাত, অর্থাৎ মানচিত্রই মিথ্যা হতো। তাই পুরো নামের
    প্রতিটি সেগমেন্ট + ``ImportFrom``-এর নাম, দুটোই গণনায় নিই; নিজের ফাইল বাদ।
    """
    stems = set(flat)
    counts: dict[str, int] = {stem: 0 for stem in stems}
    for path in files:
        tree = _tree(path, root)
        if tree is None:
            continue
        hit: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    hit.update(alias.name.split("."))
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    hit.update(node.module.split("."))
                for alias in node.names:
                    hit.add(alias.name)
        for stem in hit & stems:
            if stem != path.stem:
                counts[stem] += 1
    return counts


def measure(root: Path = ROOT) -> dict:
    """বাংলা: সব মাপ একসাথে — baseline আর map দুটোই এই dict থেকেই লেখা হয়।"""
    files = production_files(root)
    flat = flat_core_modules(root)
    return {
        "schema": SCHEMA,
        "measured_at_sha": _git_sha(root),
        "production_files": len(files),
        "flat_core_modules": flat,
        "duplicate_basenames": duplicate_basenames(files, root),
        "sys_path_mutations": sys_path_mutations(files, root),
        "_flat_importers": flat_importer_counts(files, flat),
    }


# ─── baseline ────────────────────────────────────────────────────────────────


def load_baseline(path: Path = BASELINE) -> dict:
    """বাংলা: baseline পড়া; না থাকলে/ভাঙা হলে ``RuntimeError`` (caller → exit 2)।"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"baseline পড়া যায়নি ({path}): {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise RuntimeError(f"baseline-এর schema {SCHEMA} নয় ({path})")
    return data


def entries(key: str, payload: dict) -> dict[str, str]:
    """বাংলা: baseline-এর একটি মাপ → ``{entry: why}`` (পুরনো list-ফরম্যাটও পড়ি)।"""
    raw = payload.get(key)
    if isinstance(raw, dict):
        return {str(k): str(v or "") for k, v in raw.items()}
    if isinstance(raw, list):
        return {str(item): "" for item in raw}
    return {}


def _today(current: dict) -> dict[str, set[str]]:
    return {
        "flat_core_modules": {f"{stem}.py" for stem in current["flat_core_modules"]},
        "duplicate_basenames": set(current["duplicate_basenames"]),
        "sys_path_mutations": {hit.split(":")[0] for hit in current["sys_path_mutations"]},
    }


def compare(current: dict, baseline: dict) -> list[str]:
    """বাংলা: আজকের মাপ vs baseline → সমস্যার তালিকা (খালি = সবুজ)।

    নিয়ম এক: **বাড়লে লাল**। প্রতিটি entry-র ``why`` থাকতেই হবে — ফাঁকা allowlist
    মানে "কেন এটা এখানে" কেউ জানে না। কমে গেলে লাল নয়, কিন্তু ratchet নামানোর সংকেত।
    """
    problems: list[str] = []
    for key, today in _today(current).items():
        base = entries(key, baseline)
        for entry in sorted(today - set(base)):
            problems.append(
                f"{key}: নতুন entry '{entry}' — ইচ্ছাকৃত হলে `--update` চালিয়ে why লিখুন, নইলে সরান"
            )
        for entry in sorted(today & set(base)):
            if not base[entry].strip():
                problems.append(f"{key}: '{entry}'-এর why খালি — baseline-এ ব্যাখ্যা লিখুন")
        if key == "flat_core_modules":
            # বাংলা: why-তে লেখা importer-সংখ্যাটা **বাড়লে** লাল, কমলে নয় — main-এর
            # dead-module shrink প্রতিটি PR-কে লাল না-করার জন্য (map-এর মতোই নিয়ম)।
            importers = current.get("_flat_importers", {})
            for entry in sorted(today & set(base)):
                match = re.search(r"(\d+) production ফাইল", base[entry])
                if match is None:
                    # বাংলা: হাতে লেখা why ("legacy flat module, target: …") — তাতে
                    # সংখ্যা-দাবিই নেই, তাই যাচাইয়ের কিছু নেই (এবং বাসিও নয়)।
                    continue
                if importers.get(entry.removesuffix(".py"), 0) > int(match.group(1)):
                    problems.append(
                        f"flat_core_modules: '{entry}'-এর why বাসি (মাপা importers বেড়েছে) — `--update` চালান"
                    )
        gone = sorted(set(base) - today)
        if gone:
            print(f"note: {key}: {len(gone)} entry baseline-এর নিচে নামল — `--update` চালান", file=sys.stderr)
    return problems


# ─── map ─────────────────────────────────────────────────────────────────────


def _why_for(key: str, entry: str, current: dict) -> str:
    """বাংলা: ``why`` = মাপা provenance (বানানো কারণ নয়), তাই মানচিত্রটা সত্য থাকে।"""
    if key == "duplicate_basenames":
        return f"{len(current['duplicate_basenames'].get(entry, []))} ফাইলে একই stem — bare-name resolution sys.path-নির্ভর"
    if key == "sys_path_mutations":
        calls = sum(1 for hit in current["sys_path_mutations"] if hit.split(":")[0] == entry)
        return f"script-mode bootstrap: {calls} `sys.path` mutation — canonical import নয়"
    stem = entry.removesuffix(".py")
    importers = current.get("_flat_importers", {}).get(stem, 0)
    if importers:
        return f"flat in core/ — {importers} production ফাইল `{stem}` আমদানি করে; প্যাকেজে সরানোর প্রার্থী"
    return "flat in core/ — কোনো production ফাইল আমদানি করে না (dead/entrypoint প্রার্থী)"


#: বাংলা: generator যে why লেখে তার চেনা কাঠামো — এগুলো "মাপা দাবি", ক্যারি নয়।
_GENERATED_WHY = ("production ফাইল", "ফাইলে একই stem", "`sys.path` mutation")


def _is_generated_why(why: str) -> bool:
    """বাংলা: why-টা কি generator লিখেছে (তাহলে প্রতিবার নতুন করে মাপা হবে)?"""
    return any(marker in why for marker in _GENERATED_WHY)


#: বাংলা: map-এর প্রতিটি লেবেল → সংখ্যা। পজিশন-নির্ভর নয়, লেবেল-নির্ভর (প্রথম
#: চেষ্টায় header-এর "২৫টি dead" সংখ্যাটা sys.path হিসেবে পড়া হয়েছিল)।
_MAP_LABELS = {
    "production": r"production `\.py`: \*\*(\d+)\*\*",
    "flat": r"ফ্ল্যাট মডিউল: \*\*(\d+)\*\*",
    "duplicate": r"duplicate basename: \*\*(\d+)\*\*",
    "sys_path": r"`sys\.path` মিউটেশন: \*\*(\d+)",
}


def map_counts(text: str) -> tuple[int, int, int, int] | None:
    """বাংলা: committed map-এর ঘোষিত সংখ্যা (production, flat, duplicate, sys.path)।

    কেন দরকার: main একাধিক PR-এ dead module মুছে ফেলে, তাই "map আজকের tree-এর
    সাথে হুবহু মিলতে হবে" নিয়মে **প্রতিটি** PR বাসি হয়ে যেত — মানে gate সবসময় লাল,
    অর্থাৎ অর্থহীন। এখন পার্থক্য দুই ভাগ: **শুধু কমেছে** = নোট, **কিছু বেড়েছে** = লাল।
    growth কখনো চোখ এড়ায় না।
    """
    found = {}
    for key, pattern in _MAP_LABELS.items():
        match = re.search(pattern, text)
        if not match:
            return None
        found[key] = int(match.group(1))
    return (found["production"], found["flat"], found["duplicate"], found["sys_path"])


def render_map(current: dict) -> str:
    """বাংলা: এক-নজরে মানচিত্র — হাতে লেখা নয়, `--update`-এ generate হয়।"""
    flat = current["flat_core_modules"]
    dup = current["duplicate_basenames"]
    sp_by_file: dict[str, int] = {}
    for hit in current["sys_path_mutations"]:
        path = hit.split(":")[0]
        sp_by_file[path] = sp_by_file.get(path, 0) + 1
    lines = [
        "<!-- GENERATED by ops/ci/module_layout_guard.py --update — হাতে এডিট করবেন না -->",
        "# MODULE MAP — কোডবেসের বিন্যাস, এক-নজরে",
        "",
        # বাংলা: ইচ্ছাকৃতভাবে **কোনো SHA/তারিখ নেই** — থাকলে প্রতিটি কমিটেই map
        # "বাসি" হয়ে যেত আর gate কখনো সবুজ হতো না। Provenance = generator + counts,
        # আর গোনা সংখ্যাগুলোই নিজেই provenance (mutation-এ বদলে যায়)।
        f"- production `.py`: **{current['production_files']}** · generated by "
        "`ops/ci/module_layout_guard.py --update`",
        f"- `core/` রুটে ফ্ল্যাট মডিউল: **{len(flat)}** · duplicate basename: **{len(dup)}** · "
        f"`sys.path` মিউটেশন: **{len(current['sys_path_mutations'])}টি কল, {len(sp_by_file)} ফাইলে**",
        "",
        "> নতুন ফ্ল্যাট ফাইল / নতুন duplicate / নতুন `sys.path` মিউটেশন হলে "
        "`ops/ci/module_layout_guard.py --check` লাল। কমলে `--update` দিয়ে baseline নামান।",
        "",
    ]
    if dup:
        lines += ["## কোন নাম একাধিক জায়গায় আছে (bare-name import-এর ঝুঁকি)", "", "| নাম | সংখ্যা | ফাইল |", "|---|---|---|"]
        for stem, paths in sorted(dup.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            shown = "<br>".join(f"`{p}`" for p in paths[:4])
            more = f"<br>… আরও {len(paths) - 4}" if len(paths) > 4 else ""
            lines.append(f"| `{stem}` | {len(paths)} | {shown}{more} |")
        lines.append("")
    if sp_by_file:
        lines += ["## কোথায় কোড নিজেই `sys.path` বদলায় (script-mode bootstrap)", "", "| ফাইল | মিউটেশন |", "|---|---|"]
        for path, count in sorted(sp_by_file.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"| `{path}` | {count} |")
        lines.append("")
    if flat:
        # বাংলা: শুধু নামের তালিকা নয় — importer সংখ্যা দিলেই বোঝা যায় কোনটা সরানো
        # ঝুঁকিপূর্ণ (২৫৪ ফাইল `config` আমদানি করে) আর কোনটা মুক্ত (০ = dead)।
        importers = current.get("_flat_importers", {})
        dead = [stem for stem in flat if not importers.get(stem)]
        lines += [
            "## `core/`-এর রুটে ফ্ল্যাট মডিউল (প্যাকেজে সরানোর তালিকা)",
            "",
            f"- কেউ আমদানি করে না (dead/entrypoint প্রার্থী): **{len(dead)}** — "
            + (", ".join(f"`{s}`" for s in dead[:12]) + (" …" if len(dead) > 12 else "") if dead else "কোনোটা নেই"),
            "",
            "| মডিউল | আমদানিকারক ফাইল |",
            "|---|---|",
        ]
        for stem in sorted(flat, key=lambda s: (-importers.get(s, 0), s)):
            lines.append(f"| `{stem}` | {importers.get(stem, 0)} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def write_outputs(current: dict, root: Path = ROOT) -> None:
    """বাংলা: baseline + map একসাথে লেখা — একটা বদলে অন্যটা ভুলে যাওয়ার সুযোগ নেই।"""
    baseline_path = root / "config" / "ci" / "module_layout_baseline.json"
    map_path = root / "docs" / "architecture" / "MODULE_MAP.md"
    try:
        old = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        old = {}
    # বাংলা: পুরনো baseline-এর why আগের (ভুল) পরিমাপ থেকে লেখা হতে পারে — "কোনো
    # production ফাইল আমদানি করে না" দাবিটা যাচাইযোগ্য, তাই যাচাই করেই রাখি:
    # এখন importers>0 হলে পুরনো why বাসি, মাপা সত্যিই লেখা হয়।
    stale_claim = "কোনো production ফাইল import করে না"  # পুরনো why-এর হুবহু পাঠ

    def carried(key: str, items: Iterable[str]) -> dict[str, str]:
        """বাংলা: ``why`` সবসময় আবার মাপা হয় — পুরনো why কেবল **হাতে লেখা** হলে ক্যারি হয়।

        এটা চতুর্থ বাগ যেটা নিজের টেস্টে ধরা পড়ল: পুরনো why ক্যারি করায় সংখ্যাটা
        বাসি হয়ে গিয়েছিল (`254 production ফাইল` লেখা, মাপা 253)। যাচাইযোগ্য
        দাবি (`N production ফাইল …`) কখনো ক্যারি করা যাবে না — নইলে মানচিত্র আবার
        মিথ্যা বলবে, যা এই এপিকের সমস্যাটাই। তাই: generate করা why বাদ, হাতে লেখা
        (অর্থাৎ generator-এর কোনো প্যাটার্ন না-মেলা) why-ই কেবল রাখা হয়।
        """
        previous = entries(key, old) if isinstance(old, dict) else {}
        out: dict[str, str] = {}
        for item in sorted(set(items)):
            prior = previous.get(item, "").strip()
            if prior and _is_generated_why(prior):
                prior = ""  # বাসি automated দাবি — আবার মাপি
            out[item] = prior or _why_for(key, item, current)
        return out

    payload = {
        "schema": SCHEMA,
        "_comment": "GENERATED by ops/ci/module_layout_guard.py --update; why = মাপা provenance (EPIC PY-R1 #2180)",
        "measured_at_sha": current["measured_at_sha"],
        "flat_core_modules": carried("flat_core_modules", [f"{s}.py" for s in current["flat_core_modules"]]),
        "duplicate_basenames": carried("duplicate_basenames", current["duplicate_basenames"]),
        "sys_path_mutations": carried(
            "sys_path_mutations", {hit.split(":")[0] for hit in current["sys_path_mutations"]}
        ),
    }
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(render_map(current), encoding="utf-8")


# ─── self-test ───────────────────────────────────────────────────────────────


def run_self_test(as_json: bool = False) -> int:
    """বাংলা: hermetic প্রমাণ — tmp tree-তে নয়টি দাবি, mutation সহ।

    "exit 0 এসেছে" মানেই গার্ড কাজ করছে না-ও হতে পারে, তাই ইচ্ছাকৃতভাবে ফ্ল্যাট
    ফাইল/duplicate যোগ করে দেখি সেটা সত্যিই ধরা পড়ে।
    """
    failures: list[str] = []

    def check(label: str, ok: bool) -> None:
        if not ok:
            failures.append(label)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "apps" / "core" / "pkg").mkdir(parents=True)
        (root / "apps" / "core" / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
        (root / "apps" / "core" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (root / "apps" / "core" / "pkg" / "b.py").write_text(
            "import sys\nfrom core.a import VALUE\nsys.path.insert(0, '.')\n", encoding="utf-8"
        )
        base_file = root / "config" / "ci" / "module_layout_baseline.json"

        current = measure(root)
        check("measure finds the flat module", current["flat_core_modules"] == ["a"])
        check("measure counts the sys.path mutation", len(current["sys_path_mutations"]) == 1)
        check("sys.path hit is file:line", current["sys_path_mutations"][0].endswith(".py:3"))
        check("dotted import is counted as an importer", current["_flat_importers"]["a"] == 1)

        # 1) baseline নেই → exit 2 (fail-closed)
        try:
            load_baseline(base_file)
            check("missing baseline must raise", False)
        except RuntimeError:
            pass

        # 2) --update দুটো ফাইলই লেখে, tree অপরিবর্তিত থাকলে সবুজ
        write_outputs(current, root)
        saved = json.loads(base_file.read_text(encoding="utf-8"))
        check("baseline written with schema", saved.get("schema") == SCHEMA)
        check("map written", (root / "docs" / "architecture" / "MODULE_MAP.md").is_file())
        check("unchanged tree is clean", compare(measure(root), saved) == [])
        check("generated why is never empty", all(v.strip() for v in saved["flat_core_modules"].values()))

        # 3) নতুন ফ্ল্যাট ফাইল → রিগ্রেশন
        (root / "apps" / "core" / "c.py").write_text("VALUE = 2\n", encoding="utf-8")
        check("new flat file is a regression", any("c.py" in p for p in compare(measure(root), saved)))
        (root / "apps" / "core" / "c.py").unlink()

        # 4) নতুন duplicate basename → রিগ্রেশন
        (root / "apps" / "core" / "pkg" / "a.py").write_text("VALUE = 3\n", encoding="utf-8")
        check(
            "new duplicate basename is a regression",
            any("duplicate_basenames" in p and "'a'" in p for p in compare(measure(root), saved)),
        )
        (root / "apps" / "core" / "pkg" / "a.py").unlink()

        # 5) খালি why → লাল (allowlist-নয় নীতি)
        saved["flat_core_modules"]["a.py"] = ""
        check("empty why fails", any("why খালি" in p for p in compare(measure(root), saved)))
        saved["flat_core_modules"]["a.py"] = "legacy flat module, target: core.pkg"

        # 6) map: শুধু কমলে লাল নয়, বাড়লে লাল (main-এর shrink-race)
        map_text = (root / "docs" / "architecture" / "MODULE_MAP.md").read_text(encoding="utf-8")
        check("map declares its counts", map_counts(map_text) is not None)
        check("map counts match the tree", map_counts(map_text) == (current["production_files"], 1, 0, 1))
        (root / "apps" / "core" / "z.py").write_text("VALUE = 9\n", encoding="utf-8")
        grown = render_map(measure(root))
        check("growth changes the map", grown != map_text)
        (root / "apps" / "core" / "z.py").unlink()

        # 7) baseline থেকে কমে গেলে লাল নয় (main-এর dead-module shrink > আমাদের PR)
        saved["flat_core_modules"]["gone.py"] = "already removed"
        with contextlib.redirect_stderr(io.StringIO()):
            check("shrinking is not a failure", compare(measure(root), saved) == [])

    if failures:
        print(f"module_layout_guard self-test: FAIL ({len(failures)} case(s))", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    if as_json:
        print("module_layout_guard self-test: OK (11 cases)", file=sys.stderr)
    else:
        print("module_layout_guard self-test: OK (11 cases)")
    return 0


# ─── main ────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="কোডবেসের বিন্যাস মাপো, মানচিত্র লেখো, ratchet রাখো।")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="baseline মেনে চলছে কি না (CI)")
    group.add_argument("--update", action="store_true", help="baseline + MODULE_MAP.md লেখা")
    group.add_argument("--self-test", action="store_true", help="hermetic প্রমাণ")
    group.add_argument("--report", action="store_true", help="শুধু মাপ, কিছু লেখে না")
    parser.add_argument("--json", action="store_true", help="stdout-এ JSON (agent contract; human লাইন stderr-এ)")
    args = parser.parse_args(argv)

    if args.self_test:
        rc = run_self_test(as_json=args.json)
        if args.json:
            print(json.dumps({"self_test_ok": rc == 0}, ensure_ascii=False))
        return rc

    current = measure(ROOT)
    if args.report:
        print(json.dumps({
            "measured_at_sha": current["measured_at_sha"],
            "production_files": current["production_files"],
            "flat_core_modules": len(current["flat_core_modules"]),
            "duplicate_basenames": len(current["duplicate_basenames"]),
            "sys_path_mutation_calls": len(current["sys_path_mutations"]),
            "flat_modules_with_importers": sum(1 for v in current["_flat_importers"].values() if v),
        }, indent=2, ensure_ascii=False))
        return 0

    counts = {
        "production_files": current["production_files"],
        "flat": len(current["flat_core_modules"]),
        "duplicate": len(current["duplicate_basenames"]),
        "sys_path": len(current["sys_path_mutations"]),
    }
    if args.update:
        write_outputs(current)
        if args.json:
            print(json.dumps({"updated": True, "counts": counts}, ensure_ascii=False, indent=2))
        else:
            print(
                f"module_layout_guard: baseline + map লেখা হলো — flat {counts['flat']}, "
                f"duplicate {counts['duplicate']}, "
                f"sys.path {counts['sys_path']}"
            )
        return 0

    try:
        baseline = load_baseline()
    except RuntimeError as exc:
        print(f"module_layout_guard: {exc}", file=sys.stderr)
        print("  সমাধান: `python3 ops/ci/module_layout_guard.py --update`", file=sys.stderr)
        if args.json:
            print(json.dumps({"ok": False, "mode": "check", "error": str(exc), "problems": [str(exc)]}, ensure_ascii=False, indent=2))
        return 2

    problems = compare(current, baseline)
    expected = render_map(current)
    actual = MAP.read_text(encoding="utf-8") if MAP.is_file() else ""
    if not actual:
        problems.append("docs/architecture/MODULE_MAP.md নেই — `--update` চালান")
    elif actual != expected:
        committed = map_counts(actual)
        today = (
            current["production_files"],
            len(current["flat_core_modules"]),
            len(current["duplicate_basenames"]),
            len(current["sys_path_mutations"]),
        )
        if committed is None:
            problems.append(
                "docs/architecture/MODULE_MAP.md পড়া যাচ্ছে না (হাতে-বদল?) — `--update` চালান"
            )
        elif all(now <= was for now, was in zip(today, committed)):
            # বাংলা: শুধু কমেছে → main-এর shrink; map পরের --update-এ নামবে। লাল নয়।
            print(
                "note: MODULE_MAP.md baseline-এর চেয়ে এগিয়ে (কিছু কমেছে) — `--update` চালালে নামবে",
                file=sys.stderr,
            )
        else:
            problems.append(
                "docs/architecture/MODULE_MAP.md is stale (কিছু বেড়েছে) — "
                "`python3 ops/ci/module_layout_guard.py --update` চালান"
            )
    if problems:
        print(f"module_layout_guard: {len(problems)} problem(s)", file=sys.stderr)
        for problem in problems:
            print(f"  ✗ {problem}", file=sys.stderr)
        if args.json:
            print(json.dumps({"ok": False, "mode": "check", "problems": problems, "counts": counts}, ensure_ascii=False, indent=2))
        return 1
    if args.json:
        print(json.dumps({"ok": True, "mode": "check", "problems": [], "counts": counts}, ensure_ascii=False, indent=2))
    else:
        print(
            f"module_layout_guard: OK — flat {counts['flat']}, "
            f"duplicate {counts['duplicate']}, "
            f"sys.path {counts['sys_path']} (baseline মেনে)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
