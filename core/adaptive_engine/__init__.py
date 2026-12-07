"""core.adaptive_engine package — dual-namespace bridge.

ঐতিহাসিকভাবে namespace package (``__init__.py`` ছাড়া): ``adaptive_engine``
ও ``core.adaptive_engine`` দুই নামে দুটি আলাদা package object তৈরি হতো
(boot audit-এ DIFF)। এই module দুই নামেই একই package object register
করে। Leaf module-গুলো নিজে নিজে alias করে (যেমন ``_store.py``); এখানে
কোনো submodule import নেই — package import side-effect-free রাখাই উদ্দেশ্য।
"""

import sys as _sys

_sys.modules.setdefault("adaptive_engine", _sys.modules[__name__])
_sys.modules.setdefault("core.adaptive_engine", _sys.modules[__name__])
