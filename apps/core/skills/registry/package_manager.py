"""core/skills/registry/package_manager.py — Re-export SSOT for skills.registry.package_manager.

বাংলা: `skills` ও `core.skills` একই প্যাকেজ-অবজেক্ট (`core/skills/__init__.py`-এর alias +
`__path__`), তাই এখানে `from skills.registry.package_manager import *` নিজেকেই import করত —
`core.skills` আগে ইমপোর্ট হলে shim-এ কোনো public নাম থাকত না। canonical ফাইলটি পথ ধরে লোড
করে public নামগুলো re-export করা হলো (dependency-graph anchor অক্ষুণ্ণ: #2074)।
`pkg=__package__`: canonical কপির relative import (`.manifest_schema`, `.progressive_loader`)
এই shim যে package namespace-এ আছে ঠিক সেখানেই সমাধান হয় — আলাদা package object বা
ভিন্ন `ManifestError` class তৈরি হয় না।
"""

from .. import _load_root_skill_module

_CANONICAL = "skills/registry/package_manager.py"
_mod = _load_root_skill_module(_CANONICAL.removeprefix("skills/"), pkg=__package__)
globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})
