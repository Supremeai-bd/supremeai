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

# বাংলা মন্তব্য: _2/_11 নম্বরযুক্ত কী এবং _API_KEYS বহুবচন পুল দুটোই ধরতে _SFX ব্যবহার।
_SFX = r"(?:S|_\d+|\d*)"

PROVIDER_PATTERNS = {
    "gemini": rf"GEMINI_API_KEY{_SFX}",
    "groq": rf"GROQ_API_KEY{_SFX}",
    "openrouter": rf"OPENROUTER_API_KEY{_SFX}",
    "openai": rf"OPENAI_API_KEY{_SFX}",
    "deepseek": rf"DEEPSEEK_API_KEY{_SFX}",
    "hf": rf"(?:HF_API_KEY{_SFX}|HUGGINGFACE_API_KEY{_SFX}|HUGGING_FACE_API_KEY{_SFX})",
    "cohere": rf"COHERE_API_KEY{_SFX}",
    "cerebras": rf"CEREBRAS_API_KEY{_SFX}",
    "kilo": rf"KILO_API_KEY{_SFX}",
    "nvidia": rf"NVIDIA_API_KEY{_SFX}",
    "mistral": rf"MISTRAL_API_KEY{_SFX}",
    "together": rf"TOGETHER_API_KEY{_SFX}",
    "moonshot": rf"MOONSHOT_API_KEY{_SFX}",
    "v0": rf"V0_API_KEY{_SFX}",
}
_ANY_KEY_RE = re.compile("|".join(PROVIDER_PATTERNS.values()))

# বাংলা (#2566 / #2596 E1): operator-facing surface থেকে provider key বাদ দেওয়ার
# জন্য anchored matcher — শুধুমাত্র পুরো identifier-এর সাথে মিললেই True।
# GOOGLE_API_KEY = GEMINI-র alias twin (config_fields AliasChoices) — নতুন
# call-site class নয়, শুধু template-বর্জনের অতিরিক্ত নাম।
_ANCHORED_PROVIDER_RES = tuple(
    re.compile(rf"^(?:{pattern})$") for pattern in PROVIDER_PATTERNS.values()
)
_GOOGLE_TWIN_RES = re.compile(rf"^GOOGLE_API_KEY{_SFX}$")

# Family bases: every inventory pattern is ``<BASE><_SFX>`` (hf = three bases).
# Suffix variants like GROQ_API_KEY_DEPLOYMENT_MONITOR are the same oil —
# template-excluded too. ANTHROPIC_API_KEY: LLM provider outside the inventory
# roster but inside the #2566 spirit (operator never asked for provider keys).
_PROVIDER_BASES: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "HF_API_KEY",
    "HUGGINGFACE_API_KEY",
    "HUGGING_FACE_API_KEY",
    "COHERE_API_KEY",
    "CEREBRAS_API_KEY",
    "KILO_API_KEY",
    "NVIDIA_API_KEY",
    "MISTRAL_API_KEY",
    "TOGETHER_API_KEY",
    "MOONSHOT_API_KEY",
    "V0_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_AI_API_KEY",
    "TOGETHER_AI_API_KEY",
)


def is_provider_key(name: str) -> bool:
    """LLM provider key identifier? (server-side oil — never operator-template-listed)."""
    if _GOOGLE_TWIN_RES.match(name):
        return True
    if any(rx.match(name) for rx in _ANCHORED_PROVIDER_RES):
        return True
    # base or family suffix: GROQ_API_KEY_DEPLOYMENT_MONITOR, ANTHROPIC_API_KEY…
    return any(name.startswith(base) for base in _PROVIDER_BASES)

