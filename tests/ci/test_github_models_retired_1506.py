"""#1506 B2: GitHub Models was retired on 2026-07-30 — it must not be offered or probed.

বাংলা: GitHub-এর docs (docs.github.com/en/github-models) অনুযায়ী 2026-07-30 থেকে
playground, catalog, inference API — সব বন্ধ। তবুও pool "contribute" ফ্লো ব্যবহারকারীদের থেকে
GitHub PAT (স্পর্শকাতর credential) চাইত, আর key verifier একটা মৃত endpoint-এ ping করত।
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Runtime surfaces that offer, validate or count AI-provider keys.
SURFACES = [
    "core/api/routes/pool.py",
    "core/api/routes/ide_trio.py",
    "scripts/ops/daily_key_verifier.py",
    "scripts/devops/_audit.py",
    "infrastructure/edge-gateway/src/lib/poolStore.ts",
    "infrastructure/edge-gateway/src/lib/poolProvidersManifest.ts",
    ".env.example",
]

RETIRED_PATTERNS = [
    re.compile(r"models\.github\.ai"),
    re.compile(r"models\.inference\.ai\.azure\.com"),
    re.compile(r"GITHUB_MODELS_API_KEY"),
    re.compile(r"""["']id["']\s*:\s*["']github["']"""),  # python manifest entry
    re.compile(r"""\bid:\s*'github'"""),  # TS manifest entry
]


def test_retired_github_models_not_offered_or_probed():
    hits = []
    for rel in SURFACES:
        text = (REPO / rel).read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for pat in RETIRED_PATTERNS:
                if pat.search(line):
                    hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert not hits, "retired GitHub Models still referenced:\n" + "\n".join(hits)


def test_pool_manifest_still_lists_live_providers():
    import ast

    tree = ast.parse((REPO / "core/api/routes/pool.py").read_text(encoding="utf-8"))
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PROVIDER_MANIFEST" for t in node.targets):
            for elt in node.value.elts:
                for k, v in zip(elt.keys, elt.values):
                    if isinstance(k, ast.Constant) and k.value == "id":
                        ids.add(v.value)
    assert {"gemini", "groq", "openrouter", "mistral"} <= ids
    assert "github" not in ids
