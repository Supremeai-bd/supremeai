"""Shared pytest bootstrap: put the repo root on sys.path.

Without this, suites importing the ``scripts.*`` namespace package (e.g.
``from scripts.ci.federation_ci_watchdog import ...``) fail on clean CI
harnesses that invoke pytest directly, because pytest prepends the test
directory â€” not the repo root â€” to sys.path.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_APPS = _ROOT / "apps"
for _p in (str(_APPS), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)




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


# বাংলা (issue #1012 PR CI): trace_* এন্ট্রি-পয়েন্ট টেস্টের শেয়ার্ড fake-tracer ফিক্সচার।
# প্রতিচ্ছবি-স্টাব একস্থানে (jscpd anti-duplication guard-এর নির্দেশনা অনুযায়ী) —
# প্রতিটি টেস্ট এখন কেবল span_attr_capture(tm) কল করে; স্টাব আর প্রতিটি ফাইলে কপি হয় না।
import pytest as _pytest
from unittest.mock import MagicMock as _MagicMock


@_pytest.fixture()
def span_attr_capture(monkeypatch):
    """trace_* কলের attributes ক্যাপচারকারী fake tracer ইনস্টল করে।

    রিটার্ন: ফ্যাক্টরি — ``captured = span_attr_capture(tm)`` কল করলে tm._tracer
    প্রতিস্থাপিত হয় ও captured-dict ফেরত দেয়; টেস্ট শেষে monkeypatch নিজেই ফেরত বসায়।
    """
    def _install(tm):
        tracer = _MagicMock()
        captured: dict = {}

        def start(name, attributes=None, **kwargs):
            captured["attributes"] = attributes
            return _MagicMock()

        tracer.start_as_current_span = _MagicMock(side_effect=start)
        monkeypatch.setattr(tm, "_tracer", tracer)
        return captured

    return _install
