#!/usr/bin/env python3
"""provider_key_inventory — Unified-Key Plan K1.1 (Issue #996 P1- extension, owner plan K1).

কেন: প্ল্যান-লক্ষ্য — সব physical provider key শুধু দুই choke-point-এ বাস করবে
(edge gateway providerVault + core llm_gateway registry); বাকি সব কল-সাইট
SUPREMEAI_API_KEY (internal) দিয়ে গেটওয়ে/gateway ডাকবে। মাইগ্রেশন শুরুর আগে
সঠিক ভিত্তি দরকার: কোন ফাইল আসলে key **পড়ে/পাঠায়**, কোন ফাইল শুধু নাম **তালিকা**
করে (config/validation) — PDF-অডিট-শিক্ষা: সংখ্যা অনুমান নয়, পুনঃমাপা।

কী করে (stdlib-only, hermetic):
  1. রিপো স্ক্যান (যন্ত্র-বাদ: tests, docs, node_modules, api-schemas, .patches,
     .github/workflows) provider-key আইডেন্টিফায়ারের জন্য।
  2. প্রতি ফাইল শ্রেণি:
       config — শুধু নাম-তালিকা/validation/registry-map (কোনো getenv/settings-read নেই)
       read   — key পড়ে (os.getenv / environ.get / settings.<x>_api_key / resolve_numbered_key)
       send   — read + আউটগোয়িং request-context প্রমাণ (headers=/Authorization/httpx/requests/litellm/fetch)
  3. chokepoint চিহ্নিতকরণ: অনুমোদিত বাসস্থান (edge-gateway providerVault,
     llm_gateway registry পরিবার) — এর বাইরের read/send = pending_migration।
  4. JSON রিপোর্ট (--out) — K1.5 guard-এর ভিত্তি-রেখা: নতুন call-site = inventory
     growth = FAIL (পরের ধাপে গার্ড হবে; এখন পরিমাপ + কমিটেড baseline)।
  5. --self-test: temp ফিক্সচারে তিন শ্রেণিই প্রমাণ।

Usage:
    python scripts/ci/provider_key_inventory.py --self-test      # roster
    python scripts/ci/provider_key_inventory.py                  # stdout সারাংশ
    python scripts/ci/provider_key_inventory.py --out scripts/ci/provider_key_inventory.json

Exit codes: 0 = OK/self-test পাস · 1 = অপ্রত্যাশিত ত্রুটি
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

PROVIDER_PATTERNS = {
    "gemini": r"GEMINI_API_KEY\d*",
    "groq": r"GROQ_API_KEY\d*",
    "openrouter": r"OPENROUTER_API_KEY\d*",
    "openai": r"OPENAI_API_KEY\d*",
    "deepseek": r"DEEPSEEK_API_KEY\d*",
    "hf": r"(?:HF_API_KEY\d*|HUGGINGFACE_API_KEY\d*|HUGGING_FACE_API_KEY\d*)",
    "cohere": r"COHERE_API_KEY\d*",
    "cerebras": r"CEREBRAS_API_KEY\d*",
    "kilo": r"KILO_API_KEY\d*",
    "nvidia": r"NVIDIA_API_KEY\d*",
    "mistral": r"MISTRAL_API_KEY\d*",
    "together": r"TOGETHER_API_KEY\d*",
    "moonshot": r"MOONSHOT_API_KEY\d*",
    "v0": r"V0_API_KEY\d*",
}
_ANY_KEY_RE = re.compile("|".join(PROVIDER_PATTERNS.values()))
_SETTINGS_ATTR_RE = re.compile(
    r"settings\.(?:gemini|groq|openrouter|openai|deepseek|hf|cohere|cerebras|kilo|nvidia|mistral|together|moonshot|v0)_api_key|"
    r"\b(?:gemini|groq|openrouter|openai|deepseek|hf|cohere|cerebras|kilo|nvidia|mistral|together|moonshot|v0)_api_key\b",
    re.IGNORECASE,
)
_READ_RE = re.compile(
    r"os\.getenv\(|os\.environ(?:\.get)?\[|os\.environ\.get\(|get_secret_vault\(|resolve_numbered_key\(|"
    r"settings\.[a-z0-9_]*api_key|process\.env\.[A-Z_]*API_KEY",
)
_SEND_RE = re.compile(
    r"headers\s*=\s*\{|[\"']Authorization[\"']|[\"']x-api-key[\"']|api_key\s*=|"
    r"httpx\.|requests\.(?:get|post)|aiohttp|litellm|await fetch\(|openai\.",
)
_CONFIG_ONLY_HINTS = re.compile(
    r"config_classification|config_fields|config_validator|config_validation|_MODEL_KEY_MAP|"
    r"mcp_allowlist|classification\.json|config\.schema",
)

# অনুমোদিত key-বাসস্থান (choke-points): এখানে read/send বৈধ — এটাই SSOT হোম।
CHOKEPOINT_PREFIXES = (
    "infrastructure/edge-gateway/src/lib/providerVault.ts",
    "infrastructure/edge-gateway/src/lib/poolProvidersManifest.ts",
    "core/llm/llm_gateway/",
)

EXCLUDED_DIR_MARKERS = (
    "/tests/", "/test/", "/__pycache__/", "/node_modules/", "/.git/", "/docs/", "/api-schemas/",
    "/.patches/", "/.github/workflows/", "/archive/", "/coverage/", "/dist/", "/build/",
    "/fixtures/", "/examples/", "/supabase/", "/knowledge-share/", "/.agents/", "/studio/",
)
SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".sh", ".bash", ".yml", ".yaml"}


def is_chokepoint(rel: str) -> bool:
    return any(rel.startswith(p) for p in CHOKEPOINT_PREFIXES)


def _iter_repo_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        if any(marker in f"/{rel}" for marker in EXCLUDED_DIR_MARKERS):
            continue
        if rel.startswith("."):
            continue
        yield rel, path


def classify_file(text: str) -> tuple[str, list[str]]:
    """(role, providers) — role ∈ config|read|send।"""
    providers = sorted({name for name, pattern in PROVIDER_PATTERNS.items() if re.search(pattern, text)})
    if not providers and not _SETTINGS_ATTR_RE.search(text):
        return "none", []
    reads = bool(_READ_RE.search(text)) and bool(_SETTINGS_ATTR_RE.search(text) or _ANY_KEY_RE.search(text))
    if not reads:
        # শুধু নাম-উল্লেখ (তালিকা/ম্যাপ/ডকুমেন্ট) — config শ্রেণি
        return "config", providers
    sends = bool(_SEND_RE.search(text))
    return ("send" if sends else "read"), providers


def build_inventory(root: Path, now: _dt.datetime | None = None) -> dict:
    now = now or _dt.datetime.now(_dt.UTC)
    files = []
    for rel, path in _iter_repo_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        role, providers = classify_file(text)
        if role == "none":
            continue
        files.append(
            {
                "path": rel,
                "role": role,
                "providers": providers,
                "chokepoint": is_chokepoint(rel),
            }
        )
    pending = [f for f in files if f["role"] in ("read", "send") and not f["chokepoint"]]
    roles: dict[str, int] = {}
    for f in files:
        roles[f["role"]] = roles.get(f["role"], 0) + 1
    return {
        "schema": "provider-key-inventory/1",
        "generated_at": now.isoformat(),
        "plan_ref": "owner-unified-key-plan K1.1 (chat 2026-11-30); chokepoints = K1.5 guard seed",
        "totals": {
            "files_with_provider_keys": len(files),
            "roles": roles,
            "pending_migration": len(pending),
            "chokepoint_files": sum(1 for f in files if f["chokepoint"]),
        },
        "files": files,
        "pending_migration_paths": [f["path"] for f in pending],
    }


def _self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="pkinv-selftest-") as tmp:
        root = Path(tmp)
        (root / "core").mkdir()
        (root / "core" / "config_classification.py").write_text(
            'SENSITIVE = ["GEMINI_API_KEY", "GROQ_API_KEY"]\n', encoding="utf-8"
        )
        (root / "core" / "reader.py").write_text(
            'import os\nkey = os.getenv("GEMINI_API_KEY")\n', encoding="utf-8"
        )
        (root / "core" / "sender.py").write_text(
            'import os\nimport requests\nkey = os.getenv("GROQ_API_KEY")\n'
            'requests.post(url, headers={"Authorization": f"Bearer {key}"})\n',
            encoding="utf-8",
        )
        (root / "core" / "plain.py").write_text("x = 1\n", encoding="utf-8")
        (root / "core" / "llm" / "llm_gateway").mkdir(parents=True)
        (root / "core" / "llm" / "llm_gateway" / "registry.py").write_text(
            'import os\nkey = os.getenv("OPENROUTER_API_KEY")\n', encoding="utf-8"
        )
        inv = build_inventory(root, now=_dt.datetime(2026, 1, 1, tzinfo=_dt.UTC))
        by_path = {f["path"]: f for f in inv["files"]}
        assert by_path["core/config_classification.py"]["role"] == "config", by_path  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["core/reader.py"]["role"] == "read"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["core/sender.py"]["role"] == "send"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "plain.py" not in by_path, "key-হীন ফাইল রিপোর্টে আসবে না"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["core/llm/llm_gateway/registry.py"]["chokepoint"] is True  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert inv["totals"]["pending_migration"] == 2, inv["totals"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert set(inv["pending_migration_paths"]) == {"core/reader.py", "core/sender.py"}  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        # providers attribute check
        assert by_path["core/sender.py"]["providers"] == ["groq"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
    print("OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="scan root (default: repo)")
    parser.add_argument("--out", type=Path, default=None, help="write JSON inventory here")
    parser.add_argument("--self-test", action="store_true", help="hermetic self-test (roster mode)")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    inventory = build_inventory(args.root)
    summary = inventory["totals"]
    print(
        f"[provider-key-inventory] files={summary['files_with_provider_keys']} "
        f"roles={summary['roles']} pending_migration={summary['pending_migration']} "
        f"chokepoint_files={summary['chokepoint_files']}"
    )
    for path in inventory["pending_migration_paths"][:25]:
        print(f"  PENDING {path}")
    if len(inventory["pending_migration_paths"]) > 25:
        print(f"  … +{len(inventory['pending_migration_paths']) - 25} more (see JSON)")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[provider-key-inventory] wrote {args.out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(130)
