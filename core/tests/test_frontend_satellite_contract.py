"""Frontend satellite (supremeai-studio) VITE contract suite.

বাংলা: এই চুক্তি-ফাইলগুলোর canonical বাসা satellite supremeai-studio repo
(``frontend/``, ``specs/``, ``docs/deployment/``) — satellite সবসময় গিট-ট্রির
অংশ নয়। suite-টি ``core/tests/conftest.py``-এর collection-gate দ্বারা গেট করা:
satellite থাকলে স্বাভাবিকভাবেই collect+run হয়, না থাকলে collect-ই হয় না (সৎ
অনুপস্থিতি — নতুন skip-marker constitution test_guard-ব্লকড, তাই গেটিং
collection-লেভেলে)।

The frontend bakes ``import.meta.env.VITE_*`` values at BUILD time — after deploy they
are immutable, so contract drift here is a production-incident class (silently undefined
API URLs, broken admin routing). This suite enforces, with zero frontend build required:

1. **Resolution chain intact** — ``frontend/src/utils/api.ts`` must keep the
   user-portal alias chain (``VITE_USER_BACKEND`` → ``VITE_API_BASE`` →
   ``VITE_API_URL`` → ``VITE_BACKEND_URL``), the admin fallback
   (``VITE_ADMIN_BACKEND`` → user URL), and the production missing-backend guard.
2. **Spec sync** — ``specs/001-dynamic-production-configuration/contracts/config-contract.md``
   still lists the canonical frontend keys.
3. **Declaration baseline** — every ``VITE_`` var referenced in ``frontend/src`` must be
   declared in ``vite-env.d.ts`` OR belong to the locked ``KNOWN_UNDECLARED`` baseline.
   Shrinking the baseline is welcome; adding new undeclared usage fails (silent-undefined
   baking guard).
4. **Type↔build sync** — ``__APP_BUILD_TIME__`` declared in d.ts is defined in
   ``vite.config.ts``.
5. **apiClient frozen baseline** — the vitest suite + vitest-as-runner contract
   stays in the satellite repo (CI frontend job runs it there).
6. **ENV_EVIDENCE_MATRIX.md** records the build-time immutability note for the canonical pair.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend"
SRC = FRONTEND / "src"

CANONICAL_TRIO = ("VITE_API_URL", "VITE_USER_BACKEND", "VITE_ADMIN_BACKEND")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _read(path: Path) -> str:
    assert path.exists(), f"required contract file missing: {path}"
    return path.read_text(encoding="utf-8")


def _used_vite_vars() -> set[str]:
    """Every import.meta.env.VITE_* identifier referenced in frontend source."""
    used: set[str] = set()
    pattern = re.compile(r"import\.meta\.env\.(VITE_[A-Z0-9_]+)")
    for path in SRC.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
            continue
        used.update(pattern.findall(path.read_text(encoding="utf-8", errors="replace")))
    return used


def _declared_vite_vars() -> set[str]:
    dts = _read(FRONTEND / "src" / "vite-env.d.ts")
    return set(re.findall(r"readonly\s+(VITE_[A-Z0-9_]+)", dts))


#: Pre-existing drift locked at check introduction (2026-09-15, PR: vite-build-contract).
#: These VITE_ vars are referenced in frontend/src but not declared in vite-env.d.ts —
#: runtime behaviour relies on the `||` fallback chains in utils/api.ts, so they work,
#: but TypeScript autocompletion/typing is blind to them. Owner may close them by adding
#: `readonly <VAR>?: string;` declarations; this set may only SHRINK.
KNOWN_UNDECLARED: frozenset[str] = frozenset()
#: 2026-09-19 (issue #554 / FE-12, PR #658): every previously-undocumented
#: VITE_* read gained an explicit ``vite-env.d.ts`` declaration, so the
#: baseline shrank to empty — the contract's intended end state.


# ---------------------------------------------------------------------------
# 1 — resolution chain + production guard in utils/api.ts
# ---------------------------------------------------------------------------
def test_user_backend_alias_chain_order():
    api_ts = _read(SRC / "utils" / "api.ts")
    chain = re.findall(r"import\.meta\.env\.(VITE_[A-Z0-9_]+)", api_ts)
    user_chain = [
        v
        for v in ("VITE_USER_BACKEND", "VITE_API_BASE", "VITE_API_URL", "VITE_BACKEND_URL")
        if v in chain
    ]
    assert user_chain == [
        "VITE_USER_BACKEND",
        "VITE_API_BASE",
        "VITE_API_URL",
        "VITE_BACKEND_URL",
    ], (
        f"user-portal alias chain drifted: {user_chain} — contract requires "
        "VITE_USER_BACKEND first, legacy aliases as fallbacks"
    )


def test_admin_backend_falls_back_to_user_url():
    api_ts = _read(SRC / "utils" / "api.ts")
    assert re.search(
        r"normalizeBackendUrl\(import\.meta\.env\.VITE_ADMIN_BACKEND\)\s*\|\|\s*USER_BACKEND_URL",
        api_ts,
    ), "admin portal must fall back to the user backend URL when VITE_ADMIN_BACKEND is unset"


def test_production_missing_backend_guard():
    api_ts = _read(SRC / "utils" / "api.ts")
    assert "backendMissing: boolean = import.meta.env.PROD && !USER_BACKEND_URL" in api_ts, (
        "production guard (PROD && !USER_BACKEND_URL) must stay on backendMissing"
    )
    assert "required in production" in api_ts, "operator-facing production error message missing"


# ---------------------------------------------------------------------------
# 2 — spec contract sync
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("var", ("VITE_USER_BACKEND", "VITE_ADMIN_BACKEND"))
def test_config_contract_doc_lists_frontend_keys(var: str):
    doc = _read(
        REPO_ROOT
        / "specs"
        / "001-dynamic-production-configuration"
        / "contracts"
        / "config-contract.md"
    )
    assert f"`{var}`" in doc, f"{var} dropped from the config-contract spec — resync required"


# ---------------------------------------------------------------------------
# 3 — declaration baseline (silent-undefined baking guard)
# ---------------------------------------------------------------------------
def test_every_used_vite_var_is_declared_or_baseline_locked():
    used, declared = _used_vite_vars(), _declared_vite_vars()
    undeclared = used - declared
    novel = undeclared - KNOWN_UNDECLARED
    assert not novel, (
        f"NEW undeclared VITE_ vars referenced in frontend/src without a vite-env.d.ts "
        f"declaration (silent undefined at build time): {sorted(novel)}. Either declare "
        "them in vite-env.d.ts or add to KNOWN_UNDECLARED with owner sign-off."
    )


def test_declaration_baseline_only_shrinks():
    used, declared = _used_vite_vars(), _declared_vite_vars()
    still_undeclared = used - declared
    stale_entries = KNOWN_UNDECLARED - still_undeclared
    assert not stale_entries, (
        f"KNOWN_UNDECLARED contains vars now declared or unused: {sorted(stale_entries)}. "
        "Shrink the baseline — that is the contract improving."
    )


def test_canonical_primary_vars_declared():
    declared = _declared_vite_vars()
    assert "VITE_USER_BACKEND" in declared and "VITE_API_URL" in declared, (
        "primary user-portal vars must stay declared in vite-env.d.ts"
    )


# ---------------------------------------------------------------------------
# 4 — d.ts ↔ vite.config build-time define sync
# ---------------------------------------------------------------------------
def test_app_build_time_defined_in_vite_config():
    dts = _read(FRONTEND / "src" / "vite-env.d.ts")
    config = _read(FRONTEND / "vite.config.ts")
    if "__APP_BUILD_TIME__" in dts:
        assert "__APP_BUILD_TIME__" in config, (
            "__APP_BUILD_TIME__ declared in vite-env.d.ts but not defined in vite.config.ts "
            "— production build would leave the constant undefined"
        )


# ---------------------------------------------------------------------------
# 5 — ENV_EVIDENCE_MATRIX.md records build-time immutability for the canonical pair
# ---------------------------------------------------------------------------
def test_manual_steps_documents_vite_build_immutability():
    doc = _read(REPO_ROOT / "docs" / "deployment" / "ENV_EVIDENCE_MATRIX.md")
    assert "VITE_USER_BACKEND" in doc and "VITE_ADMIN_BACKEND" in doc, (
        "ENV_EVIDENCE_MATRIX.md must keep the canonical frontend pair in the env evidence matrix"
    )
    assert "cannot be changed after deployment" in doc, (
        "build-time immutability warning missing from ENV_EVIDENCE_MATRIX.md"
    )


# ---------------------------------------------------------------------------
# 6 — apiClient frozen baseline registry (vitest suite existence guard)
# ---------------------------------------------------------------------------
class TestFrontendBaselineRegistry:
    """apiClient-এর frozen baseline হলো vitest suite — এর অস্তিত্ব guard করি।

    রান: ``cd frontend && bun run test`` (vitest run) — CI-এর frontend job
    এটা চালায়; এই registry test নিশ্চিত করে ফাইলটা সরিয়ে ফেলা
    গেলে সেটা silent হবে না।
    """

    def test_apiclient_baseline_suite_exists(self):
        assert (SRC / "services" / "apiClient.ts").is_file()
        assert (SRC / "services" / "apiClient.test.ts").is_file()

    def test_vitest_is_the_frontend_test_runner(self):
        pkg = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
        assert pkg["scripts"]["test"] == "vitest run"