# বাংলা (audit 2026-12-07): একটা provider-নাম **string literal**-এ থাকা মানেই
# key-পড়া নয়। `gateway/service/app.py` এই কারণে ভুলভাবে ধরা পড়ছিল — ওখানে
# শুধু error message ছিল:
#     "(set HF_API_KEY to enable HuggingFace-backed generation)"
# _READ_RE ফাইলের *কোথাও* os.getenv দেখলেই role=read/send বসিয়ে দিত, আর
# _ANY_KEY_RE সেই ফাইলের যেকোনো জায়গায় "HF_API_KEY" পেলেই মিলে যেত। ফলে
# একটা message-string পুরো ৪,৮৬৪-লাইনের ফাইলকে "new key call-site" বানিয়ে দিত।
#
# এখন শুধু **একই expression-এর ভেতরে** env-পড়া + key-নাম থাকলে গণনা হয়।
# এতে numbered pool (GEMINI_API_KEY_2) এবং alias-জোড়া
# (`os.getenv("A") or os.getenv("B")`) আগের মতোই ধরা পড়ে — regression নেই।
_ENV_NATIVE_RE = re.compile(
    r"os\.(?:getenv|environ\.get)\(\s*[\"'`]([A-Z][A-Z0-9_]*)"
    r"|os\.environ\[\s*[\"'`]([A-Z][A-Z0-9_]*)"
    r"|getenv\(\s*[\"'`]([A-Z][A-Z0-9_]*)"
)
_TS_ENV_RE = re.compile(
    r"(?:process\.env|Deno\.env|import\.meta\.env)\.([A-Z][A-Z0-9_]*)"
    r"|(?:process\.env|Deno\.env|import\.meta\.env)\[\s*[\"'`]([A-Z][A-Z0-9_]*)[\"'`]\s*\]"
)
# The resolver chokepoint takes the key name as its first string argument:
#   resolve_key_with_aliases("GEMINI_API_KEY", ["GOOGLE_API_KEY"])
# It must still count as a read site -- migrating raw os.getenv to the chokepoint
# improves failover, but the call site is still a place that touches a raw key,
# so hiding it would make the ratchet reward the wrong thing.
_RESOLVER_RE = re.compile(
    r"(?:resolve_key_with_aliases|resolve_numbered_key|iter_key_with_aliases|"
    r"iter_numbered_keys)\(\s*[\"'`]([A-Z][A-Z0-9_]*)"
)
_SETTINGS_ATTR_READ_RE = re.compile(
    r"settings\.(?:gemini|groq|openrouter|openai|deepseek|hf|cohere|cerebras|kilo|nvidia|"
    r"mistral|together|moonshot|v0)_api_key|\.(?:gemini|groq|openrouter|openai|deepseek|hf|"
    r"cohere|cerebras|kilo|nvidia|mistral|together|moonshot|v0)_api_key\b"
)
_ENV_NAME_RE = None  # built lazily, needs PROVIDER_PATTERNS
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
    # #2567: infrastructure/ → infra/ (লাইভ ট্রি সত্যি পথ; পুরনো prefix দিলে
    # providerVault/poolProvidersManifest chokepoint হিসেবে চিহ্নিতই হত না)।
    "infra/edge-gateway/src/lib/providerVault.ts",
    "infra/edge-gateway/src/lib/poolProvidersManifest.ts",
    "apps/core/llm/llm_gateway/",
)

