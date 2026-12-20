#!/usr/bin/env python3
"""লেবেল-নীতির generator (#2049) — `config/labels.yml` থেকে যন্ত্র-পাঠ্য সত্য তৈরি।

বাংলা মন্তব্য
=============
আগে লেবেল-নীতি আট জায়গায় হাতে লেখা ছিল (policy JSON, claim_lease, lifecycle,
ai_pr_evaluator, issue_template_guard, queue_manager, next_claimable.sh,
acquire_role_slot)। একটাও অন্যটাকে জানত না, তাই ড্রিফট অনিবার্য ছিল — আর
পরস্পরবিরোধী লেবেলও "বৈধ" হয়ে যেত, কারণ কোথাও লেখা ছিল না কোন লেবেল কোনটার
সাথে থাকতে পারবে না।

এই স্ক্রিপ্টই একমাত্র রূপান্তরকারী। দুটি আউটপুট:

  1. `infrastructure/mcp-control-plane/sidecars/issue_label_policy.json`
     — TS (`src/lib/issue_label_policy.ts`) ও Python
       (`sidecars/issue_label_policy.py`) দুটোই **একই** ফাইল পড়ে। তাই এক
       জেনারেশনেই দুই ভাষা একই সত্য পায়, আলাদা কপি রাখতে হয় না।
  2. `docs/generated/LABEL_POLICY.md` — মানুষের পড়ার রূপ।

নীতি
----
* **deterministic**: একই ইনপুটে বাইট-হুবহু একই আউটপুট; dict-ক্রম ইচ্ছাকৃতভাবে
  সাজানো (sorted), তাই দ্বিতীয় রানে diff শূন্য।
* **`--check`**: ফাইল পুরনো হলে exit 1 (CI-তে এটাই drift ধরবে)।
* **কোনো নেটওয়ার্ক কল নেই**: জেনারেশন কখনো GitHub-এ লেখে না। লেবেল তৈরি/মোছা
  আলাদা কাজ (`label_invariant_guard.py` মাপে, migration স্ক্রিপ্ট বদলায়)।

Usage:
    python3 scripts/ci/generate_label_policy.py            # লিখুন
    python3 scripts/ci/generate_label_policy.py --check    # drift থাকলে exit 1

Exit codes: 0 = ok · 1 = drift (--check) · 2 = SSOT নিজেই অবৈধ
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SSOT = REPO_ROOT / "config" / "labels.yml"
POLICY_JSON = REPO_ROOT / "infrastructure" / "mcp-control-plane" / "sidecars" / "issue_label_policy.json"
POLICY_MD = REPO_ROOT / "docs" / "generated" / "LABEL_POLICY.md"

# বাংলা: SSOT-এর schema সংস্করণ → JSON-এর `version`। v2 = অক্ষ (axes) যোগ হয়েছে।
POLICY_VERSION = 2
LIFECYCLES = {"live", "dead", "missing", "retired"}
OWNERS = {"human", "ci", "llm"}


class SsotError(ValueError):
    """বাংলা: SSOT নিজেই অসঙ্গত — জেনারেট করার আগেই থামা ভালো, ভুল সত্য ছড়াবে না।"""


def _pattern_admits(pattern: str, prefix: str) -> bool:
    """বাংলা: প্যাটার্নটি `prefix` দিয়ে শুরু হওয়া অন্তত একটি মান গ্রহণ করে কি না।

    `value: true` লেবেলের প্যাটার্ন (`seq:*`, `group:*`, `risk:*`) হাতে লেখা রেগেক্স,
    তাই ভুল লেখা সহজ। এখানে প্যাটার্নের নিজের টোকেন আর কয়েকটি সাধারণ মান দিয়ে
    চেষ্টা করা হয় — কোনোটা মিললেই প্যাটার্নটি "কাজ করে" বলে ধরা হয়।
    """
    candidates = ["1", "x", "step-1", "major", "low"]
    candidates += re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", pattern)
    candidates += [str(digit) for digit in range(1, 10)]
    return any(re.fullmatch(pattern, prefix + candidate) for candidate in candidates)


def load_ssot(path: Path = SSOT) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_ssot(data)
    return data


def validate_ssot(data: dict) -> None:
    """বাংলা: SSOT-এর অভ্যন্তরীণ সঙ্গতি — একবারই, জেনারেশনের আগে।

    এখানে যাচাই করা হয় যেন generator কখনো ভুল সত্য তৈরি না করে:
      * প্রতিটি লেবেলের axis আসলে ঘোষিত
      * একই নাম দুইবার নয়
      * alias/replaces এমন নামে যায় যা ঘোষিত
      * lifecycle/owner বৈধ
      * `value: true` লেবেলের value_pattern আছে এবং সেটি তার নিজের নামেই মেলে
      * একই অক্ষে একাধিক `exactly_one` মান একসাথে ঘোষিত হলে সেটা আজকের লাইভ
        লঙ্ঘন — কিন্তু সেটা guard-এর কাজ, generator-এর নয়; তাই এখানে শুধু
        ঘোষণাটা বৈধ কি না দেখা হয়
    """
    if not isinstance(data, dict):
        raise SsotError("SSOT must be a mapping")
    axes = data.get("axes") or {}
    labels = data.get("labels") or []
    if not axes:
        raise SsotError("SSOT declares no axes — every label must belong to one")
    if not labels:
        raise SsotError("SSOT declares no labels")

    names = [str(entry.get("name") or "").strip() for entry in labels]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise SsotError("duplicate label declarations: " + ", ".join(duplicates))
    if any(not name for name in names):
        raise SsotError("every label needs a name")

    declared = set(names)
    for entry in labels:
        name = entry["name"]
        if entry.get("axis") not in axes:
            raise SsotError(f"{name}: unknown axis {entry.get('axis')!r}")
        lifecycle = entry.get("lifecycle")
        if lifecycle not in LIFECYCLES:
            raise SsotError(f"{name}: lifecycle must be one of {sorted(LIFECYCLES)}, got {lifecycle!r}")
        owner = entry.get("owner", "human")
        if owner not in OWNERS:
            raise SsotError(f"{name}: owner must be one of {sorted(OWNERS)}, got {owner!r}")
        if lifecycle == "retired" and not entry.get("replaces"):
            raise SsotError(f"{name}: retired labels must say what replaces them")
        if entry.get("replaces") and entry["replaces"] not in declared:
            raise SsotError(f"{name}: replaces unknown label {entry['replaces']!r}")
        if entry.get("value"):
            pattern = entry.get("value_pattern")
            if not pattern:
                raise SsotError(f"{name}: value labels need a value_pattern")
            # বাংলা: প্যাটার্নটি অন্তত **একটি** মান গ্রহণ করে কি না — নইলে প্যাটার্নটাই
            # ভুল, আর সেই ভুল নীরবে সব লেবেল-চেক ফেলে দেবে। (`risk:*`→`risk:major`,
            # `seq:*`→`seq:1` ইত্যাদি; প্রার্থী মানগুলো প্যাটার্নের নিজের টোকেন থেকেই।)
            if not _pattern_admits(pattern, name.split("*")[0]):
                raise SsotError(f"{name}: value_pattern admits no value for this label")
        elif "*" in name:
            raise SsotError(f"{name}: wildcard labels must set value: true")

    # বাংলা: intake-এর প্রাথমিক claim-লেবেল SSOT-এই চিহ্নিত; মৃত/মানব/সুরক্ষিত নাম লেখা নিষিদ্ধ।
    intake = [entry for entry in labels if entry.get("issue_intake_pass") is True]
    if any(not isinstance(entry.get("issue_intake_pass", False), bool) for entry in labels):
        raise SsotError("issue_intake_pass must be a boolean")
    if len(intake) != 1:
        raise SsotError("exactly one issue_intake_pass label is required")
    entry = intake[0]
    if (entry["axis"] != "claim" or entry["lifecycle"] != "live"
            or entry.get("owner") != "ci" or entry.get("protected") or entry.get("value")):
        raise SsotError("issue_intake_pass must be a live, unprotected CI claim label")

    aliases = data.get("aliases") or {}
    for source, target in aliases.items():
        if target not in declared:
            raise SsotError(f"alias {source!r} points at undeclared label {target!r}")
        if source in declared:
            # বাংলা: অবসরপ্রাপ্ত লেবেলের alias বৈধ — কিন্তু সে **নিজের উত্তরসূরিতেই**
            # যেতে হবে (`P1-major` → `P1-high`)। নাহলে একই নামে দুই অর্থ থাকে।
            shadowed = next(entry for entry in labels if entry["name"] == source)
            if shadowed["lifecycle"] != "retired" or shadowed.get("replaces") != target:
                raise SsotError(
                    f"alias {source!r} shadows a declared label that is not retired to {target!r}"
                )
        alias_axis = next(entry["axis"] for entry in labels if entry["name"] == target)
        source_axis = next((entry["axis"] for entry in labels if entry["name"] == source), None)
        if source_axis and source_axis != alias_axis:
            raise SsotError(f"alias {source!r} crosses axes ({source_axis} → {alias_axis})")

    for axis_name, axis in axes.items():
        if not isinstance(axis, dict):
            raise SsotError(f"axis {axis_name!r} must be a mapping")
        if not isinstance(axis.get("exactly_one", False), bool):
            raise SsotError(f"axis {axis_name!r}: exactly_one must be a boolean")
        for invariant in axis.get("invariants") or []:
            if not invariant.get("id") or not invariant.get("message"):
                raise SsotError(f"axis {axis_name!r}: invariants need id + message")
            for forbidden in invariant.get("forbid") or []:
                if forbidden not in declared:
                    raise SsotError(f"{axis_name}/{invariant['id']}: forbids undeclared label {forbidden!r}")
            if invariant.get("when") not in (None, "*") and invariant["when"] not in declared:
                raise SsotError(f"{axis_name}/{invariant['id']}: 'when' names undeclared label {invariant['when']!r}")


def _is_pattern(name: str) -> bool:
    return "*" in name


def _human_by_group(labels: list, legacy_keys: dict, *, include_retired: bool = False) -> dict:
    """বাংলা: মানব-লেবেলগুলো অক্ষ-অনুযায়ী গোষ্ঠীবদ্ধ (alias থাকলে উত্তরসূরির নামে)।

    `include_retired=False` → ক্যানন admission পুল (নতুন লেবেল তৈরির বৈধ তালিকা)।
    `include_retired=True` → লাইভে টিকে থাকা retired নামসহ পূর্ণ তালিকা; কোনো
    ইস্যু/PR-এ আগে থেকে থাকা লেবেল "অচেনা" কি না যাচাই করতে এটাই লাগে।
    """
    grouped: dict[str, list[str]] = {}
    for entry in labels:
        if entry.get("owner") != "human" or entry.get("value"):
            continue
        if not include_retired and entry.get("lifecycle") == "retired":
            continue
        group = legacy_keys.get(entry["axis"]) or entry["axis"]
        grouped.setdefault(group, []).append(entry.get("alias_of") or entry["name"])
    return {group: sorted(names) for group, names in sorted(grouped.items())}


def build_policy(data: dict) -> dict:
    """বাংলা: SSOT → `issue_label_policy.json`।

    এখানে **নতুন** কী যোগ হয়েছে (পুরনো loader ভাঙে না, শুধু বেশি জানে):
      * `axes`      — কোন লেবেল কোন অক্ষে, কে exactly-one
      * `invariants`— কোন লেবেল থাকলে কোনটা নিষিদ্ধ (আজকের ৮টি লঙ্ঘনের নিয়ম)
      * `lifecycle` — live/dead/retired, কোড-রেফসহ
      * `aliases`   — আগের `aliases` + queue_*/P1-major
    আর `protected_labels` এখন lifecycle-এর `protected: true` থেকেই আসে, আলাদা
    হাতে-লেখা তালিকা নয় (সেটাই ড্রিফটের আরেকটা উৎস ছিল)।
    """
    labels = data["labels"]

    # বাংলা: `human` গোষ্ঠীর key অক্ষের নাম, তবে `legacy_key` থাকলে সেটাই — পুরনো
    # লোডার/টেস্ট `human["type"]` পড়ে, আর সেটা ভাঙা ঠিক হবে না (SSOT বদলালেও
    # বিদ্যমান চুক্তি বদলাবে না)।
    legacy_keys = {axis: axis_def.get("legacy_key") for axis, axis_def in data["axes"].items()}
    human = _human_by_group(labels, legacy_keys)

    # বাংলা: **ক্যানন (নতুন লেবেলের বৈধ লক্ষ্য) আর বিদ্যমান (আগে থেকেই বৈধ) আলাদা।**
    # আগে `retired` বাদ দেওয়া হতো `human` থেকেই — ফলে TS/Py `human` পুল ১৭ থেকে ১২
    # হয়ে যেত, আর কোনো ইস্যুতে আগে থেকে থাকা `area:mcp`/`P1-major` (retired, কিন্তু
    # লাইভে টিকে আছে) পুলের বাইরে পড়ে *অননুমোদিত নতুন লেবেল* বলে প্রত্যাখ্যাত হতো
    # (#2063-এ ধরা পড়েছে)। retired মানে "নতুন তৈরি কোরো না", "আগেরটাকে অচেনা বলো" নয়।
    # তাই `human` = ক্যানন admission পুল (চুক্তি অপরিবর্তিত), আর retired-সহ পূর্ণ
    # তালিকা আলাদা কী `existing_human`-এ — কোনো ইস্যুতে আগে থেকে থাকা লেবেল
    # যাচাই করতে loader সেটাই পড়ে।
    retired = {entry["name"] for entry in labels if entry["lifecycle"] == "retired"}
    existing_human = _human_by_group(labels, legacy_keys, include_retired=True)

    # বাংলা: `legacy_key` দেওয়া অক্ষের লেবেল historical কারণেই `human`-এ আছে (যদিও
    # owner: ci) — ডাবল-গণনা এড়াতে system_exact থেকে বাদ।
    human_names = {name for names in human.values() for name in names}
    system_exact = sorted(
        entry["name"] for entry in labels
        if entry.get("owner") != "human" and not entry.get("value")
        and entry["name"] not in human_names and entry["name"] not in retired
    )
    # বাংলা: `human`-এ থাকা লেবেল এবং system-এ থাকা লেবেল — দুটোরই প্যাটার্ন লাগবে;
    # value_pattern কেবল value-লেবেলের জন্য, বাকিগুলো exact নামেই মেলে।
    patterns = sorted(
        entry["value_pattern"] for entry in labels if entry.get("value")
    )
    # বাংলা: প্যাটার্ন একাই যথেষ্ট নয়। `queue:rank-99` (ভুল) আর `queue:rank-1` (সঠিক)
    # দুটোই প্যাটার্নে মেলে; আবার অ-মানসম্মত `area:mcp`-কে প্যাটার্নে ফেলে দিলে
    # বৈধ লেবেলই প্রত্যাখ্যাত হয়। তাই প্রতিটি পরিবারের সাথে তার **ঘোষিত সদস্য**ও
    # যায় — llm/ci কেবল তখনই নতুন মান তৈরি করবে যখন পরিবারটাই স্বীকৃত।
    families = []
    for entry in labels:
        if not entry.get("value"):
            continue
        prefix = entry["name"].split("*")[0]
        members = sorted(
            other["name"] for other in labels
            if other["name"].startswith(prefix) and not other.get("value")
            and other["lifecycle"] != "retired"
        )
        families.append({
            "pattern": entry["value_pattern"],
            "members": members,
            # বাংলা: `admits_new` = এই পরিবারে নতুন মান তৈরি করা **স্বাভাবিক**
            # (group:new-work, seq:23)। arXiv অন্যগুলোতে নতুন নাম মানেই সম্ভাব্য
            # টাইপো (queue:rank-99) — তাই কেবল ঘোষিত সদস্য।
            "admits_new": bool(entry.get("admits_new", False)),
        })
    families.sort(key=lambda item: item["pattern"])
    protected = sorted(entry["name"] for entry in labels if entry.get("protected"))

    axes_out = {}
    for axis_name, axis in sorted(data["axes"].items()):
        members = sorted(entry["name"] for entry in labels if entry["axis"] == axis_name)
        axes_out[axis_name] = {
            "what": " ".join((axis.get("what") or "").split()),
            "exactly_one": bool(axis.get("exactly_one", False)),
            "members": members,
            "invariants": [
                {
                    "id": inv["id"],
                    "when": inv.get("when") or "*",
                    "forbid": sorted(inv.get("forbid") or []),
                    "message": " ".join(inv["message"].split()),
                }
                for inv in axis.get("invariants") or []
            ],
        }

    lifecycle = {}
    for entry in labels:
        if entry.get("value"):
            continue
        record = {"axis": entry["axis"], "status": entry["lifecycle"], "owner": entry.get("owner", "human")}
        for key in ("replaces", "refs", "note", "protected"):
            if entry.get(key) is not None:
                record[key] = entry[key]
        lifecycle[entry["name"]] = record

    return {
        "issue_intake_pass": sorted(entry["name"] for entry in labels if entry.get("issue_intake_pass")),
        "version": POLICY_VERSION,
        "generated_from": "config/labels.yml",
        "canonical_color": data.get("canonical_color", "d4c5f9"),
        "human": human,
        # বাংলা: `human` = ক্যানন admission পুল; `existing_human` = retired-সহ পূর্ণ
        # তালিকা (আগে থেকে থাকা লেবেল চেনার জন্য)। দুটোর পার্থক্য loader-রাও জানে।
        "existing_human": existing_human,
        # বাংলা: parser case-insensitive, তাই alias-এর চাবিও casefold — নইলে
        # `P1-MAJOR` (ষ্ট্যান্ডার্ড uppercase লেখা) alias পায় না, নতুন লেবেল হয়ে যায়।
        "aliases": dict(sorted(
            (str(source).casefold(), target) for source, target in (data.get("aliases") or {}).items()
        )),
        "system_exact": system_exact,
        "system_patterns": patterns,
        "families": families,
        "protected_labels": protected,
        "axes": axes_out,
        "lifecycle": dict(sorted(lifecycle.items())),
    }


def render_json(policy: dict) -> str:
    """বাংলা: JSON আউটপুট — key ক্রম স্থির, শেষে newline (POSIX)।"""
    return json.dumps(policy, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def render_markdown(data: dict, policy: dict) -> str:
    """বাংলা: মানুষের জন্য রেন্ডার — আউটপুট হিসেবে লেখা, তাই হাতে সম্পাদনার নয়।"""
    lines = [
        "# লেবেল নীতি (generated) — সম্পাদনা করবেন না",
        "",
        "> এই ফাইল `config/labels.yml` থেকে `scripts/ci/generate_label_policy.py` দিয়ে",
        "> তৈরি। হাতে বদলালে `--check` ব্যর্থ হবে। বদলাতে চাইলে SSOT বদলান।",
        "",
        f"* মোট লেবেল: **{len(data['labels'])}**",
    ]
    counts = {state: sum(1 for e in data["labels"] if e["lifecycle"] == state) for state in sorted(LIFECYCLES)}
    lines.append("* অবস্থা: " + " · ".join(f"{state} **{count}**" for state, count in counts.items()))
    lines.append("")

    for axis_name, axis in sorted(policy["axes"].items()):
        rule = "ঠিক একটি" if axis["exactly_one"] else "একাধিক বৈধ"
        lines += [f"## অক্ষ `{axis_name}` — {rule}", "", axis["what"], ""]
        if axis["members"]:
            lines.append("| লেবেল | অবস্থা | কর্মী | নোট |")
            lines.append("|---|---|---|---|")
            for name in axis["members"]:
                record = policy["lifecycle"].get(name, {})
                if name.endswith("*"):
                    lines.append(f"| `{name}` | {record.get('status', '-')} | {record.get('owner', '-')} | মানসহ |")
                    continue
                lines.append(
                    f"| `{name}` | {record.get('status', '-')} | {record.get('owner', '-')} | "
                    f"{(record.get('note') or '').replace('|', '/')} |"
                )
            lines.append("")
        for invariant in axis["invariants"]:
            lines += [
                f"**নিষেধ `{invariant['id']}`** — `{invariant['when']}` থাকলে "
                f"{', '.join(f'`{name}`' for name in invariant['forbid'])} নিষিদ্ধ।",
                "",
                f"> {invariant['message']}",
                "",
            ]

    lines += ["## alias (একই অর্থে দুই নাম নিষিদ্ধ)", "", "| লেখা হয় | ক্যানন |", "|---|---|"]
    lines += [f"| `{source}` | `{target}` |" for source, target in policy["aliases"].items()]
    lines += ["", "## অবসরপ্রাপ্ত লেবেল", "", "| অবসর | উত্তরসূরি | কোড-রেফ |", "|---|---|---|"]
    retired = [(name, rec) for name, rec in policy["lifecycle"].items() if rec["status"] == "retired"]
    lines += [f"| `{name}` | `{rec.get('replaces', '-')}` | {rec.get('refs', 0)} |" for name, rec in retired]
    lines += [
        "",
        "## ডেড লেবেল (০ ব্যবহার, কিন্তু কোড-রেফ আছে — মোছা যাবে না)",
        "",
        "| লেবেল | কোড-রেফ | নোট |",
        "|---|---|---|",
    ]
    dead = [(name, rec) for name, rec in policy["lifecycle"].items() if rec["status"] == "dead"]
    lines += [
        f"| `{name}` | {rec.get('refs', 0)} | {(rec.get('note') or '').replace('|', '/')} |"
        for name, rec in dead
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate label policy artifacts from config/labels.yml")
    parser.add_argument("--check", action="store_true", help="fail (exit 1) if generated files are stale")
    args = parser.parse_args(argv)

    try:
        data = load_ssot()
    except SsotError as exc:
        print(f"❌ SSOT invalid: {exc}", file=sys.stderr)
        return 2

    policy = build_policy(data)
    outputs = {
        POLICY_JSON: render_json(policy),
        POLICY_MD: render_markdown(data, policy),
    }

    stale = []
    for path, content in outputs.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        stale.append(path)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    relative = [str(path.relative_to(REPO_ROOT)) for path in stale]
    if args.check:
        if stale:
            print("❌ generated label policy is stale — run: python3 scripts/ci/generate_label_policy.py", file=sys.stderr)
            for name in relative:
                print(f"   · {name}", file=sys.stderr)
            return 1
        print("✅ label policy artifacts match config/labels.yml")
        return 0

    print(f"✅ generated {len(relative)} file(s)" + (": " + ", ".join(relative) if relative else " (already up to date)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
