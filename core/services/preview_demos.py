"""Back-compat shim — ডেমো-রেজিস্ট্রি এখন :mod:`core.services.demos`.

বাংলা: পুরনো ``from core.services.preview_demos import ...`` ইমপোর্ট-পাথ
ভাঙবে না; বাস্তব কোড ``demos/`` প্যাকেজে (weather/tasks আলাদা ফাইল, তাই কোনো
এক ফাইলই monolith হয় না)।
"""

from __future__ import annotations

from core.services.demos import (  # noqa: F401 — public surface
    DEMOS,
    DemoProject,
    build_demo,
    list_demos,
)

__all__ = ["DEMOS", "DemoProject", "build_demo", "list_demos"]
