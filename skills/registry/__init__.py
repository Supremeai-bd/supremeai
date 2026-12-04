"""supremeai-skills registry: manifest schemas and descriptors."""

# বাংলা মন্তব্য (#1580): আগে `..skill_registry` (ফাইলটি নেই) ও `..registry` (নিজেকেই import)
# দুটোই ব্যর্থ হয়ে `SkillRegistry = None` হতো — ফলে `skills.installer.SkillInstaller()` (registry
# না দিলে) `None()` ডেকে TypeError দিত। এখন core-এর মতোই SSOT `core/skills/registry.py` লোড করা
# হয় একই module নাম `skills._db_registry`-এ (আগে লোড থাকলে সেটিই পুনঃব্যবহার — একটিই instance)।
import importlib.util as _ilu
import sys as _sys
from pathlib import Path as _Path

from .manifest_schema import (
    CapabilityDescriptor,
    ManifestError,
    parse_cursor_plugin,
    parse_skill_md,
)
from .progressive_loader import ProgressiveLoader

_reg_mod = _sys.modules.get("skills._db_registry")
if _reg_mod is None:
    _reg_file = _Path(__file__).resolve().parents[2] / "core" / "skills" / "registry.py"
    _spec = _ilu.spec_from_file_location("skills._db_registry", _reg_file)
    if _spec is None or _spec.loader is None:
        raise ImportError(f"SkillRegistry SSOT not loadable: {_reg_file}")
    _reg_mod = _ilu.module_from_spec(_spec)
    _sys.modules[_spec.name] = _reg_mod
    _spec.loader.exec_module(_reg_mod)
SkillRegistry = _reg_mod.SkillRegistry

__all__ = [
    "CapabilityDescriptor",
    "ManifestError",
    "ProgressiveLoader",
    "SkillRegistry",
    "parse_cursor_plugin",
    "parse_skill_md",
]
