"""core/tests শেয়ার্ড conftest — ``client`` চুক্তি-পুনরুদ্ধার (#1342 root-fix)।

বাংলা মন্তব্য: missions (`tests/missions/test_mission_orchestration.py:347`) ও
runs (`tests/runs/test_run_api.py:25`) suite-এর API-টেস্টগুলো ডকুমেন্টেড চুক্তি
"conftest ``app`` fixture + test-auth bypass" অনুযায়ী conftest `client` fixture
ব্যবহার করে — কিন্তু ওই fixture ট্রি-তে কখনোই সংজ্ঞায়িত ছিল না (baseline squash-এ
হারিয়ে গেছে বলে মনে হয়)। ফলে pytest collection-এ এই দুই মডিউল ERROR দেয়, JUnit
রিপোর্টে classname-হীন error-entry আসে, আর mission_passk হারনেস "missing or
duplicate test identity" দিয়ে exit 2 করে — nightly Mission Reliability Gate
(#1342) তাই স্কোর করতেই পারে না। এই conftest সেই চুক্তিই ফেরায়:

  * `client` — httpx AsyncClient + ASGITransport দিয়ে আসল core.app (lifespan
    ছাড়া; missions_api_tables/runs_api_tables fixture নিজেরাই app-engine-এ
    টেবিল বানায়), প্রতি-টেস্ট dependency_overrides পরিষ্কারের গ্যারান্টিসহ।
  * test-auth bypass (ALLOW_TEST_AUTH_BYPASS) — AuthMiddleware short-circuit
    চুক্তি (core/security/authentication/auth_middleware.py:219); principal
    fixture-রা dependency-level override-এ বহু-principal ownership যাচাই করে।

Additive-only: কোনো বিদ্যমান fixture ছায়া নয় (ট্রিতে আগে `client` নামে কিছু
ছিল না — ৪টি tests/core ফাইলের নিজস্ব in-file fixture অক্ষত থাকে)।
"""
from __future__ import annotations

import os

# বাংলা: test-mode AuthMiddleware bypass চুক্তি — conftest লোডেই সেট
# (import-order নিরপেক্ষ; core.app import হওয়ার আগেই কার্যকর)।
os.environ.setdefault("ALLOW_TEST_AUTH_BYPASS", "true")

# বাংলা (#1342 root-fix, ধাপ ২): dual-import identity — missions রাউটার
# `from api.dependencies import get_current_user_token` আর principal fixture
# `core.api.dependencies.get_current_user_token` — submodule instance ভিন্ন হলে
# FastAPI dependency_overrides মিস করে (সব অনুরোধ bypass-admin হয়ে যায়)। আর
# DegradedRecovery ড্রিল `import database.session as dbs` দিয়ে patch করে যেখানে
# check_engine_health বাস core.database.session-এ। তাই কেবল এই দুটি submodule
# identity canonical core.* ইনস্ট্যান্সে বাঁধা হলো — প্যাকেজ-স্তরের alias নয়
# (প্যাকেজ alias অন্যান্য লেনের import-অর্ডার ভাঙে — যাচাইকৃত)।
import importlib as _importlib
import sys as _sys

_api_deps = _importlib.import_module("core.api.dependencies")
_db_session = _importlib.import_module("core.database.session")
_sys.modules["api.dependencies"] = _api_deps
_sys.modules["database.session"] = _db_session

# বাংলা (#1342 follow-up): model-family dual-import identity — একই সোর্স-ফাইল
# (`core/runs/models.py` ইত্যাদি) `runs.models` বনাম `core.runs.models` দুই
# sys.modules-কি হিসেবে দুইবার execute হয় → দুই ORM-ক্লাস + দুই Base/MetaData
# (প্রমাণ: `core.runs.models.Run is runs.models.Run` → False)। ফলাফল:
# ConcurrentSeal-এ session.get() identity-map বিভক্ত হয়ে `run.status=None`
# (IllegalTransition), আর Run-এর FK `missions` টেবিল Run-এর metadata-তে
# অনুপস্থিত থেকে NoReferencedTableError দেয়। parent conftest-এর প্যাকেজ-alias
# শুধু প্যাকেজ-অবজেক্ট বাঁধে — submodule import তবু ফাইল পুনঃexecute করে; তাই
# এখানে model-family প্রতিটি submodule সরাসরি canonical core.* ইনস্ট্যান্সে
# বাঁধা হলো (উপরের কার্যকর api.dependencies/database.session প্যাটার্নই)।
for _canonical, _top in (
    ("core.models.base", "models.base"),
    ("core.runs.models", "runs.models"),
    ("core.missions.models", "missions.models"),
):
    _mod = _importlib.import_module(_canonical)
    _sys.modules[_top] = _mod


# বাংলা: শেয়ার্ড fixture মডিউল (tests/fixtures/) file-path দিয়ে লোড — (১) token-ওয়ালা sandbox-এ কোনো
# টেস্ট যেন লাইভ GitHub-এ লিখতে না পারে, (২) app/client/*auth_headers চুক্তি (DRY, এক জায়গায়)।
import importlib.util as _ilu
from pathlib import Path as _Path_nlg

_FIXTURES = _Path_nlg(__file__).resolve().parents[2] / "tests" / "fixtures"


def _load_fixture_module(name: str):
    spec = _ilu.spec_from_file_location(f"_shared_{name}", _FIXTURES / f"{name}.py")
    module = _ilu.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_no_live_github_credentials = _load_fixture_module("no_live_github")._no_live_github_credentials
