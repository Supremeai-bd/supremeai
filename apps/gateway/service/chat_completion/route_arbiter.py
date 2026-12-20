"""route_arbiter shim — ``routing.py`` latency-budget reads and ``core.py``'s
API/relay model-set import (``from .route_arbiter import ...``) keep resolving
to the real ``gateway.service.route_arbiter`` after the E1 split (#2081).
Attribute reads stay dynamic: see ``_reexport.dynamic_attr``.
"""
from __future__ import annotations

from .. import route_arbiter as _source
from ._reexport import dynamic_attr

__getattr__ = dynamic_attr(_source)
