"""স্ট্যান্ডঅ্যালোন-রান bootstrap — শেয়ার্ড একক-পথ হেল্পার (single-path)।

বাংলা: `python3 ops/ci/<x>.py` সরাসরি-রানে sys.path[0] = ops/ci — repo-root
না-থাকলে `from ops.ci...` ইমপোর্ট ModuleNotFoundError (live: ops-maintenance
auto-PR জব 2026-12-01, run 46741281182)। প্রতি-ফাইলে ইনলাইন-ব্লক কপি করলে
detect_new_duplicates-র‌্যাচেট + boundary-guard ব্লক করে ("extract a shared
ops/ci helper module") — তাই একমাত্র এই মডিউলই bootstrap-এর SSOT।

ব্যবহার (কোনো কল নেই, import-সাইড-ইফেক্টই সব):
    import _repo_bootstrap  # noqa: F401  — এরপরেই scripts.*-import লিখো
"""

import os as _os
import sys as _sys

_REPO_ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
# বাংলা: root আগে থাকলে সরানো/যোগ করার দরকার নেই; নইলে PYTHONPATH-এর
# সমনাম package যেন বিশ্বস্ত checkout-এর ops/core-কে ছায়া না করে।
if not _sys.path or _sys.path[0] != _REPO_ROOT:
    while _REPO_ROOT in _sys.path:
        _sys.path.remove(_REPO_ROOT)
    _sys.path.insert(0, _REPO_ROOT)
# batch2: core/gateway/browser now live under apps/ — keep them importable as
# top-level packages (core, gateway, browser) for standalone script runs.
_APPS_ROOT = _os.path.join(_REPO_ROOT, "apps")
if _APPS_ROOT not in _sys.path:
    _sys.path.insert(1, _APPS_ROOT)
