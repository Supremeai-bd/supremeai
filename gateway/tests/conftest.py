import sys
from pathlib import Path

_gw = Path(__file__).resolve().parent.parent
_repo = _gw.parent
_core = _repo / "core"
# Core owns the flat api/models/agents namespaces. Gateway's legacy service
# imports still need its directory, but it must never shadow those namespaces.
for _p in (_gw, _repo, _core):
    if str(_p) in sys.path:
        sys.path.remove(str(_p))
    sys.path.insert(0, str(_p))




# বাংলা (2026-12-03): token-ওয়ালা sandbox-এ কোনো টেস্ট যেন লাইভ GitHub-এ লিখতে না পারে — শেয়ার্ড নিরাপত্তা-জাল।
import importlib.util as _ilu
from pathlib import Path as _Path_nlg

_spec = _ilu.spec_from_file_location("_no_live_github", _Path_nlg(__file__).resolve().parents[2] / "tests" / "fixtures" / "no_live_github.py")
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_no_live_github_credentials = _mod._no_live_github_credentials
