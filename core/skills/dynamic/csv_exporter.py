"""core/skills/dynamic/csv_exporter.py — Re-export SSOT for skills.dynamic.csv_exporter.

বাংলা: `skills` ও `core.skills` একই প্যাকেজ-অবজেক্ট (`core/skills/__init__.py`-এর alias +
`__path__`), তাই এখানে `from skills.dynamic.csv_exporter import *` নিজেকেই import করত —
`core.skills` আগে ইমপোর্ট হলে manifest-এর entrypoint (`skills.dynamic.csv_exporter:run`)
ভেঙে যেত। canonical ফাইলটি পথ ধরে লোড করে `run` স্পষ্টভাবে re-export করা হলো
(dependency-graph anchor অক্ষুণ্ণ: #2074)।
"""

from .. import _load_root_skill_module

CANONICAL = "skills/dynamic/csv_exporter.py"
_mod = _load_root_skill_module(CANONICAL.removeprefix("skills/"))
run = _mod.run
__all__ = ["run"]
