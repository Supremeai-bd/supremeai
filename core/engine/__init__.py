"""core.engine package — dual-namespace bridge.

ঐতিহাসিকভাবে namespace package (``__init__.py`` ছাড়া): ``engine``
ও ``core.engine`` দুই নামে দুটি আলাদা package object তৈরি হতো
(boot audit-এ DIFF)। এই module দুই নামেই একই package object register
করে। এখানে কোনো submodule import নেই — package import
side-effect-free রাখাই উদ্দেশ্য।
"""

import sys as _sys

_sys.modules.setdefault("engine", _sys.modules[__name__])
_sys.modules.setdefault("core.engine", _sys.modules[__name__])
