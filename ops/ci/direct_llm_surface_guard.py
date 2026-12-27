#!/usr/bin/env python3
"""Direct-LLM surface guard (audit §8/§18, P4 কেন্দ্রীকরণ ট্র্যাকার)।

Public-এর runtime কোডে সরাসরি Gemini SDK ব্যবহারের ফাইলগুলো baseline-এ আছে;
নতুন কোনো ফাইলে একই pattern দেখা দিলেই exit 1 — যাতে P4 gateway-কেন্দ্রীকরণ
শেষ না হওয়া পর্যন্ত direct surface বাড়তে না পারে। Test ফাইল বাদ (mock বৈধ)।

ব্যবহার: python3 ops/ci/direct_llm_surface_guard.py [--root public-mirror]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PATTERN = re.compile(r"GoogleGenerativeAI|@google/genai|generativeai|GenerativeModel|generativelanguage\.googleapis")

BASELINE = {
    "src/api/routes/browserSchedules.ts",
    "src/api/routes/chatTitle.ts",
    "src/api/routes/media.ts",
    "src/data/adminExpansionData.ts",
    "src/server/adminProvidersNodeDeps.ts",
    "src/server/chatNodeBackend.ts",
    "src/server/geminiVision/client.ts",
    "src/server/geminiVision/promptBuilder.ts",
    "src/server/providerRegistry.ts",
    "src/server/routes/stream.ts",
    "src/server/ttsNodeDeps.ts",
    "src/server/workspaceNodeDeps.ts",
    "src/server/wsBridge.ts",
    "src/shared/audioTranscription.ts",
}


def scan(root: Path) -> set[str]:
    hits: set[str] = set()
    candidates: list[Path] = []
    src = root / "src"
    if src.is_dir():
        candidates += [f for f in src.rglob("*") if f.suffix in (".ts", ".tsx")]
    server_ts = root / "server.ts"
    if server_ts.is_file():
        candidates.append(server_ts)
    for f in candidates:
        rel = f.relative_to(root).as_posix()
        if ".test." in rel or rel.startswith("e2e/"):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if PATTERN.search(text):
            hits.add(rel)
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default="public-mirror")
    args = ap.parse_args(argv)
    root = Path(args.root)
    if not (root / "src").is_dir():
        print(f"direct_llm_surface_guard: {root}/src নেই — public-mirror checkout হয়েছে তো?", file=sys.stderr)
        return 2
    hits = scan(root)
    new_surfaces = sorted(hits - BASELINE)
    if new_surfaces:
        print("নতুন direct-LLM surface পাওয়া গেছে (gateway দিয়ে যাও, নইলে baseline আপডেট করো):", file=sys.stderr)
        for rel in new_surfaces:
            print(f"  {rel}", file=sys.stderr)
        return 1
    removed = sorted(BASELINE - hits)
    print(f"direct-LLM surfaces: {len(hits)} (baseline {len(BASELINE)}); নতুন নেই।")
    if removed:
        print(f"baseline থেকে সরেছে (baseline ছোট করা যায়): {removed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
