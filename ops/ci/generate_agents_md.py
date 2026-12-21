#!/usr/bin/env python3
"""AGENTS.md v2 generator — renders the agent constitution from rules.yml.

বাংলা: AGENTS.md এখন GENERATED document — হাতে এডিট করা যাবে না।
Single source of truth: `.github/constitution/rules.yml` (`constitution`,
`bootstrap`, `gates`, `hard_rules`, `freedoms` sections).

Usage:
    python ops/ci/generate_agents_md.py             # write AGENTS.md + compact pointers
    python ops/ci/generate_agents_md.py --check     # drift check (CI): exit 1 if drifted

Part of Phase-5 governance flip (Issue #2251): prose → gate.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = REPO_ROOT / ".github" / "constitution" / "rules.yml"
AGENTS_PATH = REPO_ROOT / "AGENTS.md"
# বাংলা মন্তব্য (#377 অডিট রুট-ফিক্স): `core/AGENTS.md` ও `vscode/AGENTS.md`-এ ৪৯.৫ KB করে
# পূর্ণ কপি রাখলে ~৯৮ KB (~২৫,০০০ টোকেন) কনটেক্সট অপচয় হতো এবং রুট AGENTS.md-এ CRLF ড্রিফট ছিল।
# এখন রুট `AGENTS.md` ক্যানোনিকাল LF-এ জেনারেট হয় এবং সাবডিরেক্টরিতে সংক্ষিপ্ত SSOT পয়েন্টার থাকে।
# A5 (#2371): `vscode/AGENTS.md` pointer সহ `vscode/` রুটই অবসান হয়েছে (shrink-to-empty)।
POINTER_PATHS = [REPO_ROOT / "apps" / "core" / "AGENTS.md"]

HEADER = "<!-- GENERATED FILE — DO NOT EDIT BY HAND -->\n<!-- Source of truth: .github/constitution/rules.yml · Generator: ops/ci/generate_agents_md.py -->\n<!-- CI drift check: unified-pipeline.yml → “AGENTS.md must match the constitution SSOT”. To change rules, edit rules.yml. -->\n"


def render_pointer(scope_dir: str, depth: int = 1) -> str:
    """Render a compact (<1 KB) SSOT pointer stub for subdirectory workspaces.

    depth = directory levels below the repo root (vscode/ → 1, apps/core/ → 2);
    the `../`-chain must match it or docs-link-integrity finds dead links
    (#2567 relocation: core/AGENTS.md → apps/core/AGENTS.md doubled the depth).
    """
    up = "../" * depth
    return (
        "<!-- GENERATED POINTER — DO NOT EDIT BY HAND -->\n"
        "<!-- Source of truth: .github/constitution/rules.yml · Generator: ops/ci/generate_agents_md.py -->\n\n"
        f"# SupremeAI `{scope_dir}/` — Canonical Constitution Pointer\n\n"
        "> বাংলা নির্দেশিকা: ডুপ্লিকেট টোকেন অপচয় ও রুল-ড্রিফট রোধে পূর্ণ সংবিধান শুধুমাত্র রিপো রুটে সংরক্ষিত।\n\n"
        f"- **Single Source of Truth (Human/Agent Readable):** [`{up}AGENTS.md`]({up}AGENTS.md)\n"
        f"- **Machine-Readable Gate Registry:** [`{up}.github/constitution/rules.yml`]({up}.github/constitution/rules.yml)\n"
        "- সাবডিরেক্টরিতে কাজ শুরুর আগে রুট `AGENTS.md` পড়ো (`cat AGENTS.md`); এই ফাইল হাতে এডিট করবে না।\n"
    )


def render(rules: dict) -> str:
    """Render AGENTS.md v2 from the machine-readable registry."""
    constitution = rules.get("constitution") or {}
    living_protocols = rules.get("living_protocols") or {}
    bootstrap = rules.get("bootstrap") or []
    gates = rules.get("gates") or {}
    review_protocol = rules.get("review_protocol") or {}
    hard_rules = rules.get("hard_rules") or {}
    freedoms = rules.get("freedoms") or []
    version = constitution.get("rules_version", "2.1")

    lines: list[str] = []
    lines.append(HEADER)
    lines.append("")
    lines.append(f"# {constitution.get('name', 'SupremeAI — AGENTS.md v2 (Universal Operating Constitution & Agent Bootstrap)')}")
    lines.append("")
    lines.append(f"> rules_version: `{version}` · {constitution.get('philosophy_quote', '')}")
    lines.append(">")
    lines.append(f"> {constitution.get('philosophy_line', '')}")

    if constitution.get("benefit_principle"):
        lines.append(">")
        lines.append(f"> 💎 **{constitution.get('benefit_principle')}**")
    if constitution.get("separation_note"):
        lines.append(">")
        lines.append(f"> 🏛️ {constitution.get('separation_note')}")

    creed = constitution.get("operator_creed") or []
    if creed:
        lines.append("")
        lines.append("### Operator Creed (admin — non-negotiable)")
        lines.append("")
        for item in creed:
            lines.append(f"- {item}")

    lines.append("")
    lines.append("---")
    lines.append("")

    if living_protocols:
        lines.append("## The Living Protocols (Root-Cause Invariants — ১০১% লাভ)")
        lines.append("")
        for pid, proto in living_protocols.items():
            lines.append(f"### {proto.get('title', pid)}")
            lines.append(f"{proto.get('rule', '')}")
            lines.append("")
        lines.append("---")
        lines.append("")

    lines.append("## Bootstrap Checklist (সেশন শুরু হলে ঠিক এই ক্রমে কাজ করো)")
    lines.append("")
    step_no = 0
    for entry in bootstrap:
        step_no += 1
        if "step" in entry:
            command = entry["step"]
        else:
            _label, command = next(iter(entry.items()))
        note = entry.get("note", "")
        line = f"{step_no}. `{command}`"
        if note:
            line += f" — {note}"
        lines.append(line)
    lines.append("")
    lines.append(
        "এক কমান্ড বিকল্প: `./scripts/agents/session_boot.sh --lane <role> [--issue N]` "
        "— উপরের ১–৫ ধাপ একসাথে চালায় (গেট bypass নয়; dry-run: `--dry-run`)।"
    )
    lines.append(
        "PR-এর আগে Test Evidence: `ops/ci/capture_test_evidence.sh` চালিয়ে "
        "pytest/tsc/vitest output PR body-তে পেস্ট করো (manual copy নয়)।"
    )
    lines.append("")
    lines.append("_কাজ শুরুর আগে সর্বদা `git fetch origin --prune && cat AGENTS.md` চালাও।_")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## System যা আটকাবে (মনে রাখার দরকার নেই — শুধু জেনে রাখো কেন আটকালো)")
    lines.append("")
    lines.append("| Gate | কখন আটকাবে | Enforcement |")
    lines.append("| :--- | :--- | :--- |")
    for gid, gate in gates.items():
        title = gate.get("title", gid)
        blocks = (gate.get("blocks_when", "") or "").replace("|", "\\|")
        lines.append(f"| {title} | {blocks} | {_gate_enforcement(gate)} |")
    lines.append("")
    lines.append(
        "_Enforcement: **CI** = এই repo আজই আটকায় · **Advisory** = CI warning দেয়, আটকায় না · **Superseded** = নতুন ব্যবস্থা কাজটা করে · "
        "**public repo** = শুধু supremeai-public-এ চলে · **Planned** = নিয়ম বহাল, CI পরে। "
        "কোনো অবস্থাতেই নিয়ম ভাঙা চলবে না।_"
    )
    lines.append("")

    if review_protocol and review_protocol.get("rubric"):
        lines.append("---")
        lines.append("")
        lines.append("## Peer Review Protocol (The 4-Pillar Rubric)")
        lines.append("")
        lines.append("| Pillar | প্রশ্ন ও মানদণ্ড |")
        lines.append("| :--- | :--- |")
        for item in review_protocol.get("rubric", []):
            pillar = item.get("pillar", "")
            check = item.get("check", "")
            lines.append(f"| **{pillar}** | {check} |")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## তোমার স্বাধীনতা (কেউ আটকাবে না)")
    lines.append("")
    for freedom in freedoms:
        lines.append(f"- {freedom}")
    lines.append("")
    lines.append("---")
    lines.append("")
    # বাংলা মন্তব্য: আগে "মোট ৩টা" hardcoded ছিল, অথচ তালিকায় ২০+ নিয়ম — সংখ্যা এখন registry থেকেই গোনা হয়,
    # যাতে নতুন নিয়ম যোগ হলে হেডিং আর কখনো মিথ্যা না বলে।
    bn_count = str(len(hard_rules)).translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))
    lines.append(f"## একমাত্র কঠিন নিয়ম (মোট {bn_count}টা, বাকি সব system-এর ভার)")
    lines.append("")
    for idx, (_, text) in enumerate(hard_rules.items(), start=1):
        lines.append(f"{idx}. {text}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("> সম্পূর্ণ machine-readable rule registry: `.github/constitution/rules.yml` (CI এটা থেকে gate চালায়)।")
    lines.append("> **এই file-টি registry থেকে GENERATED — হাতে এডিট করবে না।**")
    lines.append("")
    return "\n".join(lines)


def _gate_enforcement(gate: dict) -> str:
    """বাংলা (#1580 rules-reorg): gate-এর `status` থেকে AGENTS.md-র Enforcement কলাম।

    status না থাকলে পুরনো আচরণ (wired → CI, নইলে enforced_by-এর প্রথম অংশ) — পুরনো fixture-সামঞ্জস্য।
    """
    status = gate.get("status")
    workflow = gate.get("workflow", "workflow")
    if status == "enforced" or (status is None and gate.get("wired")):
        job = gate.get("job")
        return f"CI ({workflow} → {job})" if job else f"CI ({workflow})"
    if status == "advisory":
        return f"Advisory — warning only ({workflow} → {gate.get('job')})"
    if status == "superseded":
        return "Superseded → " + str(gate.get("superseded_by", "")).replace("|", "\\|")
    if status == "public_only":
        return f"শুধু public repo ({gate.get('repo', 'supremeai-public')}: {workflow})"
    if status == "planned":
        return "Planned — " + str(gate.get("planned", "follow-up")).replace("|", "\\|")
    return (gate.get("enforced_by", "follow-up") or "follow-up").split("(")[0].strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate AGENTS.md from rules.yml")
    parser.add_argument("--check", action="store_true",
                        help="drift check: exit 1 if AGENTS.md differs from generated output")
    parser.add_argument("--rules", default=str(RULES_PATH))
    parser.add_argument("--out", default=str(AGENTS_PATH))
    args = parser.parse_args()

    try:
        import yaml
    except ImportError:
        print("PyYAML required: pip install pyyaml", file=sys.stderr)
        return 2

    rules = yaml.safe_load(Path(args.rules).read_text(encoding="utf-8")) or {}
    rendered = render(rules)

    out_path = Path(args.out)
    expected_pairs: list[tuple[Path, str]] = [(out_path, rendered)]
    if out_path.resolve() == AGENTS_PATH.resolve():
        for ptr in POINTER_PATHS:
            depth = len(ptr.parent.relative_to(REPO_ROOT).parts)
            expected_pairs.append((ptr, render_pointer(ptr.parent.name, depth=depth)))

    def _rel(p: Path) -> str:
        return p.relative_to(REPO_ROOT).as_posix() if p.is_relative_to(REPO_ROOT) else p.as_posix()

    if args.check:
        drifted = []
        for target, expected in expected_pairs:
            raw_bytes = target.read_bytes() if target.exists() else b""
            if raw_bytes != expected.encode("utf-8"):
                drifted.append(_rel(target))
        if not drifted:
            print(f"[PASSED] AGENTS.md + {len(expected_pairs) - 1} compact pointer(s) byte-identical (LF) with rules.yml")
            return 0
        print(f"[FAILED] drifted from rules.yml: {', '.join(drifted)} — "
              "run `python ops/ci/generate_agents_md.py` and commit")
        return 1

    for target, expected in expected_pairs:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(expected)
        print(f"[OK] {_rel(target)} generated ({len(expected.encode('utf-8'))} bytes, LF)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