# Meta-tooling: guards ABOUT provider keys are not key call-sites (#2596 E1).
EXCLUDED_FILE_MARKERS = (
    "/ops/ci/provider_key_operator_guard.py",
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


def _env_names_read(text: str) -> set[str]:
    """পাঠ করা env-var-এর নামগুলো — শুধু পড়ার expression থেকে, string literal থেকে নয়।"""
    names: set[str] = set()
    for regex in (_ENV_NATIVE_RE, _TS_ENV_RE, _RESOLVER_RE):
        for match in regex.finditer(text):
            for group in match.groups():
                if group:
                    names.add(group)
    return names


def _provider_names_in(values: set[str]) -> list[str]:
    """Env-var নামগুলো provider pattern-এর সাথে মেলাও (numbered pool সহ)।"""
    found = set()
    for name in values:
        for provider, pattern in PROVIDER_PATTERNS.items():
            if re.fullmatch(pattern, name):
                found.add(provider)
    return sorted(found)


def classify_file(text: str) -> tuple[str, list[str]]:
    """(role, providers) — role ∈ config|read|send।"""
    mentioned = sorted(
        {name for name, pattern in PROVIDER_PATTERNS.items() if re.search(pattern, text)}
    )
    env_read = _env_names_read(text)
    read_providers = _provider_names_in(env_read)
    providers = mentioned
    if not providers and not _SETTINGS_ATTR_RE.search(text):
        return "none", []
    # A file "reads" a provider key only when the read expression itself names a
    # provider env var (or goes through a settings/api_key accessor). A provider
    # name that appears only in a message/comment/map is `config`, not a read.
    # Minimal narrowing: keep the original "a read happened AND a provider key is
    # involved" shape, but source the second half from names actually read from
    # the environment rather than from any occurrence anywhere in the file.
    # Settings accessors are a read only in attribute position (`settings.groq_api_key`
    # or `.groq_api_key`), never as a bare word inside prose. The bare alternative
    # is anchored to a preceding dot so a quoted message like
    # "(set HF_API_KEY ...)" cannot make a whole module look like a key reader.
    settings_read = bool(_SETTINGS_ATTR_RE.search(text)) and bool(
        _SETTINGS_ATTR_READ_RE.search(text)
    )
    reads = bool(_READ_RE.search(text)) and (bool(read_providers) or settings_read)
    if not reads:
        # শুধু নাম-উল্লেখ (তালিকা/ম্যাপ/ডকুমেন্ট) — config শ্রেণি
        return "config", providers
    sends = bool(_SEND_RE.search(text))
    return ("send" if sends else "read"), providers


def build_inventory(root: Path, now: _dt.datetime | None = None) -> dict:
    now = now or _dt.datetime.now(_dt.UTC)
    files = []
    for rel, path in _iter_repo_files(root):
        if any(marker in f"/{rel}" for marker in EXCLUDED_FILE_MARKERS):
            continue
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
        (root / "apps" / "core").mkdir(parents=True)
        (root / "apps" / "core" / "config_classification.py").write_text(
            'SENSITIVE = ["GEMINI_API_KEY", "GROQ_API_KEY"]\n', encoding="utf-8"
        )
        (root / "apps" / "core" / "reader.py").write_text(
            'import os\nkey = os.getenv("GEMINI_API_KEY")\n', encoding="utf-8"
        )
        (root / "apps" / "core" / "sender.py").write_text(
            'import os\nimport requests\nkey = os.getenv("GROQ_API_KEY")\n'
            'requests.post(url, headers={"Authorization": f"Bearer {key}"})\n',
            encoding="utf-8",
        )
        (root / "apps" / "core" / "plain.py").write_text("x = 1\n", encoding="utf-8")
        (root / "apps" / "core" / "llm" / "llm_gateway").mkdir(parents=True)
        (root / "apps" / "core" / "llm" / "llm_gateway" / "registry.py").write_text(
            'import os\nkey = os.getenv("OPENROUTER_API_KEY")\n', encoding="utf-8"
        )
        inv = build_inventory(root, now=_dt.datetime(2026, 1, 1, tzinfo=_dt.UTC))
        by_path = {f["path"]: f for f in inv["files"]}
        assert by_path["apps/core/config_classification.py"]["role"] == "config", by_path  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["apps/core/reader.py"]["role"] == "read"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["apps/core/sender.py"]["role"] == "send"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert "plain.py" not in by_path, "key-হীন ফাইল রিপোর্টে আসবে না"  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert by_path["apps/core/llm/llm_gateway/registry.py"]["chokepoint"] is True  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert inv["totals"]["pending_migration"] == 2, inv["totals"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        assert set(inv["pending_migration_paths"]) == {"apps/core/reader.py", "apps/core/sender.py"}  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
        # providers attribute check
        assert by_path["apps/core/sender.py"]["providers"] == ["groq"]  # nosec B101 - hermetic self-test sanity assert (guard-the-guard fixture, no untrusted input)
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