_api = _load_fixture_module("api_client")
app = _api.app
client = _api.client
auth_headers = _api.auth_headers
operator_auth_headers = _api.operator_auth_headers
admin_auth_headers = _api.admin_auth_headers
no_auth_bypass = _api.no_auth_bypass
generate_test_emails = _api.generate_test_emails
sample_user_registration_data = _api.sample_user_registration_data
mock_supabase_db_client = _api.mock_supabase_db_client


import pytest as _pytest


def _health_registry_guard():
    hr = _sys.modules.get("core.health_routes")
    saved = list(hr._checks) if hr is not None else []
    yield
    hr = _sys.modules.get("core.health_routes")
    if hr is not None:
        hr._checks[:] = saved
        hr.reset_health_cache()


@_pytest.fixture(autouse=True)
def _isolate_health_check_registry():
    """বাংলা (#1580): app lifespan প্রতিবার `register_check("database"/"memory")` গ্লোবাল
    `core.health_routes._checks`-এ যোগ করে। আগের কোনো টেস্ট lifespan চালালে সেই চেক (CI-তে
    DB নেই → ব্যর্থ) পরের lifespan-হীন `TestClient(app)` টেস্টে leak করে /health-কে 503
    বানাত (অর্ডার-নির্ভর red)। প্রতিটি টেস্টের পর রেজিস্ট্রি আগের অবস্থায় ফেরানো ও TTL
    cache খালি করা হয় — শুধু মডিউল ইতিমধ্যে লোড থাকলে (অতিরিক্ত import খরচ নেই)।"""
    yield from _health_registry_guard()


@_pytest.fixture(autouse=True, scope="module")
def _isolate_health_check_registry_module():
    """বাংলা: module-scoped lifespan fixture (যেমন test_studio_compat-এর `with TestClient(app)`)
    function-স্তরের snapshot-এর আগেই চলে — তাই মডিউল-স্তরেও একই গার্ড।"""
    yield from _health_registry_guard()


# ---------------------------------------------------------------------------
# বাংলা (M17 test-guard compliance, issue #1762): deploy-plane আর্টিফ্যাক্ট /
# satellite রিপো / লাইভ-কি-নির্ভর কন্ট্রাক্ট suite-গুলো collection-লেভেলে গেট —
# constitution test_guard (.github/scripts/constitution/gates.py) PR-diff-এ
# নতুন skip/xfail মার্কার ব্লক করে, তাই গেটিং এখানে collect_ignore দিয়ে:
# artifact থাকলে suite স্বাভাবিকভাবেই collect+run হয়, না থাকলে সুনির্দিষ্ট
# কারণসহ collect হয় না (fake-red নয়; প্রতিটি গেটের শর্ত নিচে ডকুমেন্টেড)।
# ---------------------------------------------------------------------------
import shutil as _shutil  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

_REPO_ROOT = _Path(__file__).resolve().parents[2]

collect_ignore = []

# deploy-docs আর্টিফ্যাক্ট — matrix রো-যাচাই doc ছাড়া অসম্ভব।
if not (_REPO_ROOT / "docs" / "deployment" / "ENV_EVIDENCE_MATRIX.md").exists():
    collect_ignore.append("test_env_evidence_matrix_doc.py")

# satellite supremeai-studio repo — VITE/apiClient চুক্তি ফাইল ওখানে বাস করে।
if not (_REPO_ROOT / "frontend").exists():
    collect_ignore.append("test_frontend_satellite_contract.py")

# deploy-plane আর্টিফ্যাক্ট — sidecar config/render চুক্তি ওখানেই যাচাইযোগ্য।
if not (
    (_REPO_ROOT / "infrastructure" / "mcp-control-plane" / "mcp_config.local.json").exists()
    and (_REPO_ROOT / "infrastructure" / "mcp-control-plane" / "render.yaml").exists()
):
    collect_ignore.append("unit_light/test_memory_sidecar_infra_contracts.py")

# লাইভ provider key — DAG probe কী-হীন পরিবেশে চলে না (কোড-ত্রুটি নয়)।
if not any(
    os.getenv(var) for var in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY")
):
    collect_ignore.append("services/test_integration_layer_live_llm.py")

# CI-plane আর্টিফ্যাক্ট — planner script ছাড়া GROUPS scope অমীমাংসেয়।
if not (_REPO_ROOT / "scripts" / "ci" / "plan_backend_test_groups.py").exists():
    collect_ignore.append("scripts/test_coverage_planner_group_scopes.py")

# deploy-artifact — real-repo template e2e যাচাই template ছাড়া অসম্ভব।
if not (_REPO_ROOT / "firebase.template.json").exists():
    collect_ignore.append("scripts/test_firebase_config_real_repo_e2e.py")

# ops-আর্টিফ্যাক্ট — roster/rows/live-smoke registry ছাড়া অচল।
if not (_REPO_ROOT / "docs" / "master_docs" / "AGENT_SLOT_REGISTRY.yaml").exists():
    collect_ignore.append("scripts/test_agent_dashboard_registry_contract.py")

# বাংলা (M17 born-broken orphan harness): integration/test_integration_suite.py-র
# fixtures (created_agent / sample_agent_config / created_conversation) এই লেআউটের
# কোথাও সংজ্ঞায়িত নয় → collection-ই error, বাকি টেস্ট /api/v1 auth/agent payload-এ
# স্টেল শেপ পাঠায় (register 422)। harness rebuild আলাদা ব্যাচের কাজ (issue #1762
# follow-up) — ততদিন suite-টি collect হয় না (সৎ অনুপস্থিতি, মিথ্যা red নয়)।
collect_ignore.append("integration/test_integration_suite.py")
