"""স্ট্যান্ডঅ্যালোন-রান bootstrap — শেয়ার্ড একক-পথ হেল্পার (single-path)।

বাংলা: `python3 scripts/ci/<x>.py` সরাসরি-রানে sys.path[0] = scripts/ci — repo-root
না-থাকলে `from scripts.ci...` ইমপোর্ট ModuleNotFoundError (live: ops-maintenance
auto-PR জব 2026-12-01, run 46741281182)। প্রতি-ফাইলে ইনলাইন-ব্লক কপি করলে
detect_new_duplicates-র‌্যাচেট + boundary-guard ব্লক করে ("extract a shared
scripts/ci helper module") — তাই একমাত্র এই মডিউলই bootstrap-এর SSOT।

ব্যবহার (কোনো কল নেই, import-সাইড-ইফেক্টই সব):
    import _repo_bootstrap  # noqa: F401  — এরপরেই scripts.*-import লিখো
"""

import os as _os
import sys as _sys

_REPO_ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
if _REPO_ROOT not in _sys.path:
    _sys.path.insert(0, _REPO_ROOT)
