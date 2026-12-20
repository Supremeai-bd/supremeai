import os
import sys
from pathlib import Path

# বাংলা মন্তব্য: core/tests/conftest.py-এর একই চুক্তি — gateway টেস্টগুলো core.app import করে, আর
# AuthMiddleware শুধু ALLOW_TEST_AUTH_BYPASS=true থাকলে টেস্ট-principal দেয় (production-এ
# is_bypass_allowed সবসময় False)। আগে এটা কেবল অন্য কোনো test module import-time-এ সেট করলে
# কাজ করত — ফলে টেস্ট একা চালালে 401, সবার সাথে চালালে pass (order-নির্ভর)। এখন conftest-এই।
os.environ.setdefault("ALLOW_TEST_AUTH_BYPASS", "true")

# বাংলা মন্তব্য (prod-audit P1-5): ENCRYPTION_KEY-এর production default থেকে public test-key
# সরানো হয়েছে; gateway test-env-এও explicit test-only key দিন (core/conftest-এর একই প্যাটার্ন)।
# এটি না থাকলে byoc router-এর encryption init ব্যর্থ হয়ে পুরো router mount skip হয় (404)।
os.environ.setdefault("ENCRYPTION_KEY", "FalNfKbTDxppwclB9uXPLT2-e_bOPRI8nAtfGSx3a8s=")

_gw = Path(__file__).resolve().parent.parent
_repo = _gw.parent
_core = _repo / "core"
# Core owns the flat api/models/agents namespaces. Gateway's legacy service
# imports still need its directory, but it must never shadow those namespaces.
for _p in (_gw, _repo, _core):
    if str(_p) in sys.path:
        sys.path.remove(str(_p))
    sys.path.insert(0, str(_p))

# বাংলা মন্তব্য (M17 root-cause): pytest pythonpath একসাথে repo root ও core/ দেয় —
# ফলে `core.X` ও flat `X` দুই আলাদা module object হয়ে dual-tree (route-shadow,
# monkeypatch নিঃশব্দে অকার্যকর) হত। conftest-ই টেস্ট-প্রসেসের প্রথম কোড — এখানেই
# unifier ইনস্টল করলে সব subtree (api, adaptive_engine, middleware, …) এক নামস্থানে।
try:
    from core.api import _install_twin_finder

    _install_twin_finder()
except Exception:  # noqa: BLE001 - conftest must never break collection
    pass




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
