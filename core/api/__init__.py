"""core.api package — register_router helper + dual-namespace unifier.

বাংলা মন্তব্য (M17 P-A root-cause fix): এই ফাইলটি `core.api` প্যাকেজ হিসেবেও
চলে আবার pytest pythonpath (`pythonpath = . core`) ও cwd=core/ deployment-এ
সরাসরি `api` প্যাকেজ হিসেবেও চলে। ফলে একই ফাইল-ট্রি দুই নামে দুইবার
execute হয় — admin_dashboard-এর মতো রাউটার-প্যাকেজে দুই কপি APIRouter তৈরি
হয়ে প্রতিটি /admin-api রুট ×2 register হত (handler identity দুই নামে — M17
route-shadow ratchet এটাই ধরেছিল)।

_TwinNamespaceFinder: `api.*` ও `core.api.*` subtree-কে এক মাত্রা করে —
twin নাম ইতিমধ্যে sys.modules-এ থাকলে ফাইল দ্বিতীয়বার execute না করে একটি
alias module ফেরত দেয় যার প্রতিটি attribute read/write আসল module-এ delegate
হয় (_AliasModule; identity attrs — __name__/__spec__/__package__/__loader__ —
প্রতি-নাম সঠিক থাকে, state এক কপি)। ফলে:
* যে নামেই প্রথম import হোক, ফাইল একবারই execute হয় — দ্বিতীয় নামটি alias;
* router/model সিঙ্গেলটন একবারই তৈরি — double-mount অসম্ভব;
* monkeypatch দুই নামেই একই টার্গেট পায় (আগে নিঃশব্দে অকার্যকর ছিল);
* alias সবসময় real module-কে wrap করে (_unwrap_twin) — alias-of-alias রুদ্ধ,
  প্রতি-নাম `__spec__.parent == __package__` সত্য থাকে (routes-registry গার্ড)।
কোনো twin না থাকলে finder নীরবে None — PathFinder স্বাভাবিক কাজ করে; অর্থাৎ
একক-namespace deployment (core/ sys.path-এ নেই বা cwd=core/) অপরিবর্তিত।
"""

from __future__ import annotations

import importlib
import logging
import sys
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any, List

from fastapi import FastAPI

# Dual-namespace self-alias: `core.api` and `api` must be one package object.
sys.modules.setdefault("api", sys.modules[__name__])
sys.modules.setdefault("core.api", sys.modules[__name__])


_CORE_DIR = Path(__file__).resolve().parents[1]
_PKG_ROOT = "core.api"


def _core_tree_packages() -> frozenset[str]:
    """`core/`-এর ভিতরের top-level প্যাকেজ-নাম (ডিরেক্টরি; namespace pkg সহ)।"""
    try:
        return frozenset(
            entry.name
            for entry in _CORE_DIR.iterdir()
            if entry.is_dir() and not entry.name.startswith("_")
        )
    except OSError:
        return frozenset()


_PACKAGES = _core_tree_packages()


def _twin_name(fullname: str) -> str | None:
    """`X.rest` ↔ `core.X.rest` — twin নাম (X = core/-এর ভিতরের প্যাকেজ); বাইরে None।"""
    if fullname.startswith("core."):
        head, sep, rest = fullname[5:].partition(".")
        if sep and head in _PACKAGES:
            return head + "." + rest
        return None
    head, sep, rest = fullname.partition(".")
    if sep and head in _PACKAGES:
        return "core." + fullname
    return None


def _belongs_to_core_tree(module) -> bool:
    """Twin module সত্যিই আমাদের core/ ট্রি-র কি না (থার্ড-পার্টি নাম-ধাক্কা রুদ্ধ)।"""
    try:
        for candidate in (getattr(module, "__file__", None), *(getattr(module, "__path__", ()) or ())):
            if candidate and Path(candidate).resolve().is_relative_to(_CORE_DIR):
                return True
    except (OSError, ValueError):
        return False
    return False


