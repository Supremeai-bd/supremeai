"""core/skills/dynamic/text_summarizer.py — Re-export SSOT for skills.dynamic.text_summarizer.

বাংলা: `skills` ও `core.skills` একই প্যাকেজ-অবজেক্ট (`core/skills/__init__.py`-এর alias +
`__path__`), তাই এখানে `from skills.dynamic.text_summarizer import *` নিজেকেই import করত —
`core.skills` আগে ইমপোর্ট হলে manifest-এর entrypoint
(`skills.dynamic.text_summarizer:run`) ভেঙে যেত। canonical ফাইলটি পথ ধরে লোড করে `run`
স্পষ্টভাবে re-export করা হলো (dependency-graph anchor অক্ষুণ্ণ: #2074)।
"""

import importlib.util
import sys
from pathlib import Path

_CANONICAL = (
    Path(__file__).resolve().parents[3] / "skills" / "dynamic" / "text_summarizer.py"
)
_spec = importlib.util.spec_from_file_location(
    "skills._root_dynamic_text_summarizer", _CANONICAL
)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _mod
_spec.loader.exec_module(_mod)

run = _mod.run
__all__ = ["run"]
