"""core.adaptive_engine package — dual-namespace bridge.

ঐতিহাসিকভাবে namespace package (``__init__.py`` ছাড়া): ``adaptive_engine``
ও ``core.adaptive_engine`` দুই নামে দুটি আলাদা package object তৈরি হতো
(boot audit-এ DIFF)। এই module দুই নামেই একই package object register
করে। Leaf module-গুলো নিজে নিজে alias করে (যেমন ``_store.py``); এখানে
কোনো submodule import নেই — package import side-effect-free রাখাই উদ্দেশ্য।

Parent-attribute registration: short-first import (``import
adaptive_engine`` আগে, ``core`` লোড হওয়ার আগে) হলে sys.modules alias
তৈরি হয়, কিন্তু import system ``core`` package-এ ``adaptive_engine``
attribute বসায় না — attribute walk ব্যর্থ হয়। তাই bridge নিজে parent
attribute-ও বসায়; ``core`` import-light (#1347 lazy surface) বলে এখানে
import করা নিরাপদ।
"""

import sys as _sys

_self = _sys.modules[__name__]
_sys.modules.setdefault("adaptive_engine", _self)
_sys.modules.setdefault("core.adaptive_engine", _self)

_core = _sys.modules.get("core")
if _core is None:
    try:
        import core as _core  # noqa: PLC0415 — bridge must run at package import
    except ImportError:
        _core = None
if _core is not None:
    _core.__dict__.setdefault("adaptive_engine", _self)