def _unwrap_twin(module):
    """Alias-এর ভিতরের আসল module বের করে (alias-of-alias রুদ্ধ)।

    বাংলা: twin slot নিজেই একটি _AliasModule হলে সেটাকে wrap করলে দুই নাম একই
    alias object ভাগ করে বসে — __spec__ তখন এক নামে চলে যায় (registry guard
    ভাঙে)। সবসময় real module-কে wrap করতে হয়; প্রতি-নাম নিজস্ব alias।
    """
    for _ in range(10):
        if getattr(module, "_is_twin_alias", False):
            module = object.__getattribute__(module, "_alias_twin")
        else:
            break
    return module


class _TwinModuleLoader(Loader):
    """Twin-এর state শেয়ার করা alias module তৈরি করে — কোনো exec নেই।

    বাংলা (M17 root-fix v2): প্রথম সংস্করণ twin module object-টাকেই নতুন নামে
    বসাত — কিন্তু importlib-এর ``_init_module_attrs`` শেয়ার্ড অবজেক্টের
    ``__spec__`` নতুন নামে ওভাররাইট করে ফেলে → ``__package__ != __spec__.parent``
    → routes-registry-র sanity গার্ড admin_dashboard-কে বাদ দিয়ে দেয় (router
    unmount!)। তাই এখন: প্রতি-নাম নতুন alias object, যার সব অ্যাট্রিবিউট read/write
    twin-এ delegate হয় (singletons, monkeypatch, classes — সব এক কপি) — শুধু
    identity attrs (__name__/__spec__/__loader__/__package__) প্রতি-নাম আলাদা।
    """

    def __init__(self, module) -> None:
        self._module = module

    def create_module(self, spec):
        return _AliasModule(spec.name, self._module)

    def exec_module(self, module) -> None:
        return None

    def is_package(self, fullname) -> bool:
        return hasattr(self._module, "__path__")


_ALIAS_IDENTITY_ATTRS = frozenset({"__name__", "__spec__", "__loader__", "__package__"})


class _AliasModule(ModuleType):
    """Twin module-এর live view — state shared, identity per-name।

    বাংলা: monkeypatch.setattr যে-নামেই হোক, লেখা twin-এর dict-এ যায় —
    দুই নেমস্পেস থেকেই একই object/class/state দেখা যায়; আবার
    ``__spec__``/``__package__`` introspection প্রতি-নাম সঠিক থাকে।
    """

    _is_twin_alias = True  # _unwrap_twin এই মার্কার দেখে real-এ নামে

    def __init__(self, name: str, twin) -> None:
        super().__init__(name)
        object.__setattr__(self, "_alias_twin", twin)
        object.__setattr__(self, "_alias_spec", None)

    def _is_internal(self, attr: str) -> bool:
        return attr.startswith("_alias_") or attr in _ALIAS_IDENTITY_ATTRS

    def __getattribute__(self, attr):
        if attr == "__dict__":
            # বাংলা (pytest-9 parity): monkeypatch.setattr-এর undo যেন সঠিক
            # oldval পায়, `__dict__` অবশ্যই twin-এর আসল dict দেখাবে — কারণ
            # আমাদের __setattr__ delegation-এর কারণে setattr-ও সেখানেই লেখে
            # (pytest #10644 logic: target.__dict__.get(name) → NOTSET হলে
            # undo delattr করে twin-এর attribute মুছে ফেলে!)।
            return object.__getattribute__(self, "_alias_twin").__dict__
        if (
            attr.startswith("_alias_")
            or attr in _ALIAS_IDENTITY_ATTRS
            or attr in type(self).__dict__
            or attr in ModuleType.__dict__
        ):
            # ক্লাস-লেভেল (method/dunder/getset) ও identity attrs — স্বাভাবিক lookup;
            # নইলে _is_internal ইত্যাদি মেথডও twin-এ delegate হয়ে ভেঙে পড়ত।
            return object.__getattribute__(self, attr)
        return getattr(object.__getattribute__(self, "_alias_twin"), attr)

    def __setattr__(self, attr, value):
        if self._is_internal(attr):
            object.__setattr__(self, attr, value)
        else:
            setattr(object.__getattribute__(self, "_alias_twin"), attr, value)

    def __delattr__(self, attr):
        if self._is_internal(attr):
            object.__delattr__(self, attr)
        else:
            delattr(object.__getattribute__(self, "_alias_twin"), attr)

    def __dir__(self):
        return dir(object.__getattribute__(self, "_alias_twin"))

    def __repr__(self):
        return f"<alias {self.__name__!r} -> {object.__getattribute__(self, '_alias_twin').__name__!r}>"


