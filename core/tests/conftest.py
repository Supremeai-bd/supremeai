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

import pytest_asyncio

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


@pytest_asyncio.fixture
async def client():
    """আসল অ্যাপের উপর httpx AsyncClient (ASGITransport) — missions/runs API টেস্টের শেয়ার্ড প্রবেশপথ।"""
    from httpx import ASGITransport, AsyncClient

    from core.app import app as application

    async with AsyncClient(
        transport=ASGITransport(app=application),
        base_url="http://testserver",
    ) as http:
        yield http
    # বাংলা: principal-fixture-রা এখানে override বসায় — টেস্ট-শেষে পরিষ্কার
    # (cross-test bleed বন্ধ; fail-closed hygiene)।
    application.dependency_overrides.clear()

# বাংলা (2026-12-03): token-ওয়ালা sandbox-এ কোনো টেস্ট যেন লাইভ GitHub-এ লিখতে না পারে — শেয়ার্ড নিরাপত্তা-জাল।
import importlib.util as _ilu
from pathlib import Path as _Path_nlg

_spec = _ilu.spec_from_file_location("_no_live_github", _Path_nlg(__file__).resolve().parents[2] / "tests" / "fixtures" / "no_live_github.py")
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_no_live_github_credentials = _mod._no_live_github_credentials
