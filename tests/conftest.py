"""Shared pytest bootstrap: put the repo root on sys.path.

Without this, suites importing the ``scripts.*`` namespace package (e.g.
``from scripts.ci.federation_ci_watchdog import ...``) fail on clean CI
harnesses that invoke pytest directly, because pytest prepends the test
directory â€” not the repo root â€” to sys.path.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))




# Shared fixtures dir on sys.path so gateway-service tests can import the
# file-path module loader (deep audit 2026-11-28: one place, no per-file
# boilerplate for the anti-duplication guard to flag).
import sys as _sys
from pathlib import Path as _Path

_FIXTURES_DIR = str(_Path(__file__).resolve().parent / "fixtures")
if _FIXTURES_DIR not in _sys.path:
    _sys.path.insert(0, _FIXTURES_DIR)

# বাংলা (2026-12-03): token-ওয়ালা sandbox-এ কোনো টেস্ট যেন লাইভ GitHub-এ লিখতে না পারে — শেয়ার্ড নিরাপত্তা-জাল।
import importlib.util as _ilu
from pathlib import Path as _Path_nlg

_spec = _ilu.spec_from_file_location("_no_live_github", _Path_nlg(__file__).resolve().parents[1] / "tests" / "fixtures" / "no_live_github.py")
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_no_live_github_credentials = _mod._no_live_github_credentials