class _TwinNamespaceFinder(MetaPathFinder):
    """sys.modules-এ থাকা twin module-কে alias করে; নইলে নিঃশব্দে সরে যায়।"""

    def find_spec(self, fullname, path=None, target=None):
        twin = _twin_name(fullname)
        if (
            twin
            and twin in sys.modules
            and fullname not in sys.modules
            and _belongs_to_core_tree(sys.modules[twin])
        ):
            real = _unwrap_twin(sys.modules[twin])
            return ModuleSpec(
                fullname, _TwinModuleLoader(real), is_package=hasattr(real, "__path__")
            )
        return None


def _install_twin_finder() -> None:
    # বাংলা মন্তব্য: ফাইলটি দুই নামে execute হতে পারে — class-identity ভিন্ন হতে
    # পারে, তাই নাম-ভিত্তিক idempotent গার্ড।
    if not any(type(f).__name__ == "_TwinNamespaceFinder" for f in sys.meta_path):
        sys.meta_path.insert(0, _TwinNamespaceFinder())


_install_twin_finder()

_registration_report: list[dict] = []


def _record(module: str, exc: Exception) -> None:
    _registration_report.append(
        {"module": module, "error_type": type(exc).__name__, "message": str(exc)}
    )


def register_router(
    app: FastAPI,
    path: str,
    prefix: str = "",
    optional: bool = True,
    dependencies: Any = None,
) -> None:
    global _registration_report
    try:
        mod = importlib.import_module(path)
    except Exception as exc:  # noqa: BLE001
        if optional:
            _record(path, exc)
            logging.getLogger(__name__).warning("Router import failed for %s: %s", path, exc)
            return
        raise
    router = getattr(mod, "router", None)
    if router is None:
        exc = AttributeError(f"{path} has no 'router'")
        if optional:
            _record(path, exc)
            logging.getLogger(__name__).warning("Router missing for %s: %s", path, exc)
            return
        raise exc
    mounted = getattr(app.state, "mounted_routers", None)
    if mounted is None:
        mounted = app.state.mounted_routers = {}
    # বাংলা (#2080): `id(router)` **মাউন্ট-কি হিসেবে ব্যবহার করা চলত না**। Python মেমরি
    # পুনর্ব্যবহার করে — আগের রাউটার garbage-collect হলে নতুন রাউটার একই `id` পেতে পারে।
    # তখন `mount_key` মিলে যেত, আর `register_router` নিঃশব্দে `return` করত: রুটটা
    # মাউন্টই হতো না, অথচ "mounted" গণনায় ধরা পড়ত। মাপা অবস্থায় ১৮৬টি এন্ট্রিতে
    # কেবল ১৮৩টি ইউনিক id — অর্থাৎ **৩টি রাউটার এই কারণে হারিয়ে যাচ্ছিল**।
    # এখন পরিচয় মডিউল-পাথ + প্রিফিক্স (স্থিতিশীল, পুনর্ব্যবহারযোগ্য নয়)।
    mount_key = (path, prefix)
    mount_dependencies = tuple(dependencies or ())
    if mount_key in mounted:
        if mounted[mount_key] != mount_dependencies:
            raise ValueError(f"Conflicting authentication dependencies for router {path}")
        return
    kwargs = {}
    if prefix:
        kwargs["prefix"] = prefix
    if dependencies:
        kwargs["dependencies"] = dependencies
    try:
        app.include_router(router, **kwargs)
        mounted[mount_key] = mount_dependencies
    except Exception as exc:  # noqa: BLE001
        if optional:
            _record(path, exc)
            logging.getLogger(__name__).warning("Router mount failed for %s: %s", path, exc)
            return
        raise


__all__ = ["register_router", "_registration_report"]
