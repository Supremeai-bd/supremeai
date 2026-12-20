"""core/skills/sandbox/executor.py — Re-export SSOT for skills.sandbox.executor.

বাংলা: `skills` ও `core.skills` একই প্যাকেজ-অবজেক্ট (`core/skills/__init__.py`-এর alias +
`__path__`), তাই এখানে `from skills.sandbox.executor import *` নিজেকেই import করত —
`core.skills` আগে ইমপোর্ট হলে shim-এ কোনো public নাম থাকত না। canonical ফাইলটি পথ ধরে লোড
করে public নামগুলো re-export করা হলো (dependency-graph anchor অক্ষুণ্ণ: #2074)।
"""

from .. import _load_root_skill_module

_CANONICAL = "skills/sandbox/executor.py"
_mod = _load_root_skill_module(_CANONICAL.removeprefix("skills/"))
globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})
