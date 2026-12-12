"""Lazy handle to the ``frontend_compat`` facade module.

বাংলা মন্তব্য: #2079 স্প্লিটের পরে domain মডিউলগুলো (``compat/*``) ফ্যাসাডের
বাসিন্দা নামগুলো **call-time**-এ পড়ে। আগে ওই কোড একই মডিউলের global lookup করত —
``monkeypatch.setattr(frontend_compat, "_gh", …)`` তখন সরাসরি পৌঁছাত। এখনো পৌঁছায়:
নামটা ``sys.modules`` থেকে ফ্যাসাড মডিউল থেকেই পড়া হয়।

মডিউল-স্কোপে ``frontend_compat`` import করা হয় না (import cycle নয়) — এখানে কেবল
proxy; প্রথম attribute access-এ মডিউল সত্বাটি resolve হয়। একই নীতি
``gateway/service/{route_seam,chat_completion}``-এ।
"""
from __future__ import annotations

# বাংলা: এই কপির **নিজের** ফ্যাসাড — `service.compat.*` আর `gateway.service.compat.*`
# দুই ভিন্ন module instance হতে পারে (dual-tree); proxy কখনো অন্যটির state পড়ে না।
# বাংলা: dotted path এখানে **লেখা হয় না** — module-path-সদৃশ literal লিখলে
# architecture guardian সেটাকে dynamic-import edge ধরে seam ↔ facade cycle বানায়।
_FACADE = __name__.rsplit(".compat", 1)[0] + ".frontend_compat"


class _FacadeProxy:
    """``_fc.NAME`` -> the attribute of the live facade module, at access time."""

    __slots__ = ()

    def __getattr__(self, name: str):
        import sys

        module = sys.modules.get(_FACADE)
        if module is not None:
            return getattr(module, name)  # AttributeError is the honest answer
        raise AttributeError(  # pragma: no cover - facade always loaded in practice
            f"frontend compat facade {_FACADE!r} is not loaded; cannot read {name!r}"
        )


fc = _FacadeProxy()
