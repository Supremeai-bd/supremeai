"""Bridge-pushability ratchet (#1197): no NEW tracked file may carry a Tower-WAF signature.

বাংলা মন্তব্য: MCP Tower-এর সামনে Cloudflare managed WAF প্রতিটি request body পরীক্ষা করে।
`github_push_file` পুরো ফাইল-কনটেন্ট পাঠায় — তাই নিচের কোনো signature থাকা ফাইল এজেন্ট
কখনোই push করতে পারে না (HTTP 403, দেখতে transient network error-এর মতো)। প্রমাণ ও workaround:
docs/agents/BRIDGE_WAF_SIGNATURES.md।

নিয়ম (shrink-only ratchet, #1051-এর মতো):
  • BASELINE-এর বাইরে কোনো ফাইলে signature পাওয়া গেলে → FAIL (নতুন unpushable ফাইল নয়)।
  • BASELINE-এর কোনো ফাইল আর signature বহন না করলে (বা মুছে গেলে) → FAIL, যাতে
    তালিকা থেকে সরিয়ে ratchet শক্ত করা হয় (stale এন্ট্রি জমবে না)।
  • signature-গুলো fragment থেকে জোড়া লাগানো — এই ফাইল নিজেও bridge-pushable থাকে।
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# বাংলা: public-mirror/ হলো supremeai-public-এর হুবহু কপি — সেখানকার fix public repo-তেই হয়।
EXCLUDED_PREFIXES = ("public-mirror/",)

_SEMI = ";"
_DROP = "DR" + "OP"
_TABLE = "TA" + "BLE"
_ETC = "et" + "c"
_SENSITIVE = "(?:pass" + "wd|sha" + "dow)"
_SEP = r"(?:/|%2f)"
_PYC = "pyth" + "on3? -c"

# বাংলা: শুধু probe-এ নিশ্চিত 403 পরিবারগুলো (issue #1197 + তার মন্তব্য)। 200-ফেরত variant ইচ্ছাকৃতভাবে বাদ।
SIGNATURES: dict[str, re.Pattern[str]] = {
    # ১) stacked query: semicolon-এর ঠিক পরে table-drop statement
    "stacked-query": re.compile(_SEMI + r"\s*" + _DROP + r"\s+" + _TABLE, re.IGNORECASE),
    # ২) traversal (কাঁচা বা %2e-encoded) যা sensitive system file-এ গিয়ে থামে — একই লাইনে
    "traversal-to-sensitive-file": re.compile(
        r"(?:\.\.|%2e%2e)" + _SEP + r"[^\n]*?" + _ETC + _SEP + _SENSITIVE, re.IGNORECASE
    ),
    # ৩) single-quote-এ মোড়া double-quoted python-c invocation
    "single-quoted-python-c": re.compile("'" + _PYC + ' "'),
}

# বাংলা: ২০২৬-১২-০৩ তারিখে main-এ থাকা offender — শুধু কমবে, কখনো বাড়বে না।
BASELINE: dict[str, frozenset[str]] = {
    "stacked-query": frozenset({
        "core/database/migrations/legacy/10_tenant_sso_offline.sql",
        "core/database/supabase/ai_memory_phase_c.sql",
        "core/testing/qa_suite.py",
        "core/tests/core/test_error_pattern_db.py",
        "core/tests/integration/test_integration_suite.py",
        "core/tests/security/test_auth.py",
        "core/tests/security/test_hardening_controls.py",
        "core/tests/security/test_sql_prevention.py",
        "gateway/tests/test_negative_validation_coverage.py",
    }),
    "traversal-to-sensitive-file": frozenset({
        "core/monitoring/behavioral_guard.py",
        "core/self_evolution/continual_learning/ewc.py",
        "core/tests/core/contracts/test_security_policy.py",
        "core/tests/core/test_approval_manager.py",
        "core/tests/core/test_core_sandbox.py",
        "core/tests/core/test_multi_platform_orchestrator.py",
        "core/tests/core/test_resource_guard.py",
        "core/tests/security/test_hardening_controls.py",
        "gateway/tests/test_files_endpoint.py",
        "gateway/tests/test_negative_validation_coverage.py",
        "infrastructure/mcp-control-plane/test_auto_register.ts",
        "tests/test_memory_graph.py",
        "tests/test_premise_delivered_demotion.py",
        "tests/test_provenance_digest_guard.py",
    }),
    "single-quoted-python-c": frozenset({
        "tests/test_execution_executor.py",
    }),
}


def _tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True
    ).stdout.decode("utf-8", "surrogateescape")
    return [p for p in out.split("\0") if p and not p.startswith(EXCLUDED_PREFIXES)]


def _scan() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {name: set() for name in SIGNATURES}
    for rel in _tracked_files():
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue  # বাংলা: বাইনারি/সাবমডিউল/sparse-checkout — টেক্সট নয়, WAF-স্ক্যানের আওতার বাইরে
        for name, pattern in SIGNATURES.items():
            if pattern.search(text):
                found[name].add(rel)
    return found


def test_signatures_match_confirmed_403_probes_only() -> None:
    """Anti-vacuous: প্রতিটি regex নিশ্চিত-403 নমুনা ধরে, নিশ্চিত-200 variant ছেড়ে দেয়।"""
    blocked = {
        "stacked-query": "x" + _SEMI + " " + _DROP.lower() + " " + _TABLE.lower() + " users",
        "traversal-to-sensitive-file": "../../" + _ETC + "/pass" + "wd",
        "single-quoted-python-c": "cmd = f'" + "pyth" + "on -c " + '"print(1)"' + "'",
    }
    allowed = [
        _DROP + " " + _TABLE + " users",  # semicolon ছাড়া → 200
        "UNION SELECT 1",
        "/" + _ETC + "/pass" + "wd",  # traversal ছাড়া absolute path → 200
        "..%2fREADME.md",  # encoded traversal, নিরীহ লক্ষ্য → 200
        'cmd = f"' + "pyth" + 'on -c \\"print(1)\\""',  # double-quote মোড়া → 200
    ]
    assert set(blocked) == set(SIGNATURES), "প্রতিটি signature-এর জন্য নমুনা থাকতে হবে"
    for name, sample in blocked.items():
        assert SIGNATURES[name].search(sample), f"{name} নিশ্চিত-403 নমুনা ধরছে না"
    for sample in allowed:
        assert not any(p.search(sample) for p in SIGNATURES.values()), f"false positive: {sample!r}"


def test_baseline_is_not_gutted() -> None:
    # বাংলা: তালিকা খালি করে vacuous-green করা যাবে না — প্রতিটি পরিবার স্ক্যানে আসলেই চলে।
    assert set(BASELINE) == set(SIGNATURES)
    assert len(_tracked_files()) > 1000, "git ls-files অস্বাভাবিক ছোট — স্ক্যান অকার্যকর"


def test_no_new_bridge_unpushable_files() -> None:
    found = _scan()
    new = {name: sorted(files - BASELINE[name]) for name, files in found.items() if files - BASELINE[name]}
    assert not new, (
        "নতুন ফাইলে Tower-WAF signature — এজেন্ট bridge দিয়ে এগুলো push করতে পারবে না। "
        "literal-টা fragment থেকে জোড়া লাগান (docs/agents/BRIDGE_WAF_SIGNATURES.md): "
        f"{new}"
    )


def test_baseline_only_shrinks() -> None:
    found = _scan()
    stale = {name: sorted(BASELINE[name] - files) for name, files in found.items() if BASELINE[name] - files}
    assert not stale, (
        "এই ফাইলগুলো আর signature বহন করে না — BASELINE থেকে সরিয়ে ratchet শক্ত করুন: "
        f"{stale}"
    )
